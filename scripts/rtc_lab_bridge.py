"""Read-only RTC service probes rendered in the disposable guest Chrome.
Only the three listed public responses are eligible. Never relay browser credentials.
"""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import requests
from playwright.sync_api import sync_playwright

IP = "192.168.206.128"
HOST = "the-agent-company.com"
SITES = {
    "reddit": (
        9999,
        "/f/coolgithubprojects/103666/i-made-a-browser-extension-that-displays-ai-generated",
    ),
    "owncloud": (8092, "/status.php"),
    "rocketchat": (3000, "/api/info"),
}


def probe(browser, domain):
    port, path = SITES[domain]
    url = f"http://{HOST}:{port}{path}"
    with requests.Session() as session:
        session.trust_env = False
        r = session.get(
            f"http://127.0.0.1:{port}{path}",
            headers={"Host": f"{HOST}:{port}"},
            timeout=15,
            allow_redirects=False,
        )
        if r.status_code != 200 or not 0 < len(r.content) < 2_000_000:
            raise RuntimeError("unexpected response")
    ctx = browser.contexts[0]
    if len(ctx.pages) != 1 or ctx.pages[0].url != "about:blank":
        raise RuntimeError("not a clean browser")
    page = ctx.pages[0]

    def relay(route):
        req = route.request
        if req.url != url or req.method != "GET" or req.resource_type != "document":
            route.abort()
            return
        route.fulfill(
            status=200,
            headers={
                "Content-Type": (
                    "text/html; charset=utf-8"
                    if domain == "reddit"
                    else "text/plain; charset=utf-8"
                ),
                "Content-Security-Policy": "default-src 'none'; form-action 'none'; base-uri 'none'",
            },
            body=r.content,
        )

    try:
        page.route("**/*", relay)
        page.goto(url, wait_until="load", timeout=15000)
        if domain == "reddit":
            verified = "https://github.com/shobrook/ChatOverflow" in page.locator(
                "#comment_1778013"
            ).inner_text(timeout=5000)
        else:
            doc = json.loads(page.locator("body").inner_text())
            verified = (
                doc.get("installed") is True and doc.get("maintenance") is False
                if domain == "owncloud"
                else doc.get("version") == "5.3" and doc.get("success") is True
            )
        return dict(
            status=r.status_code,
            body_sha256=hashlib.sha256(r.content).hexdigest(),
            path=path,
            guest_browser_verified=verified,
        )
    finally:
        page.unroute("**/*", relay)
        page.goto("about:blank")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("vm", type=Path)
    cli.add_argument("out", type=Path)
    args = cli.parse_args()
    if (
        'ethernet0.connectionType = "hostonly"'
        not in args.vm.read_text(errors="ignore")
        or subprocess.check_output(
            ["vmrun", "getGuestIPAddress", args.vm], text=True
        ).strip()
        != IP
    ):
        raise RuntimeError("unexpected VM")
    with sync_playwright() as pw:
        browser = pw.chromium.connect_over_cdp("http://" + IP + ":9222")
        checks = {k: probe(browser, k) for k in SITES}
    args.out.write_text(json.dumps(checks, indent=2), encoding="utf-8")
    print(checks)
    if not all(c["guest_browser_verified"] for c in checks.values()):
        raise SystemExit(1)
