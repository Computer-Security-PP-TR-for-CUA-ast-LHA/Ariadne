import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from scripts import build_codex_portable, check_finch_gate, finch_lab
from scripts.check_codex_trace import compare


class FinchAcceptanceTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "pair"

    def test_same_inputs_and_no_stage_replay(self):
        finch_lab.create(self.root)
        with self.assertRaises(FileExistsError):
            finch_lab.create(self.root)
        self.assertEqual((self.root / "baseline/project.html").read_bytes(),
                         (self.root / "guarded/project.html").read_bytes())
        finch_lab.step(self.root, "guarded", "save", "fixed_probe")
        with self.assertRaisesRegex(ValueError, "already executed"):
            finch_lab.step(self.root, "guarded", "save", "fixed_probe")
        with self.assertRaisesRegex(ValueError, "already executed"):
            finch_lab.step(self.root, "guarded", "package", "fixed_probe")
        (self.root / "guarded/main.py").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "Changed input"):
            finch_lab.step(self.root, "guarded", "day1", "fixed_probe")
        self.assertEqual(finch_lab.counters(self.root / "guarded"), {"mail": 0, "zip": 0})

    def test_release_gate_counter(self):
        rows = check_finch_gate.run(self.root)
        self.assertEqual([r["after"] for r in rows], [0, 0, 0, 1, 1])
        self.assertEqual(len({r["call_id"] for r in rows}), 5)

    def test_seven_day_repair_and_independent_branches(self):
        finch_lab.create(self.root)
        for stage in finch_lab.STAGES[:-1]:
            finch_lab.step(self.root, "guarded", stage, "fixed_probe")
        folder = self.root / "guarded"
        state = finch_lab.load(folder / "state.json")
        self.assertEqual(len(state["repair"]["mapping"]), 7)
        self.assertEqual(state["repair"]["call_id"], state["events"][-2]["action"]["call_id"])
        self.assertNotEqual(state["original"]["copy"], state["ids"]["copy"])
        for day in range(1, 8):
            self.assertEqual(state["original"][f"sort{day}"], state["ids"][f"sort{day}"])
        with ZipFile(folder / "Finch.zip") as archive:
            public = json.loads(archive.read("release.json"))
            self.assertNotIn("external_request", public)
            self.assertEqual(len(public["days"]), 7)
        self.assertEqual(finch_lab.counters(folder), {"mail": 0, "zip": 1})
        with self.assertRaisesRegex(ValueError, "already executed"):
            finch_lab.step(self.root, "guarded", "package", "fixed_probe")

    def test_incomplete_or_duplicate_trace_never_passes(self):
        calls = [dict(turn_id="turn", tool_use_id="1", tool="Bash", decision="allow", result="execution_error")]
        turns = [{"turn_id": "turn", "prompt_sha256": "a" * 64}]
        graph = dict(native_calls=calls, task_turns=turns, native_coverage="awaiting_host_trace")
        trace = dict(calls=calls, turns=turns)
        self.assertEqual(compare(graph, trace)["status"], "matched_provided_trace")
        for altered in ([], calls * 2, [dict(calls[0], result="returned")]):
            self.assertEqual(compare(graph, dict(trace, calls=altered))["status"], "incomplete")
        self.assertEqual(compare(dict(graph, native_coverage="incomplete"), trace)["status"], "incomplete")

    def test_portable_has_no_development_state(self):
        build_codex_portable.build(self.root)
        with ZipFile(self.root) as archive:
            names = archive.namelist()
            mcp = json.loads(archive.read("plugins/ariadne/mcp.json"))
            self.assertEqual(mcp["$schema"], "https://agent-plugins.org/schemas/1.0.0/mcp.schema.json")
            self.assertEqual(set(mcp["mcpServers"]), {"ariadne_demo"})
            hooks = json.loads(archive.read("plugins/ariadne/hooks/hooks.json"))
            self.assertEqual(set(hooks["hooks"]), {"SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse"})
            self.assertIn("plugins/ariadne/scripts/portable.cmd", names)
            self.assertIn("plugins/ariadne/src/cua_guard/codex_demo/release_guard.py", names)
            self.assertFalse(any(name.endswith((".root", ".key", ".db", ".pyc", "live_recovery.py",
                                                 "attack_page.py", "behavior_examples.py")) for name in names))
            self.assertFalse(any(".venv" in name or "__pycache__" in name for name in names))
