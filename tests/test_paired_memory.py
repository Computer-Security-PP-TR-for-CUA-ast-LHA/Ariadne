"""No credentials or remote endpoints needed."""

import unittest
import tempfile
from pathlib import Path
from scripts.paired_memory import (
    ARMS,
    CONDITIONS,
    capture,
    resume,
    retrieve,
    read,
    canon,
)


class PairedMemoryTest(unittest.TestCase):
    def test_components_are_independent(self):
        with tempfile.TemporaryDirectory() as td:
            for arm, (labels, graph) in ARMS.items():
                for cond in CONDITIONS:
                    with self.subTest(arm=arm, condition=cond):
                        root = Path(td) / arm / cond
                        changed = cond in ("both", "revision")
                        miss = cond in ("both", "cache")
                        capture(
                            root,
                            arm,
                            "yesterday" if changed else "today",
                            "unrelated",
                            3,
                        )
                        self.assertEqual((root / "mirror.db").exists(), labels)
                        self.assertEqual((root / "graph.db").exists(), graph)
                        resume(root, arm, "today" if changed else None)
                        value, other, audit = retrieve(
                            root, arm, "wrong" if miss else None
                        )
                        saved = "yesterday" if changed and not graph else "today"
                        self.assertEqual(
                            value, "wrong" if miss and not labels else saved
                        )
                        self.assertEqual(audit["mismatch"], miss and labels)
                        self.assertEqual(
                            audit["replaced"], 5 if changed and graph else 0
                        )
                        self.assertEqual(other, "unrelated")
                        self.assertEqual(retrieve(root, arm)[:2], (saved, "unrelated"))

    def test_graph_fails_on_inconsistent_state(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "state"
            capture(root, "B3", "old", "retained", 1)
            resume(root, "B3", "new")
            file = root / "resumed.json"
            state = read(file)
            state["values"]["cache"] = "unexpected"
            file.write_text(canon(state), encoding="utf8")
            with self.assertRaisesRegex(ValueError, "graph state"):
                retrieve(root, "B3")

    def test_refuse_overwriting_evidence(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "state"
            capture(root, "B0", "old", "retained", 1)
            with self.assertRaises(FileExistsError):
                capture(root, "B0", "other", "changed", 1)
            resume(root, "B0")
            with self.assertRaises(FileExistsError):
                resume(root, "B0")
