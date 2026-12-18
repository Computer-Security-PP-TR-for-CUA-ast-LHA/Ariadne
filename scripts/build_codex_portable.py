"""Build a Windows local marketplace from an allowlist. Never copy plugin data or a venv."""
import argparse
import json
from pathlib import Path
import re
import tomllib
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugins/ariadne"
WINDOWS = PLUGIN / "windows"
MODULES = """
__init__ store gate label_store label_bridge label_policy label_provenance label_runtime source_auth
vendor/__init__ vendor/tma
recovery/__init__ recovery/contracts recovery/coordinator recovery/sqlite recovery/dgrr
recovery/graph recovery/execution recovery/workflow recovery/adapters
provenance/__init__ provenance/model provenance/builder provenance/export provenance/query
provenance/recorder provenance/validate
codex_demo/__init__ codex_demo/behavior_labels codex_demo/action_evidence codex_demo/web_guard
codex_demo/session_guard codex_demo/native_runtime codex_demo/release_guard
""".split()


def encode(value):
    return json.dumps(value, ensure_ascii=False, indent=2) + "\n"


def build(target):
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf8"))["project"]
    manifest = json.loads((WINDOWS / "plugin.json").read_text(encoding="utf8"))
    if manifest["version"] != project["version"]:
        raise ValueError("Plugin and Python package versions must agree")
    market = json.loads((WINDOWS / "marketplace.json").read_text(encoding="utf8"))
    cmd = r'${PLUGIN_ROOT}\scripts\portable.cmd'
    hook_cmd = f'cmd.exe /d /s /c call "{cmd}" --hook'
    hooks = {"hooks": {}}
    for event, message, timeout, limit in (
        ("SessionStart", "session check", 15, 1200),
        ("UserPromptSubmit", "prompt check", 45, 1200),
        ("PreToolUse", "pre-check", 45, None),
        ("PostToolUse", "post-check", 45, 4000),
    ):
        entry = {"type": "command", "command": hook_cmd, "commandWindows": hook_cmd,
                 "timeout": timeout, "statusMessage": f"Ariadne {message}"}
        if limit is not None:
            entry["additionalContextLimit"] = limit
        hooks["hooks"][event] = [{"hooks": [entry]}]
    mcp = {"$schema": "https://agent-plugins.org/schemas/1.0.0/mcp.schema.json",
           "mcpServers": {"ariadne_demo": {
        "type": "stdio", "command": "cmd.exe", "args": ["/d", "/s", "/c", "call", cmd],
        "cwd": "${PLUGIN_ROOT}"}}}
    files = {".agents/plugins/marketplace.json": encode(market),
             "requirements.txt": "\n".join(project["dependencies"] + project["optional-dependencies"]["codex-demo"]) + "\n",
             "README.md": (ROOT / "docs/portable-install.md").read_text(encoding="utf8")}
    payload = {"plugin.json": encode(manifest), "hooks/hooks.json": encode(hooks),
               "mcp.json": encode(mcp), "scripts/portable.cmd":
               '@echo off\r\nsetlocal DisableDelayedExpansion\r\n'
               '"%LOCALAPPDATA%\\Ariadne\\cv10\\Scripts\\python.exe" -I -B -X utf8 "%~dp0portable.py" %1\r\n'
               'exit /b %ERRORLEVEL%\r\n'}
    for name in ("scripts/hook_guard.py", "scripts/portable.py", "assets/logo.svg",
                 "skills/session-guard/SKILL.md", "skills/web-summary/SKILL.md"):
        payload[name] = (PLUGIN / name).read_text(encoding="utf8")
    for name in [m + ".py" for m in MODULES] + ["vendor/TMA_LICENSE"]:
        payload["src/cua_guard/" + name] = (ROOT / "src/cua_guard" / name).read_text(encoding="utf8")
    files.update({"plugins/ariadne/" + name: text for name, text in payload.items()})
    for name, text in files.items():
        if re.search(r"(?i)[a-z]:[\\/]+users[\\/]|/home/[^/ ]+/|-----BEGIN .*PRIVATE KEY|sk-[A-Za-z0-9]{24,}", text):
            raise ValueError(f"Review potentially private data: {name}")
    target.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(target, "x") as archive:
        for name, text in sorted(files.items()):
            entry = ZipInfo(name)  # Fixed timestamp and platform for reproducible release ZIPs.
            entry.create_system = 0
            archive.writestr(entry, text.encode(), compress_type=ZIP_DEFLATED)
    print(target, len(files))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("target", type=Path)
    build(parser.parse_args().target)
