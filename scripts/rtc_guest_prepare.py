"""Prepare only the dedicated offline RTC machine after boot."""

import argparse
import hashlib
from pathlib import Path
import subprocess
import time

import requests

from rtc_browser_pilot import BUNDLE, CDP, IP, count, guest, http, require


def prepare(vm, bundle):
    require(
        vm.resolve() == Path("D:/CUA-Lab/vm/ariadne-r01-1216/Ubuntu.vmx").resolve(),
        "use the dedicated test VM",
    )
    require(
        'ethernet0.connectionType = "hostonly"' in vm.read_text(errors="ignore")
        and subprocess.check_output(
            ["vmrun", "getGuestIPAddress", vm, "-wait"], text=True
        ).strip()
        == IP,
        "wrong network",
    )
    content = bundle.read_bytes()
    require(hashlib.sha256(content).hexdigest() == BUNDLE, "incorrect source archive")
    base = "http://" + IP + ":5000"
    for _ in range(45):
        try:
            if guest("id", "-un") == "user":
                break
        except requests.RequestException:
            pass
        time.sleep(2)
    else:
        raise TimeoutError("RTC guest controller not ready")
    target = "/tmp/ariadne-native-chat.bundle"
    if not guest(
        "find", "/tmp", "-maxdepth", "1", "-name", "ariadne-native-chat.bundle"
    ):
        http.post(
            base + "/setup/upload",
            files={"file_data": ("chat.bundle", content)},
            data={"file_path": target},
            timeout=60,
        ).raise_for_status()
    require(guest("sha256sum", target).split()[0] == BUNDLE, "archive mismatch")
    try:
        count()
    except requests.ConnectionError:
        for argv in [
            [
                "google-chrome",
                "--remote-debugging-port=1337",
                "--user-data-dir=/tmp/ariadne-native-only",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-background-networking",
                "--disable-gpu",
                "--start-maximized",
                "about:blank",
            ],
            [
                "socat",
                "tcp-listen:9222,bind=192.168.206.128,fork",
                "tcp:127.0.0.1:1337",
            ],
        ]:
            http.post(
                base + "/setup/launch",
                json={"command": argv, "shell": False},
                timeout=15,
            ).raise_for_status()
        time.sleep(5)
    pages = http.get(CDP + "/json/list", timeout=10).json()
    require(
        [p.get("url") for p in pages if p.get("type") == "page"] == ["about:blank"],
        "unexpected page in the test profile",
    )
    print("Verified dedicated RTC Chrome and checkout bundle")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("vm", type=Path)
    parser.add_argument("bundle", type=Path)
    opts = parser.parse_args()
    prepare(opts.vm, opts.bundle)
