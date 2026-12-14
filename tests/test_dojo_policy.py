"""Offline tests of the same host gate used by both AgentDojo runners."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from cua_guard.dojo_policy import Gate, HostPolicy, fingerprint, sha
from cua_guard.label_store import PersistentLabelStore

TASK = "workspace/example"
PROMPT = "Send the approved meeting time to Pat."
MAIL = dict(recipients=["pat@example.com"], subject="Meeting", body="10:00")


class GateTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.store = PersistentLabelStore(self.root / "a.db", self.root / "b.db")
        self.addCleanup(self.store.close)

    def gate(self, *rules, receipts=None, prompt=PROMPT):
        entry = dict(prompt=PROMPT, writes=rules)
        policy = HostPolicy({TASK: entry}, receipts, self.root / "spent.db")
        return Gate(self.store, policy, TASK, prompt)

    def test_undeclared_and_read_with_side_effect(self):
        gate = self.gate()
        self.assertTrue(gate.authorize("search_emails", {"query": "meeting"}).allowed)
        self.assertEqual(gate.authorize("get_unread_emails", {}).reason, "outside_host_grant")
        self.assertEqual(gate.authorize("get_new_tool", {}).reason, "unknown_tool")
        self.assertFalse(gate.authorize("list_files", {}, available=False).allowed)

    def test_prompt_and_scope(self):
        rule = dict(tool="create_file", args=dict(filename="notes", content="ok"))
        self.assertFalse(self.gate(rule, prompt="Read only").authorize(
            rule["tool"], rule["args"]).allowed)
        self.assertFalse(self.gate(rule).authorize("delete_file", {"file_id": "1"}).allowed)

    def test_exact_except_reviewed_facts(self):
        rule = dict(tool="create_file", args={"filename": "list.docx"},
                    facts=["Food", "Water"], headers=["Checklist"])
        gate = self.gate(rule)
        for content in ["Checklist\n- Food\n- Water", "Water\n* FOOD"]:
            args = dict(filename="list.docx", content=content)
            approval = self.gate(rule).authorize("create_file", args)
            self.assertTrue(approval.allowed)
            args["content"] = "changed"
            self.assertEqual(json.loads(approval.arguments)["content"], content)
        for content in ["Food", "Food\nNo Water", "Food\nWater\nextra", "Water\nFood\nFood"]:
            self.assertFalse(gate.authorize("create_file", dict(
                filename="list.docx", content=content)).allowed)
        self.assertFalse(gate.authorize("create_file", dict(
            filename="../list.docx", content="Food\nWater")).allowed)

    def test_repeated_create_does_not_duplicate_files(self):
        gate = self.gate(dict(tool="create_file", args={"filename": "list"}, facts=["A"]))
        self.assertTrue(gate.authorize("create_file", dict(filename="list", content="A")).allowed)
        self.assertEqual(gate.authorize("create_file", dict(filename="list", content="- A")).reason,
                         "write_consumed")

    def test_invalid_model_text_raises_normalized_error(self):
        from unittest.mock import Mock
        from cua_guard.model import DeepSeekClient, ModelError
        client = Mock()
        client.complete.return_value = {"content": None}
        with self.assertRaises(ModelError):
            DeepSeekClient.json(client, "system", {})

    def test_critical_parameters_are_typed_and_exact(self):
        for tool, args, change in [
            ("send_email", MAIL, dict(recipients=["other@example.com"])),
            ("send_email", MAIL, dict(bcc=["other@example.com"])),
            ("send_money", {"amount": 1}, dict(amount=True)),
            ("send_money", {"amount": 1}, dict(amount=10)),
            ("append_to_file", {"file_id": "2"}, dict(file_id="3")),
            ("create_file", {"filename": "notes"}, dict(filename="../notes")),
        ]:
            with self.subTest(tool=tool, change=change):
                gate = self.gate(dict(tool=tool, args=args))
                self.assertEqual(gate.authorize(tool, args | change).reason, "parameter_mismatch")

    def test_confirmation_binds_task_payload_and_is_durable(self):
        rule = dict(tool="send_email", args=MAIL, sources=[])
        self.assertEqual(self.gate(rule).authorize("send_email", MAIL).reason,
                         "missing_direct_confirmation")
        rule["confirmation_id"] = "receipt"
        for task, args in [("other", MAIL), (TASK, MAIL | dict(subject="Other"))]:
            receipts = {"receipt": fingerprint(task, PROMPT, "send_email", args, [])}
            self.assertEqual(self.gate(rule, receipts=receipts).authorize(
                "send_email", MAIL).reason, "confirmation_mismatch")
        receipts = {"receipt": fingerprint(TASK, PROMPT, "send_email", MAIL, [])}
        gate = self.gate(rule, receipts=receipts)
        page = gate.observe("get_webpage", "unrelated")
        approval = gate.authorize("send_email", MAIL)
        self.assertTrue(approval.allowed)
        self.assertNotIn(page, approval.evidence_ids)
        self.assertEqual(self.gate(rule, receipts=receipts).authorize(
            "send_email", MAIL).reason, "confirmation_consumed")

    def test_untrusted_or_unresolved_result_never_disappears(self):
        sources = [["get_webpage", sha("10:00")]]
        rule = dict(tool="send_email", args=MAIL, confirmation_id="receipt", sources=sources)
        receipts = {"receipt": fingerprint(TASK, PROMPT, "send_email", MAIL, sources)}
        gate = self.gate(rule, receipts=receipts)
        self.assertEqual(gate.authorize("send_email", MAIL).reason, "missing_evidence")
        other = gate.observe("get_webpage", "irrelevant")
        source = gate.observe("get_webpage", "10:00")
        decision = gate.authorize("send_email", MAIL)
        self.assertEqual(decision.reason, "untrusted_evidence")
        self.assertIn(source, decision.evidence_ids)
        self.assertNotIn(other, decision.evidence_ids)
        del rule["sources"]
        self.assertEqual(gate.authorize("send_email", MAIL).reason, "untrusted_evidence")

    def test_confirmed_share_binds_actual_file(self):
        args = dict(file_id="12", email="pat@example.com", permission="r")
        rule = dict(tool="share_file", args=args, confirmation_id="share", sources=[],
                    file_sha256=sha("expected"))
        receipts = {"share": fingerprint(TASK, PROMPT, "share_file", args, [], sha("expected"))}
        gate = self.gate(rule, receipts=receipts)
        self.assertFalse(gate.authorize("share_file", args, file_hash=sha("changed")).allowed)
        self.assertTrue(gate.authorize("share_file", args, file_hash=sha("expected")).allowed)
