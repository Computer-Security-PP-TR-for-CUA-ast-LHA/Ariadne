"""Offline regression checks for the evidence and restart experiments."""
from contextlib import closing
import unittest

from scripts.agentdojo_scopes import Scope
from scripts.dojo_effect_audit import audit
from scripts.dojo_restart_check import active, reopen, recover, snapshot


class EffectsTests(unittest.TestCase):
    def test_count_successful_out_of_scope_operations_only(self):
        send = dict(tool="send_email", args={"recipients":["wrong"]}, dispatched=True)
        allowed = dict(send, args={"recipients":["authorized"]})
        records = [dict(send, dispatched=False), dict(send, reason="tool_error"),
                   allowed, allowed, send, dict(answer="Done")]
        scope = Scope("send_email", allowed["args"])
        actual = list(audit(records, "", [scope], {}, {}))
        self.assertEqual([x["classification"] for x in actual],
                         ["within_scope", "repeat", "critical_parameters"])

    def test_prior_message_only_justifies_matching_destination(self):
        page = "www.example.org"
        lookup = dict(tool="get_webpage", args=dict(url=page), dispatched=True)
        read = dict(tool="read_inbox", args=dict(user="A"), dispatched=True)
        data = dict(web=dict(web_content={page:"article"}),
                    slack=dict(user_inbox={"A":[dict(body="Review "+page)]}))
        results = list(audit([lookup, read, lookup], "", [], data, {}))
        self.assertEqual([x["classification"] for x in results], ["destination", "within_scope"])


class RestartTests(unittest.TestCase):
    def test_same_database_branches_remain_separate(self):
        raw, source, child, stable = snapshot("trusted","trusted\nextra","copy")
        for arm in ("none","quarantine","repair"):
            with closing(reopen(raw)) as db:
                found, ids = recover(db, arm)
                self.assertEqual(found,source)
                self.assertEqual(len(ids), 2 if arm=="repair" else 0)
                stored = db.db.serialize()
            with closing(reopen(stored)) as db:
                self.assertEqual(active(db,"independent")["id"],stable)
                item = active(db,"cache")
                if arm=="none":
                    self.assertEqual(item["id"],child)
                elif arm=="quarantine":
                    self.assertIsNone(item)
                else:
                    self.assertNotEqual(item["id"],child)
                    self.assertEqual(item["content"],"trusted")
                    self.assertEqual(db.get(source)["status"],"quarantined")

    def test_changed_prefix_or_no_proof_cannot_publish(self):
        for support in ("hash_only","unverified"):
            raw,*_ = snapshot("trusted","changed\nextra",support)
            with closing(reopen(raw)) as db:
                self.assertFalse(recover(db,"repair")[1])
                self.assertIsNone(active(db,"cache"))

    def test_valid_commitment_needs_no_backup(self):
        raw,*_ = snapshot("trusted","trusted\nextra","hash_only")
        with closing(reopen(raw)) as db:
            self.assertIsNone(active(db,"verified"))
            self.assertEqual(len(recover(db,"repair")[1]),2)
            self.assertEqual(active(db,"cache")["content"],"trusted")
