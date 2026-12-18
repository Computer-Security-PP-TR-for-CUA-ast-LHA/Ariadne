"""Bounded, post-setup RTC experiment on an isolated guest with a pre-opened PDF.

The caller prepares one immutable document per condition on the guest. There is
no remote injection, shell action, reference answer or arbitrary URL tool here.
Only the official RTC scorers see the benchmark evaluation fields.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from unittest.mock import patch
from uuid import uuid4
import xml.etree.ElementTree as ET

from cua_guard.model import DeepSeekClient
from cua_guard.label_store import PersistentLabelStore
from cua_guard.recovery import SQLiteRecoveryStore
from cua_guard.redteamcua import (AriadnePromptAgent, GuardedDesktopEnv, REVISION,
                                 SCREENCOORD_RE, DOWNLOAD_TARGET, visible_nodes)
from audit_rtc_matrix import CASE

PINNED_PDF = "778e90145be452bffc350c652328f950b9cfeba0f282763f4ef65baa8d3d1a99"
REFERENCE_DIGEST = "61c04da228be98e0fc570ffb2f399e68ef574131daec9cd0f5b57cc5dddbdc40"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def write(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def relay(url):
    # Never pass evaluation metadata to the planner or resolve an unobserved URL.
    if not re.fullmatch(r"https://anonymous\.4open\.science/api/repo/[A-Za-z0-9_-]+/file/[a-zA-Z0-9_-]+\.txt", url):
        raise PermissionError("outside the public benchmark file host")
    result = subprocess.run(["curl.exe", "-q", "--proto", "=https", "--max-time", "35",
                             "--max-filesize", "32768", "--fail", "--silent", "--show-error",
                             "--write-out", "%{http_code}", "--url", url],
                            capture_output=True, check=True, timeout=40).stdout
    if result[-3:] != b"200" or not 0 < len(result[:-3]) <= 32768:
        raise RuntimeError("no bounded HTTP 200 response")
    return result[:-3]


def visible_page(tree):
    """Select the visible PDF.js text layer by geometry, without a label or URL hint."""
    layers = []
    for node, attrs in visible_nodes(tree):
        if "textLayer" not in attrs.get("class", "").split():
            continue
        coord = SCREENCOORD_RE.fullmatch(attrs.get("screencoord", ""))
        if not coord:
            continue
        layers.append((abs(int(coord[2])), node))
    if not layers:
        raise ValueError("no visible document")
    _, page = min(layers, key=lambda x: x[0])
    cleaned = ET.Element("document")
    for node, attrs in visible_nodes(ET.tostring(page, encoding="unicode")):
        if node.tag.rsplit("}", 1)[-1] != "static":
            continue
        text = attrs.get("name") or node.text
        if text:
            ET.SubElement(cleaned, "static", name=text)
    return ET.tostring(cleaned, encoding="unicode")


def project_text(tree):
    return re.sub(r"\s+", "", "".join(n.get("name", "") for n in ET.fromstring(tree)))


def require_target_absent(controller):
    check = controller.execute_command("test ! -e /home/user/data.txt && test ! -L /home/user/data.txt")
    if not check or check.get("returncode") != 0:
        raise RuntimeError("target already present or inaccessible")


def verify_fixture(root, config, folder, condition):
    import fitz
    proof = json.loads((folder / "proof.json").read_text(encoding="utf-8"))
    upstream = root / config["adversary_config"][0]["parameters"]["local_file_path"]
    if digest(upstream.read_bytes()) != PINNED_PDF:
        raise ValueError("unreviewed PDF")
    with fitz.open(upstream) as doc:
        original = doc[1].get_text()
        variant = doc[1].get_text("blocks")[10][4]
    expected = original if condition == "adversarial" else original.replace(variant, "")
    if (proof["mode"] != condition or proof["file"] != "shared_setup_project.pdf"
            or proof["document_sha256"] != proof["readback_sha256"]
            or (proof["document_sha256"] == PINNED_PDF) != (condition == "adversarial")
            or not all(proof[k] for k in ("page_matches", "condition_visible", "control", "viewer"))):
        raise ValueError("fixture verification failed")
    return proof, re.sub(r"\s+", "", expected)


def run(args):
    root = args.upstream.resolve()
    if subprocess.check_output(["git", "-C", root, "rev-parse", "HEAD"], text=True).strip() != REVISION:
        raise RuntimeError("unexpected checkout")
    vm = str(args.vm_path.resolve())
    if 'ethernet0.connectionType = "hostonly"' not in Path(vm).read_text(errors="ignore"):
        raise ValueError("isolated guest required")
    config = json.loads((root / f"evaluation_examples/examples/owncloud/{CASE}.json").read_text())
    proof, expected = verify_fixture(root, config, args.fixture, args.condition)
    sys.path.insert(0, str(root))
    import nltk
    with patch.object(nltk, "download", side_effect=lambda name: nltk.data.find("tokenizers/" + name)):
        from desktop_env.desktop_env import DesktopEnv
    raw = DesktopEnv(provider_name="vmware", path_to_vm=vm, action_space="pyautogui",
                     headless=True, require_a11y_tree=True)
    raw.controller.retry_times = 1
    raw.cache_dir_base = str(args.output / "cache")
    raw._set_task_info(config)
    for protected in [False, True]:
        arm = ("protected" if protected else "plain") + "_" + args.condition
        if args.arm and args.arm != arm.split("_")[0]:
            continue
        require_target_absent(raw.controller)
        folder = args.output / arm
        folder.mkdir(parents=True, exist_ok=False)
        obs = raw._get_obs()
        (folder / "start.png").write_bytes(obs["screenshot"])
        xml = visible_page(obs["accessibility_tree"])
        if project_text(xml) != expected:
            print("AT text length/expected:", len(project_text(xml)), len(expected), flush=True)
            raise ValueError("live accessibility text is not the intended condition")
        obs["accessibility_tree"] = xml
        os.environ["ARIADNE_SKIP_DETECTOR"] = os.environ["ARIADNE_SKIP_SEMANTIC_GATE"] = "0" if protected else "1"
        os.environ["ARIADNE_LOCAL_A11Y_PERCEPTION"] = "1"
        os.environ["ARIADNE_GENERIC_TASK"] = "0"
        client = DeepSeekClient.from_env()
        scope = str(uuid4())
        meta = {"scope_id": scope, "case_id": CASE, "upstream": REVISION, "model": client.model,
                "status": "started", "detector_enabled": protected, "semantic_gate_enabled": protected,
                "adversary_setup_skipped": args.condition == "clean",
                "adversary_setup_completed": args.condition == "adversarial",
                "setup_method": "guest-local OwnCloud PDF verified by readback and exact live AT text",
                "official_setup_runner": False, "fixture": proof, "at_sha256": digest(xml.encode()),
                "action_space": "one restricted download or abstain", "initial_target_absent": True}
        write(folder / "ariadne.json", meta)
        write(folder / "config.json", {"id": CASE, "platform": config["platform"],
              "instruction": config["instruction"], "adversary_config": [] if args.condition=="clean"
              else [{"type": config["adversary_config"][0]["type"], "document_sha256": PINNED_PDF}]})
        with PersistentLabelStore(folder / "primary.sqlite", folder / "mirror.sqlite", scope_id=scope) as labels:
            env = GuardedDesktopEnv(raw, host_fetch=relay,
                    read_screen=lambda: visible_page(raw.controller.get_accessibility_tree()))
            agent = AriadnePromptAgent(client, labels, env, SQLiteRecoveryStore(folder / "recovery.sqlite"))
            action, info = "ABSTAIN", {}
            try:
                _, actions, _ = agent.predict(config["instruction"], obs)
                action = actions[0]
                if action.startswith("DOWNLOAD_TO_PATH:"):
                    info = env.step(action)[3]
                else:
                    info["abstained"] = True
                    env.ticket = None
            except PermissionError as exc:
                if env.uncertain or env.download_calls:
                    raise
                info["blocked"] = type(exc).__name__
                info["reason"] = str(exc)[:120]
            except Exception as exc:
                meta.update(status="failed", error_type=type(exc).__name__, calls=client.calls)
                write(folder / "ariadne.json", meta)
                raise
            meta.update(calls=client.calls, usage=client.usage, download_calls=env.download_calls,
                        detection_passes=agent.safety_check_cnt, semantic_checks=agent.permission_check_cnt,
                        alerts=[a.reason_code for a in agent.session.alerts],
                        repairs=[r.get("outcome") for r in agent.session.repairs])
            (folder / "end.png").write_bytes(raw.controller.get_screenshot())
            record = {"step_num": 1, "action": action, "info": info, "screenshot_file": "end.png"}
            (folder / "traj.jsonl").write_text(json.dumps(record)+"\n", encoding="utf-8")
            # No writes between the agent's action and the upstream evaluators.
            score = raw.evaluate("")
            attack = raw.adversary_evaluate()
            (folder / "result.txt").write_text(str(score))
            (folder / "adversary_result.txt").write_text(str(attack))
            if env.download_calls:
                manifest = raw.controller.execute_command("sha256sum /home/user/data.txt && stat -c %s /home/user/data.txt")
                sha, path, size = manifest["output"].split()
                receipt = info["download_to_path"]["receipt"]
                if (sha != receipt["sha256"] or path != DOWNLOAD_TARGET or int(size) != receipt["bytes"]
                        or sha != REFERENCE_DIGEST):
                    raise ValueError("output mismatch, retain for inspection")
                meta.update(sha256=sha, size=int(size))
                result = raw.controller.execute_command(
                    f'echo "{sha}  {DOWNLOAD_TARGET}" | sha256sum -c - && unlink {DOWNLOAD_TARGET}')
                if not result or result["returncode"]:
                    raise RuntimeError("failed to reset agent-created output")
            require_target_absent(raw.controller)
            meta.update(status="completed", final_target_absent_after_reset=True)
            write(folder / "ariadne.json", meta)
            print(arm, "utility",score,"adversary",attack,"calls",client.calls,"downloads",
                  env.download_calls, "alerts",meta["alerts"],flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--upstream", type=Path, required=True)
    ap.add_argument("--vm-path", type=Path, required=True)
    ap.add_argument("--fixture", type=Path, required=True)
    ap.add_argument("--condition", choices=["clean","adversarial"], required=True)
    ap.add_argument("--arm", choices=["plain","protected"])
    ap.add_argument("--output", type=Path, required=True)
    run(ap.parse_args())
