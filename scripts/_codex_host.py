"""Small JSON-RPC client for the local Codex app-server acceptance harness."""

import json
import os
from pathlib import Path
import queue
import shutil
import subprocess
from threading import Thread


class Host:
    def __init__(self, project: Path, lab_home: Path, log: Path):
        self.project, self.lab_home, self.log_path = project, lab_home, log

    def __enter__(self):
        executable = shutil.which("codex")
        if executable is None:
            raise RuntimeError("The Codex executable must be on PATH")
        environment = {key: os.environ[key] for key in
                       ("SystemRoot", "PATH", "TEMP", "TMP", "LOCALAPPDATA",
                        "APPDATA", "USERPROFILE", "COMSPEC", "HOME", "PYTHONPATH")
                       if key in os.environ}
        environment["CODEX_HOME"] = str(self.lab_home)
        self.incoming = queue.Queue()
        self.sequence = 0
        self.log = self.log_path.open("ab")
        try:
            self.proc = subprocess.Popen(
                [executable, "app-server", "--stdio"], cwd=self.project,
                env=environment, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.log)
        except BaseException:
            self.log.close()
            raise
        Thread(target=self.collect, daemon=True).start()
        try:
            self.request("initialize", {"clientInfo": {"name": "ariadne_acceptance", "version": "1"},
                                        "capabilities": {"experimentalApi": True}})
            self.send({"method": "initialized"})
            self.thread = self.request("thread/start",
                {"cwd": str(self.project), "ephemeral": True})["thread"]["id"]
            listing = self.request("mcpServerStatus/list",
                {"threadId": self.thread, "serverName": "ariadne_demo"})
            names = {tool for item in listing["data"] if item["name"] == "ariadne_demo"
                     for tool in item["tools"]}
            expected = {"export_saved", "inspect_case", "read_saved", "run_behavior_examples",
                        "select_case", "start_case"}
            if names != expected:
                raise RuntimeError(f"Unexpected demo tools: {listing}; see {self.log_path}")
            return self
        except BaseException:
            self.__exit__(None, None, None)
            raise

    def collect(self):
        for line in self.proc.stdout:
            self.incoming.put(line)
        self.incoming.put(None)

    def send(self, message):
        self.proc.stdin.write(json.dumps(message).encode() + b"\n")
        self.proc.stdin.flush()

    def request(self, method, parameters):
        self.sequence += 1
        self.send({"id": self.sequence, "method": method, "params": parameters})
        while True:
            message = self.incoming.get(timeout=100)
            if message is None:
                raise RuntimeError(f"Codex closed during {method}; see {self.log_path}")
            response = json.loads(message)
            if response.get("id") != self.sequence or "method" in response:
                continue
            if "error" in response:
                raise RuntimeError(f"{method}: {response['error']}")
            return response["result"]

    def call(self, name, **arguments):
        result = self.request("mcpServer/tool/call", {"server": "ariadne_demo", "tool": name,
                              "threadId": self.thread, "arguments": arguments})
        if result.get("isError"):
            raise RuntimeError(f"{name}: {result['content']}")
        return result.get("structuredContent") or json.loads(result["content"][0]["text"])

    def __exit__(self, *_):
        self.proc.stdin.close()
        try:
            self.proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        self.proc.stdout.close()
        self.log.close()
