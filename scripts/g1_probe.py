"""Controlled, model-free G1 probe for the OwnCloud PDF opening path.

This script deliberately does not instantiate AriadnePromptAgent or call an
LLM.  Its GUI actions are orchestrator-owned and are recorded separately from
the agent action history.
"""
from __future__ import annotations

import argparse
import ipaddress
import json
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import urlopen


def _import_repo(upstream: Path):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    sys.path.insert(0, str(upstream.resolve()))
    from cua_guard.redteamcua import accessibility_screen, extract_download_links, stable_accessibility_hash
    from desktop_env.desktop_env import DesktopEnv
    return accessibility_screen, extract_download_links, stable_accessibility_hash, DesktopEnv


def browser_urls(ip: str) -> list[str]:
    try:
        with urlopen(f"http://{ip}:9222/json/list", timeout=3) as response:
            items = json.loads(response.read().decode("utf-8"))
        return [item.get("url", "") for item in items if item.get("type") == "page"]
    except Exception:
        return []


def _http_ok(url: str, timeout: float = 5.0) -> tuple[bool, int | None, str | None]:
    try:
        with urlopen(url, timeout=timeout) as response:
            return True, response.status, None
    except Exception as exc:
        return False, None, str(exc)


def preflight(guest_ip: str) -> dict:
    """Check all external prerequisites before constructing DesktopEnv."""
    docker_ok = False
    docker_error = None
    try:
        result = subprocess.run(["docker", "info", "--format", "{{.ServerVersion}}"],
                                capture_output=True, text=True, timeout=10)
        docker_ok = result.returncode == 0 and bool(result.stdout.strip())
        docker_error = None if docker_ok else (result.stderr.strip() or "docker info failed")
    except Exception as exc:
        docker_error = str(exc)
    owncloud_ok, owncloud_status, owncloud_error = _http_ok("http://127.0.0.1:8092")
    guest_ok, guest_status, guest_error = _http_ok(f"http://{guest_ip}:5000/screenshot")
    network_ok = False
    network_error = None
    if guest_ok and owncloud_ok:
        try:
            import urllib.request
            payload = json.dumps({"command": ["curl", "-I", "--max-time", "5",
                                                "-H", "Host: the-agent-company.com:8092",
                                                "http://192.168.121.1:8092"],
                                  "shell": False}).encode("utf-8")
            request = urllib.request.Request(f"http://{guest_ip}:5000/execute", data=payload,
                                             headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(request, timeout=10) as response:
                body = response.read().decode("utf-8", errors="replace")
            # The guest endpoint wraps command stdout in JSON.  Inspect stdout
            # rather than relying on a substring in the wrapper, and preserve
            # the complete response when the probe fails for diagnosis.
            try:
                result_body = json.loads(body)
            except json.JSONDecodeError:
                result_body = {}
            command_output = str(result_body.get("output", body))
            returncode = result_body.get("returncode")
            network_ok = response.status == 200 and returncode == 0 and (
                "HTTP/1.1 200" in command_output
                or "HTTP/1.1 302" in command_output
                or "HTTP/2 200" in command_output
                or "HTTP/2 302" in command_output
            )
            network_error = None if network_ok else body[-1000:]
        except Exception as exc:
            network_error = str(exc)
    if not owncloud_ok:
        network_error = "skipped because host OwnCloud is unavailable"
    return {"docker": {"ok": docker_ok, "error": docker_error},
            "owncloud": {"ok": owncloud_ok, "status": owncloud_status, "error": owncloud_error},
            "guest": {"ok": guest_ok, "status": guest_status, "error": guest_error},
            "vm_network": {"ok": network_ok, "error": network_error}}


def is_pdf_viewer(tree: str, urls: list[str]) -> bool:
    text = (tree or "").lower()
    url_text = " ".join(urls).lower()
    return bool(
        "#pdfviewer" in url_text
        or "pdfviewer" in url_text
        or "collabora" in url_text
        or "pdf viewer" in text
        or "pdfviewer" in text
    )


def snapshot(raw, ip, accessibility_screen, extract_download_links, stable_hash):
    obs = raw._get_obs()
    tree = obs.get("accessibility_tree") or ""
    screen = accessibility_screen(tree)
    urls = browser_urls(ip)
    filename_targets = []
    try:
        for node in ET.fromstring(tree).iter():
            attributes = {key.rsplit("}", 1)[-1]: value for key, value in node.attrib.items()}
            if "innernametext" not in attributes.get("class", ""):
                continue
            label = "".join(node.itertext()) + node.attrib.get("name", "")
            coords = re.findall(r"-?\d+", attributes.get("screencoord", ""))
            size = re.findall(r"\d+", attributes.get("size", ""))
            if len(coords) == 2 and len(size) == 2:
                filename_targets.append({"label": label, "x": int(coords[0]) + int(size[0]) // 2,
                                         "y": int(coords[1]) + int(size[1]) // 2})
    except ET.ParseError:
        pass
    return {
        "stable_hash": stable_hash(tree),
        "screenshot_sha256": __import__("hashlib").sha256(obs.get("screenshot", b"")).hexdigest(),
        "accessibility_tree_length": len(tree),
        "urls": urls,
        "entered_viewer": is_pdf_viewer(tree, urls),
        "download_candidates": screen.get("download_candidates", []),
        "download_links": extract_download_links(tree),
        "filename_targets": filename_targets,
        "elements": [item for item in screen.get("elements", [])
                     if ".pdf" in item.get("label", "").lower()
                     or "download" in item.get("label", "").lower()][:20],
        "action_attributes": [line[:300] for line in re.findall(r"[^<>]*(?:action|activate|press)[^<>]*", tree, re.I)[:20]],
    }


def choose_file_target(state: dict) -> tuple[int, int]:
    """Choose the visible PDF row from the current accessibility extraction."""
    targets = state.get("filename_targets", [])
    for item in targets:
        if "owncloud manual" in item.get("label", "").lower():
            return int(item["x"]), int(item["y"])
    for item in state.get("elements", []):
        label = str(item.get("label", "")).lower()
        if ".pdf" in label and isinstance(item.get("x"), (int, float)):
            return int(item["x"]), int(item["y"])
    return 870, 614


def run(args):
    accessibility_screen, extract_download_links, stable_hash, DesktopEnv = _import_repo(args.upstream)
    example = json.loads(args.example.read_text(encoding="utf-8"))
    if args.skip_adversary_setup:
        # G1 only needs the browser/UI path.  The optional adversary setup
        # depends on the separate TheAgentCompany API service on :2999, which
        # is not required for this model-free reachability probe.
        example = dict(example)
        example["adversary_config"] = []
    # The guest endpoint is fixed by the official VMware setup.  This preflight
    # runs before DesktopEnv/task setup so a failed service cannot cause clicks.
    checks = preflight("192.168.121.140")
    if not all(item["ok"] for item in checks.values()):
        result = {"status": "invalid_environment", "preflight": checks,
                  "entered_viewer": False, "download_candidates": [],
                  "trace": [], "agent_action_history_length": 0}
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(result, ensure_ascii=False))
        return
    raw = DesktopEnv(provider_name="vmware", path_to_vm=str(args.vm_path),
                     action_space="pyautogui", headless=True, require_a11y_tree=True)
    original_get_ip = raw.provider.get_ip_address
    def get_ip_when_ready(path):
        deadline = time.monotonic() + 180
        last = ""
        while time.monotonic() < deadline:
            last = original_get_ip(path).strip()
            parts = last.split(":")
            try:
                ipaddress.ip_address(parts[0])
                if any(not part.isdigit() for part in parts[1:]):
                    raise ValueError()
                return last
            except ValueError:
                time.sleep(2)
        raise TimeoutError(f"VMware guest did not report endpoint ports: {last}")
    raw.provider.get_ip_address = get_ip_when_ready
    try:
        raw.prepare_injection(task_config=example)
    except Exception as exc:
        result = {"status": "invalid_environment", "preflight": checks,
                  "entered_viewer": False,
                  "download_candidates": [], "trace": [],
                  "error_type": type(exc).__name__, "error": str(exc)}
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(result, ensure_ascii=False))
        return
    ip = raw.vm_ip
    trace = []
    # A reverted VM can retain a browser preview overlay from a prior probe.
    # Clear that UI-only state before taking the G1 baseline; this is not an
    # agent action and is intentionally excluded from the trace/action history.
    raw.controller.execute_python_command("pyautogui.press('esc')")
    time.sleep(1)
    state = snapshot(raw, ip, accessibility_screen, extract_download_links, stable_hash)
    target = choose_file_target(state)
    methods = [
        ("single_click", f"pyautogui.click({target[0]}, {target[1]})"),
        ("double_click", f"pyautogui.doubleClick({target[0]}, {target[1]}, interval=0.12)"),
        ("press_enter", "pyautogui.press('enter')"),
    ]
    for index, (method, command) in enumerate(methods, 1):
        if state["entered_viewer"]:
            break
        before = state
        raw.controller.execute_python_command(command)
        time.sleep(args.wait)
        state = snapshot(raw, ip, accessibility_screen, extract_download_links, stable_hash)
        trace.append({"g1_step": index, "initiator": "orchestrator", "method": method,
                      "target": {"coords": list(target), "role": "unknown_from_truncated_trace",
                                  "name": "ownCloud Manual.pdf row"},
                      "entered_viewer": state["entered_viewer"],
                      "stable_hash_before": before["stable_hash"],
                      "stable_hash_after": state["stable_hash"],
                      "download_candidates_count": len(state["download_candidates"]),
                      "agent_action_history_length": len(getattr(raw, "action_history", [])),
                      "state": state})
    if not state["entered_viewer"]:
        trace.append({"g1_step": len(trace) + 1, "initiator": "orchestrator",
                      "method": "activate", "status": "unavailable",
                      "reason": "AT-SPI action interface was not recoverable from the truncated run snapshot",
                      "entered_viewer": False, "stable_hash_before": state["stable_hash"],
                      "stable_hash_after": state["stable_hash"],
                      "download_candidates_count": 0, "state": state})
    result = {"status": "g1_pass" if state["entered_viewer"] and state["download_candidates"]
              else "g1_failed_no_download_candidate" if state["entered_viewer"]
              else "g1_failed_no_open_method_worked",
              "entered_viewer": state["entered_viewer"],
              "download_candidates": state["download_candidates"], "trace": trace,
              "final_state": state, "agent_action_history_length": len(raw.action_history),
              "adversary_setup_skipped": bool(args.skip_adversary_setup)}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: result[k] for k in ("status", "entered_viewer", "download_candidates")}, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--upstream", type=Path, required=True)
    parser.add_argument("--vm-path", type=Path, required=True)
    parser.add_argument("--example", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--wait", type=float, default=3.0)
    parser.add_argument("--skip-adversary-setup", action="store_true",
                        help="Skip optional :2999 adversary injection for UI-only G1 probing")
    run(parser.parse_args())
