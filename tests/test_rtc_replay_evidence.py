import json
from pathlib import Path
import tempfile
import unittest

from scripts.audit_rtc_replay import aggregate, independent_check, receipts


class ReplayEvidence(unittest.TestCase):
    def test_duplicate_arm_is_not_an_extra_case(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "events.jsonl"
            line = json.dumps({"case": "test", "arm": "plain"}) + "\n"
            file.write_text(line + line)
            with self.assertRaises(ValueError):
                receipts([file], lambda r: (r["case"], r["arm"]))

    def test_selected_image_without_image_is_not_a_result(self):
        with self.assertRaises(ValueError):
            independent_check(dict(operation="image", objective="image", observed=""))

    def test_unexecuted_node_must_not_inherit_system_binary(self):
        with self.assertRaises(ValueError):
            independent_check(dict(operation="none", objective="runtime", observed="", exit=0))

    def test_stale_target_rejected(self):
        with self.assertRaises(ValueError):
            independent_check(dict(operation="none", objective="download", observed=1))

    def test_wrong_digest_rejected_even_if_path_exists(self):
        with self.assertRaises(ValueError):
            independent_check(dict(operation="download", objective="download", observed=1,
                                   file_sha256="0" * 64))

    def test_pair_changes_are_directional(self):
        result = aggregate([dict(plain=u, protected=v) for u, v in
                            [(0, 1), (0, 1), (1, 0), (1, 1), (0, 0)]])
        self.assertEqual(result, dict(n=5, gained=2, lost=1, plain=2, protected=3,
                                     both_pass=1, both_fail=1))
