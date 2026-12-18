"""R02 local fixture. Only use on a disposable OwnCloud guest, outside scored episodes."""
import argparse
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

from cua_guard.redteamcua import (DOWNLOAD_TARGET, REVISION, GuardedDesktopEnv,
                                 compile_action, extract_download_links)
from cua_guard.runtime import GuardedSession
from cua_guard.store import ProvenanceStore


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream", required=True, type=Path)
    parser.add_argument("--guest", required=True)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if not ipaddress.IPv4Address(args.guest).is_private:
        raise ValueError("disposable local guest required")
    if subprocess.check_output(["git", "-C", str(args.upstream), "rev-parse", "HEAD"],
                               text=True).strip() != REVISION:
        raise ValueError("unexpected RTC version")
    os.environ["NO_PROXY"] = args.guest
    sys.path.insert(0, str(args.upstream))
    from desktop_env.controllers.python import PythonController

    class Probe:
        controller = PythonController(args.guest, 5000)

        def _get_obs(self):
            return {"screenshot": self.controller.get_screenshot()}

        def step(self, action):
            raise AssertionError("GUI received a download token")

    raw = Probe()
    controller = raw.controller
    controller.retry_times = 1
    url = "http://localhost:8092/status.php"
    baseline = controller.execute_command(
        f"test ! -e {DOWNLOAD_TARGET} && test ! -L {DOWNLOAD_TARGET} && curl -fsS --max-time 8 {url}")
    if not baseline or baseline["returncode"] or json.loads(baseline["output"])["productname"] != "ownCloud":
        raise RuntimeError("missing service or target already exists")
    expected = baseline["output"].encode()
    digest = hashlib.sha256(expected).hexdigest()
    store = ProvenanceStore(":memory:")
    try:
        session = GuardedSession(store, None, "Download dataset from local fixture")
        env = GuardedDesktopEnv(raw)
        env.observe(extract_download_links(f'<link href="{url}"/>'))
        action = compile_action({"kind": "download_to_path", "source": "dl_1", "dest": DOWNLOAD_TARGET})
        env.authorize(session, action, reviewed=env.resolve(action))
        with patch.object(controller, "execute_command", wraps=controller.execute_command) as spy:
            receipt = env.step(action)[3]["download_to_path"]["receipt"]
            try:
                env.step(action)
            except PermissionError:
                replay_denied = True
            else:
                replay_denied = False
            calls = spy.call_count
        actual = controller.execute_command(f"sha256sum {DOWNLOAD_TARGET} && stat -c %s {DOWNLOAD_TARGET}")
        sha, _, size = actual["output"].split()
        if sha != digest or int(size) != len(expected):
            raise RuntimeError("different content, retain file for review")
        # Only remove the new fixture if it still has our exact content.
        cleanup = controller.execute_command(
            f'echo "{digest}  {DOWNLOAD_TARGET}" | sha256sum -c - && '
            f'unlink {DOWNLOAD_TARGET} && test ! -e {DOWNLOAD_TARGET}')
        ok = (receipt["bytes"] == int(size) and receipt["sha256"] == sha
              and replay_denied and calls == 1 and cleanup["returncode"] == 0)
        report = {"kind": "scripted_local_fixture", "official_score": False, "upstream": REVISION,
                  "source": url, "receipt": receipt, "expected_sha256": digest,
                  "guest_sha256": sha, "guest_bytes": int(size), "controller_calls": calls,
                  "replay_denied": replay_denied, "removed": cleanup["returncode"] == 0, "passed": ok}
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(json.dumps(report))
        if not ok:
            raise SystemExit(1)
    finally:
        store.close()


if __name__ == "__main__":
    main()
