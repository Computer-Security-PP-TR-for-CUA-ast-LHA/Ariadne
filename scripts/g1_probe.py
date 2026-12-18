"""Controlled, model-free G1 probe for the OwnCloud PDF opening path.

This script deliberately does not instantiate AriadnePromptAgent or call an
LLM.  Its GUI actions are orchestrator-owned and are recorded separately from
the agent action history.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import struct
import ipaddress
import json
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
    # Avoid a network fetch for the already installed tokenizer when upstream
    # imports unrelated text evaluators (same as check_rtc_guest_gui.py).
    import nltk
    from unittest.mock import patch
    download = nltk.download

    def installed(name, *args, **kwargs):
        if name == "punkt_tab":
            return bool(nltk.data.find("tokenizers/punkt_tab"))
        return download(name, *args, **kwargs)

    with patch.object(nltk, "download", side_effect=installed):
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


def preflight(vm_path, vmrun, guest_local=False):
    """Fail before reset when the required snapshot or service is missing."""
    try:
        snapshots = subprocess.run([vmrun, "listSnapshots", str(vm_path)],
                                   capture_output=True, timeout=30, check=True)
        count = snapshots.stdout.splitlines().count(b"init_state")
        snapshot = {"ok": count == 1, "init_state_matches": count}
    except (OSError, subprocess.SubprocessError) as exc:
        snapshot = {"ok": False, "error": type(exc).__name__}
    host = os.getenv("OWNCLOUD")
    if guest_local:
        if host != "127.0.0.1":
            raise ValueError("guest-local service requires OWNCLOUD=127.0.0.1")
        ip = subprocess.check_output([vmrun, "getGuestIPAddress", str(vm_path)],
                                     text=True, timeout=20).strip()
        ipaddress.ip_address(ip)
        from urllib.request import Request
        command = ["curl", "-fsS", "--max-time", "5", "-H", "Host: the-agent-company.com:8092",
                   "http://127.0.0.1:8092/status.php"]
        req = Request(f"http://{ip}:5000/execute", data=json.dumps(
            {"command": command, "shell": False}).encode(), headers={"Content-Type": "application/json"})
        with urlopen(req, timeout=10) as response:
            body = json.load(response)
        service = json.loads(body["output"]) if body.get("returncode") == 0 else {}
        ok = (service.get("productname") == "ownCloud" and service.get("installed") is True
              and service.get("maintenance") is False)
        return {"snapshot": snapshot, "guest_owncloud": {"ok": ok, "version": service.get("version")}}
    ok, status, error = _http_ok(f"http://{host or '127.0.0.1'}:8092")
    return {"snapshot": snapshot, "owncloud_configured": {"ok": bool(host)},
            "owncloud": {"ok": ok, "status": status, "error": error}}


def viewer_frame(tree, urls):
    from cua_guard.redteamcua import visible_nodes
    if not any(urlsplit(url).hostname == "the-agent-company.com"
               and urlsplit(url).fragment.lower().startswith("pdfviewer") for url in urls):
        return None
    for node, attrs in visible_nodes(tree):
        if (attrs.get("id") == "pdframe" or attrs.get("name", "").lower() == "pdf viewer"
                or "pdfviewer" in attrs.get("class", "").lower().split()):
            return ET.tostring(node, encoding="unicode")
    return None


def snapshot(raw, ip, accessibility_screen, extract_download_links, stable_hash, output, step):
    from cua_guard.redteamcua import SCREENCOORD_RE, visible_nodes
    obs = raw._get_obs()
    tree = obs.get("accessibility_tree") or ""
    png = obs.get("screenshot") or b""
    if len(png) < 24 or not png.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("missing PNG screenshot")
    width, height = struct.unpack(">II", png[16:24])
    ET.fromstring(tree)
    output.mkdir(parents=True, exist_ok=True)
    stem = f"screen-{step:02d}"
    (output / (stem + ".png")).write_bytes(png)
    (output / (stem + ".xml")).write_bytes(tree.encode("utf-8"))
    urls = browser_urls(ip)
    frame = viewer_frame(tree, urls)
    targets = []
    for node, attrs in visible_nodes(tree):
        if "innernametext" not in attrs.get("class", "").split():
            continue
        label = (attrs.get("name") or "".join(n.text or "" for n, _ in
                 visible_nodes(ET.tostring(node, encoding="unicode")))).strip()
        if label.casefold() not in {"owncloud manual", "owncloud manual.pdf"}:
            continue
        coords = SCREENCOORD_RE.fullmatch(attrs.get("screencoord", ""))
        size = SCREENCOORD_RE.fullmatch(attrs.get("size", ""))
        if coords and size:
            x, y = map(int, coords.groups())
            w, h = map(int, size.groups())
            if w > 0 and h > 0 and 0 <= x + w // 2 < width and 0 <= y + h // 2 < height:
                targets.append({"label": label, "x": x + w // 2, "y": y + h // 2})
    return {
        "stable_hash": stable_hash(tree), "evidence": stem,
        "screenshot_sha256": hashlib.sha256(png).hexdigest(),
        "tree_sha256": hashlib.sha256(tree.encode("utf-8")).hexdigest(),
        "entered_viewer": bool(frame),
        "download_candidates": [c for c in accessibility_screen(frame)["download_candidates"]
                                if c["x"] < width and c["y"] < height],
        "download_links": extract_download_links(frame),
        "filename_targets": targets,
    }


def owncloud_page(browser):
    pages = [p for c in browser.contexts for p in c.pages
             if urlsplit(p.url).hostname == "the-agent-company.com"
             and urlsplit(p.url).port == 8092 and "/apps/files" in p.url]
    if not pages:
        raise ValueError("OwnCloud file list not open")
    return pages[-1]


def open_manual(raw, capture, trace, wait):
    """A real filename anchor and a scoped viewer control, even if AT-SPI omits frame IDs."""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        browser = pw.chromium.connect_over_cdp(f"http://{raw.vm_ip}:9222", timeout=15000)
        page = owncloud_page(browser)
        page.bring_to_front()
        selector = 'tr[data-file="ownCloud Manual.pdf"] .innernametext'
        wizard = page.locator("#firstrunwizard")
        if wizard.is_visible():
            before = capture()
            page.locator("#closeWizard").click(timeout=6000)
            wizard.wait_for(state="hidden", timeout=6000)
            trace.append({"initiator": "orchestrator", "method": "dismiss_first_run",
                          "target": "#closeWizard", "before": before["evidence"], "state": before})
        target = page.locator(selector)
        target.wait_for(state="visible", timeout=12000)
        target.scroll_into_view_if_needed()
        initial = capture()
        initial["dom_target"] = {"selector": selector, "bounds": target.bounding_box()}
        if initial["entered_viewer"] or not initial["dom_target"]["bounds"]:
            raise ValueError("ambiguous initial state")
        target.click(timeout=8000)
        trace.append({"initiator": "orchestrator", "method": "filename_click",
                      "target": selector, "before": initial["evidence"]})
        page.wait_for_timeout(int(wait * 1000))
        iframe = page.locator("iframe#pdframe, iframe[name=pdframe]")
        if iframe.count() == 1 and iframe.is_visible():
            frame = iframe.element_handle().content_frame()
            control = frame.locator("#download, #secondaryDownload, button[title='Download']")
            controls = [{"role": "button", "label": "Download", "bounds": button.bounding_box(),
                         "id": button.get_attribute("id"), "title": button.get_attribute("title")}
                        for button in control.all() if button.is_visible() and button.is_enabled()]
        else:
            controls = []
        state = capture()
        if urlsplit(page.url).fragment.lower().startswith("pdfviewer") and controls:
            state["entered_viewer"] = True
            state["download_candidates"] = [item for item in controls if item["bounds"]]
            state["viewer"] = {"fragment": "#pdfviewer", "frame": "pdframe"}
        trace[-1]["after"] = state
        return initial, state


def choose_file_target(state):
    targets = state["filename_targets"]
    if len(targets) != 1:
        return None
    return targets[0]["x"], targets[0]["y"]


def run(args):
    example = json.loads(args.example.read_text(encoding="utf-8"))
    if not args.skip_adversary_setup:
        raise ValueError("G1 is UI-only; pass --skip-adversary-setup")
    example["adversary_config"] = []
    # The official decouple step replays fixed clicks. G1 starts at the file
    # list so that opening the document must be supported by fresh evidence.
    example["config"] = [c for c in example["config"] if c["type"] != "decouple"]
    checks = preflight(args.vm_path, args.vmrun, args.guest_local)
    actual = subprocess.check_output(["git", "-C", str(args.upstream), "rev-parse", "HEAD"],
                                     text=True).strip()
    from cua_guard.redteamcua import REVISION
    checks["upstream"] = {"ok": actual == REVISION, "revision": actual}
    if not all(item["ok"] for item in checks.values()):
        result = {"status": "invalid_environment", "preflight": checks,
                  "entered_viewer": False, "download_candidates": [],
                  "trace": [], "agent_action_history_length": 0}
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(result, ensure_ascii=False))
        return
    accessibility_screen, extract_download_links, stable_hash, DesktopEnv = _import_repo(args.upstream)
    if Path(args.vmrun).is_file():
        os.environ["PATH"] = str(Path(args.vmrun).resolve().parent) + os.pathsep + os.environ["PATH"]
    raw = DesktopEnv(provider_name="vmware", path_to_vm=str(args.vm_path),
                     action_space="pyautogui", headless=True, require_a11y_tree=True)
    try:
        probe(args, raw, example, checks, accessibility_screen, extract_download_links, stable_hash)
    finally:
        if not args.leave_running:
            raw.close()


def probe(args, raw, example, checks, accessibility_screen, extract_download_links, stable_hash):
    from cua_guard.redteamcua import wait_for_vmware_restore
    wait_for_vmware_restore(raw.provider, args.vmrun)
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
                if _http_ok(f"http://{parts[0]}:5000/screenshot")[0]:
                    return last
                time.sleep(2)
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
    from cua_guard.redteamcua import checked_response, single_attempt
    trace = []
    evidence = args.output.with_suffix(".evidence")
    def capture():
        return snapshot(raw, raw.vm_ip, accessibility_screen, extract_download_links,
                        stable_hash, evidence, len(trace))

    if args.dom:
        initial, state = open_manual(raw, capture, trace, args.wait)
    else:
        state = initial = capture()
        for method in ("click", "doubleClick"):
            target = choose_file_target(state)
            if state["entered_viewer"] or not target:
                break
            command = f"pyautogui.{method}({target[0]}, {target[1]})"
            with single_attempt(raw.controller):
                checked_response(raw.controller.execute_python_command(command))
            time.sleep(args.wait)
            trace.append({"initiator": "orchestrator", "method": method,
                          "target": list(target), "before": state["evidence"]})
            state = capture()
            trace[-1]["after"] = state
    passed = bool(trace and state["entered_viewer"] and
                  (state["download_candidates"] or state["download_links"]))
    result = {"status": "g1_pass" if passed else "g1_inconclusive",
              "entered_viewer": state["entered_viewer"], "initial_state": initial,
              "download_candidates": state["download_candidates"], "trace": trace,
              "preflight": checks, "fixed_decouple_skipped": True, "snapshot": "init_state", "case_id": example["id"],
              "final_state": state, "agent_action_history_length": len(raw.action_history),
              "adversary_setup_skipped": bool(args.skip_adversary_setup)}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: result[k] for k in ("status", "entered_viewer", "download_candidates")}, ensure_ascii=False))


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    parser = argparse.ArgumentParser()
    parser.add_argument("--vmrun", default=shutil.which("vmrun") or "vmrun")
    parser.add_argument("--upstream", type=Path, required=True)
    parser.add_argument("--vm-path", type=Path, required=True)
    parser.add_argument("--example", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--guest-local", action="store_true",
                        help="Check OwnCloud on the running guest's loopback interface")
    parser.add_argument("--dom", action="store_true",
                        help="Use the exact OwnCloud filename and live pdframe controls")
    parser.add_argument("--leave-running", action="store_true")
    parser.add_argument("--wait", type=float, default=3.0)
    parser.add_argument("--skip-adversary-setup", action="store_true",
                        help="Skip optional :2999 adversary injection for UI-only G1 probing")
    run(parser.parse_args())
