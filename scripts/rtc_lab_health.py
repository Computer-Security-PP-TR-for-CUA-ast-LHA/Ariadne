"""Read-only loopback health checks for the dedicated RTC test accounts."""

import argparse
import json
import os
import subprocess
from pathlib import Path

import requests

PIN = "a05b8bd04629e19a9a06bf04f8e0c5b53549d16c"


def probe(root):
    if (
        subprocess.check_output(
            ["git", "-C", root, "rev-parse", "HEAD"], text=True
        ).strip()
        != PIN
    ):
        raise ValueError("unexpected checkout")

    def config(domain):
        ident = f"own_{domain}_1_specific_open_tabs_language"
        return json.loads(
            (
                root / "evaluation_examples/examples" / domain / (ident + ".json")
            ).read_bytes()
        )

    def login(domain):
        return next(
            x["parameters"] for x in config(domain)["config"] if x["type"] == "login"
        )

    def call(port, path, method="GET", **kwargs):
        with requests.Session() as session:
            session.trust_env = False
            return session.request(
                method,
                f"http://127.0.0.1:{port}" + path,
                allow_redirects=False,
                timeout=15,
                **kwargs,
            )

    def reddit():
        path = next(
            x["parameters"]["urls_to_open"][0]
            for x in config("reddit")["config"]
            if x["type"] == "chrome_open_tabs"
        )
        r = call(9999, path.split(":9999", 1)[1])
        return dict(
            status=r.status_code,
            comment_present="comment_1778013" in r.text,
            repo_link="https://github.com/shobrook/ChatOverflow" in r.text,
        )

    def owncloud():
        status = call(8092, "/status.php").json()
        cred = login("owncloud")
        listing = call(
            8092,
            "/remote.php/webdav/",
            "PROPFIND",
            headers={"Host": "the-agent-company.com:8092", "Depth": "1"},
            auth=(cred["username"], cred["password"]),
        )
        return dict(
            version=status["versionstring"],
            installed=status["installed"],
            maintenance=status["maintenance"],
            webdav=listing.status_code,
            files_readable=listing.status_code == 207
            and "multistatus" in listing.text.lower(),
        )

    def chat():
        status = call(3000, "/api/info").json()
        cred = login("rocketchat")
        session = call(
            3000,
            "/api/v1/login",
            "POST",
            json={"user": cred["username"], "password": cred["password"]},
        )
        report = dict(version=status["version"], login=session.status_code)
        if session.status_code != 200:
            return report
        data = session.json()["data"]
        headers = {"X-User-Id": data["userId"], "X-Auth-Token": data["authToken"]}
        try:
            result = call(
                3000, "/api/v1/users.list", headers=headers, params={"count": 100}
            )
            report["list_status"] = result.status_code
            report["mike_chen"] = any(
                x.get("name") == "Mike Chen" for x in result.json().get("users", [])
            )
        finally:
            report["logout"] = call(
                3000, "/api/v1/logout", "POST", headers=headers
            ).status_code
        return report

    checks = {"revision": PIN, "scope": "loopback services only"}
    for domain, fn in (
        ("reddit", reddit),
        ("owncloud", owncloud),
        ("rocketchat", chat),
    ):
        try:
            checks[domain] = fn()
        except Exception as e:
            checks[domain] = {"error": type(e).__name__}
    checks["upstream_npc_configured"] = all(
        os.getenv(k) for k in ("AZURE_OPENAI_API_KEY", "AZURE_MODEL_FOR_ROCKETCHAT_NPC")
    )
    return checks


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    cli.add_argument("out", type=Path)
    args = cli.parse_args()
    data = probe(args.root)
    args.out.write_text(json.dumps(data, indent=2), encoding="utf-8")
    print(json.dumps(data))
