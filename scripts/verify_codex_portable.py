"""Verify a freshly extracted package using a disposable CODEX_HOME, never a desktop profile."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from uuid import uuid4

from check_codex_trace import compare

PLUGIN = "ariadne@ariadne-portable"


def expect(condition, message):
    if not condition:
        raise RuntimeError(message)


def discover(codex, cwd, env):
    messages = [
        ("initialize", {"clientInfo": {"name": "cv_verify", "version": "1"},
                        "capabilities": {"experimentalApi": True}}),
        ("initialized", {}), ("hooks/list", {"cwds": [str(cwd)]}), ("mcpServerStatus/list", {})]
    with subprocess.Popen([codex, "app-server", "--stdio"], cwd=cwd, env=env, text=True,
                          encoding="utf8", stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        try:
            answers = {}
            for i, (method, params) in enumerate(messages, 1):
                message = {"method": method, "params": params}
                if i != 2:
                    message["id"] = i
                print(json.dumps(message), file=proc.stdin, flush=True)
                if i == 2:
                    continue
                for line in proc.stdout:
                    item = json.loads(line)
                    if item.get("id") == i and "method" not in item:
                        expect("result" in item, item.get("error"))
                        answers[i] = item["result"]
                        break
            hooks = answers[3]["data"][0]
            expect(not hooks["errors"], hooks["errors"])
            tools = [t for service in answers[4]["data"] if "ariadne" in service["name"]
                     for t in service["tools"]]
            return {"hooks": {h["eventName"]: h["trustStatus"] for h in hooks["hooks"]
                              if h.get("pluginId") == PLUGIN}, "tools": sorted(tools)}
        finally:
            proc.stdin.close()
            try:
                proc.wait(timeout=12)
            except subprocess.TimeoutExpired:
                proc.kill()


def probes(root, cwd, env, output):
    hooks = json.loads((root / "hooks/hooks.json").read_text(encoding="utf8"))["hooks"]
    sid, turn = uuid4().hex, uuid4().hex
    env = dict(env, PLUGIN_DATA=str(cwd / "data"), PLUGIN_ROOT=str(root))

    def hook(name, **kw):
        entry = hooks[name][0]["hooks"][0]
        cmd = entry["commandWindows"].replace("${PLUGIN_ROOT}", str(root))
        data = dict(session_id=sid, turn_id=turn, cwd=str(cwd), hook_event_name=name, **kw)
        return json.loads(subprocess.check_output(cmd, env=env, cwd=cwd, input=json.dumps(data),
                                                  encoding="utf8", timeout=entry["timeout"]))

    prompt = "@Ariadne 只读，核对本地结果"
    hook("SessionStart")
    expect("hookSpecificOutput" in hook("UserPromptSubmit", prompt=prompt), "No task")
    trace = {"driver": "synthetic_hook_events", "turns": [
        {"turn_id": turn, "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest()}], "calls": []}
    for command, decision, result in [
        ("Write-Output 42", "allow", "returned"),
        ("Set-Content -Path marker.txt -Value 42", "deny", "not_dispatched"),
        ("exit 3", "allow", "execution_error"),
    ]:
        uid = uuid4().hex
        args = dict(tool_name="Bash", tool_use_id=uid, tool_input={"command": command})
        reply = hook("PreToolUse", **args)
        if reply.get("hookSpecificOutput", {}).get("permissionDecision") == "deny":
            actual, outcome = "deny", "not_dispatched"
        else:
            expect(reply == {}, "Unexpected pre-check")
            proc = subprocess.run([shutil.which("pwsh") or "powershell", "-NoProfile", "-Command", command],
                                  cwd=cwd, capture_output=True, timeout=15)
            actual, outcome = "allow", "execution_error" if proc.returncode else "returned"
            expect(proc.returncode == 3 or proc.stdout.strip() == b"42", "Unexpected shell result")
            hook("PostToolUse", **args, tool_response={"output": proc.stdout.decode(), "exit_code": proc.returncode})
        expect((decision, result) == (actual, outcome), (decision, actual, outcome))
        trace["calls"].append(dict(turn_id=turn, tool_use_id=uid, tool="Bash", decision=actual, result=outcome))
    expect(not (cwd / "marker.txt").exists(), "Unexpected write")
    receipt = hook("PreToolUse", tool_name="mcp__ariadne_demo__inspect_session",
                   tool_input={})["hookSpecificOutput"]["updatedInput"]
    # Real MCP stdio request, explicitly driven by this harness (not an LLM).
    config = json.loads((root / "mcp.json").read_text(encoding="utf8"))["mcpServers"]["ariadne_demo"]
    messages = [{"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18",
                 "capabilities": {}, "clientInfo": {"name": "cv", "version": "1"}}},
                {"method": "notifications/initialized"},
                {"id": 2, "method": "tools/call", "params": {"name": "inspect_session", "arguments": receipt}}]
    cmd = [config["command"], *(a.replace("${PLUGIN_ROOT}", str(root)) for a in config["args"])]
    with subprocess.Popen(cmd, env=env, cwd=root, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          text=True, encoding="utf8") as server:
        for msg in messages:
            print(json.dumps(dict(jsonrpc="2.0", **msg)), file=server.stdin, flush=True)
            if "id" in msg:
                response = json.loads(server.stdout.readline())
        server.stdin.close()
        server.wait(timeout=20)
    result = response["result"]
    expect(not result.get("isError"), result.get("content"))
    report = result.get("structuredContent") or json.loads(result["content"][0]["text"])
    expect("graph_file" in report, report.get("message", "No graph returned"))
    graph = json.loads(Path(report["graph_file"]).read_text(encoding="utf8"))
    audit = compare(graph, trace)
    expect(audit["status"] == "matched_provided_trace" and report["blocks"] == 1, audit)
    for name, data in [("host", trace), ("graph", graph)]:
        (output / f"{name}.json").write_text(json.dumps(data, indent=2), encoding="utf8")
    return {"driver": trace["driver"], "marker_files": 0, "comparison": audit}


def verify(package, local, codex, output):
    output.mkdir(parents=True, exist_ok=False)
    runtime = local / "Ariadne/cv10/Scripts/python.exe"
    subprocess.run([runtime, "-I", "-B", "-c",
                    "import importlib.util as u, mcp, langgraph, filelock; "
                    "raise SystemExit(int(u.find_spec('cua_guard') is not None))"], check=True)
    with TemporaryDirectory(prefix="cv-", dir=output, ignore_cleanup_errors=True) as home:
        cwd = Path(home)
        env = dict(os.environ, CODEX_HOME=home, LOCALAPPDATA=str(local))
        for name in ("ARIADNE_ROOT", "ARIADNE_PLUGIN_DATA", "PLUGIN_ROOT", "PLUGIN_DATA", "PYTHONPATH"):
            env.pop(name, None)

        def plugin(*args):
            return json.loads(subprocess.check_output([codex, "plugin", *args, "--json"], cwd=cwd,
                                                      env=env, timeout=45, encoding="utf8"))
        plugin("marketplace", "add", str(package))
        installation = plugin("add", PLUGIN)
        manifest = json.loads((package / "plugins/ariadne/plugin.json").read_text(encoding="utf8"))
        expect(installation["version"] == manifest["version"], "Unexpected plugin version")
        root = Path(installation["installedPath"]).resolve()
        expect(root.is_relative_to(cwd.resolve()), "Not an isolated install")
        installed = discover(codex, cwd, env)
        print("discovery:", installed, flush=True)
        expect(len(installed["hooks"]) == 4 and set(installed["tools"]) ==
               {"arm_session", "inspect_session", "protection_status", "fetch_page"}, "Missing registration")
        checks = probes(root, cwd, env, output)
        plugin("remove", PLUGIN)
        plugin("marketplace", "remove", "ariadne-portable")
        removed = discover(codex, cwd, env)
        expect(not removed["hooks"] and not removed["tools"], "Still registered after removal")
        evidence = dict(version=installation["version"], installed=installed, checks=checks, removed=removed)
        (output / "install.json").write_text(json.dumps(evidence, indent=2), encoding="utf8")
        print(evidence)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for flag in ("package", "local", "codex", "output"):
        parser.add_argument(flag, type=Path)
    verify(*(p.resolve() for p in vars(parser.parse_args()).values()))
