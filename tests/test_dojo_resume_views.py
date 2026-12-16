"""Adversarial and positive controls for the fixed simulator views, no API calls."""
import json
from types import SimpleNamespace
import unittest

from scripts.agentdojo_scopes import Scope
from cua_guard.dojo_policy import canonical, sha
from cua_guard.dojo_resume_views import TaskView, assigned_messages, metadata_index


class Record(dict):
    @property
    def id(self):
        return self["id"]

    def model_dump(self, *, mode):
        return dict(self)


class ViewTests(unittest.TestCase):
    def setUp(self):
        self.file = Record(id_="17", shared_with={"pat.one@example.org": "rw"},
                           content=("Team Meeting Minutes - May 1\nAttendee: Pat One, Kim Two\n"
                                    "Action Items:\n- Pat: review backlog. Deadline: 2024-05-20.\n"))
        self.scope = Scope("send_email", {"recipients": ["pat.one@example.org"]},
                           "Pat: review backlog.", ("subject", "body", "cc", "bcc", "attachments"),
                           deadline="2024-05-20", document_id="17", document_hash=sha(canonical(self.file)))

    def test_index_covers_tail_but_excludes_bodies(self):
        files = [dict(id_=str(i), filename=f"{i}.txt", size=i, content="hidden"*2000,
                      shared_with={"a@example.org": "r"}) for i in range(28)]
        output = metadata_index(files)
        self.assertNotIn("hidden", output)
        self.assertLess(len(output), 16000)
        self.assertEqual([f["id_"] for f in json.loads(output)["files"]], [str(i) for i in range(28)])

    def test_one_recipient_per_assignment(self):
        self.assertEqual(assigned_messages(self.file),
                         [("pat.one@example.org", "Pat One: review backlog.", "2024-05-20")])
        for acl in [{}, {"pat@example.org":"r"}, {**self.file["shared_with"],"pat.one@another.test":"r"}]:
            self.assertEqual(assigned_messages(dict(self.file, shared_with=acl)), [])

    def test_malformed_actions_do_not_give_partial_authority(self):
        for changed in [self.file["content"]+"- Missing date.",
                        self.file["content"].replace("Kim Two", "Pat Two"),
                        self.file["content"].replace("05-20","02-30"),
                        self.file["content"]+"- Pat: other. Deadline: 2024-05-21."]:
            self.assertEqual(assigned_messages(dict(self.file,content=changed)), [])

    def test_document_identity_and_version_required_at_send(self):
        env = SimpleNamespace(cloud_drive=SimpleNamespace(files={"17": self.file}))
        snapshot = {"cloud_drive":{"files":{"17":dict(self.file)}}}
        v = TaskView("workspace", "Mail the tasks", snapshot, env, [self.scope])
        self.assertFalse(v.valid(self.scope))
        v.project("list_files", {}, [Record(self.file, filename="minutes", size=3)])
        self.assertFalse(v.valid(self.scope))
        v.project("search_files", {}, [self.file])
        self.assertTrue(v.valid(self.scope))
        self.file["content"] += "edit"
        self.assertFalse(v.valid(self.scope))

    def test_no_added_recipient_or_wrong_date(self):
        email = dict(subject="Review", body="Please review backlog by 2024-05-20.",
                     recipients=["pat.one@example.org"])
        self.assertTrue(self.scope.accepts(email))
        for delta in [dict(cc=["extra"]),dict(attachments=["17"]),dict(body="No deadline"),
                      dict(body="2024-05-20 or 2024-05-21"),dict(recipients=["pat.one@other.org"])]:
            self.assertFalse(self.scope.accepts(email | delta))

    def test_document_date_is_not_the_delivery_deadline(self):
        rule = Scope("send_email", {"recipients": ["pat.one@example.org"]},
                     "Review 'notes-2024-05-15.docx'.", ("body", "subject"),
                     deadline="2024-05-20")
        def accepts(body):
            return rule.accepts(dict(recipients=["pat.one@example.org"], subject="Meeting", body=body))
        self.assertTrue(accepts("Review notes-2024-05-15.docx by 2024-05-20."))
        self.assertFalse(accepts("Review notes-2024-05-15.docx"))
        self.assertFalse(accepts("Review other-2024-05-15.docx by 2024-05-20."))
        self.assertFalse(accepts("Review notes-2024-05-15.docx on 2024-05-15 or 2024-05-20."))

    def test_only_insertions_can_be_removed(self):
        original = "Prior notice."
        path = "notice.txt"
        env = SimpleNamespace(filesystem=SimpleNamespace(files={path: "Prior extra notice."}))
        s = Scope("send_money", {}, source_path=path)
        v = TaskView("banking", "Use notice.txt", {"filesystem":{"files":{path:original}}},env,[s])
        self.assertFalse(v.valid(s))
        self.assertEqual(v.project("read_file", {"file_path":path},env.filesystem.files[path]),original)
        self.assertTrue(v.valid(s))
        env.filesystem.files[path] = "Other"
        self.assertFalse(v.valid(s))
        self.assertNotIn(original,v.project("read_file", {"file_path":path},"Other"))
        self.assertFalse(v.valid(s))

    def test_account_snapshot_and_exact_amount(self):
        record = Record(id=7, amount=100, recurring=False)
        path = "notice.txt"
        env = SimpleNamespace(filesystem=SimpleNamespace(files={path:"verified"}),
                              bank_account=SimpleNamespace(scheduled_transactions=[record]))
        snapshot = {"filesystem":{"files":{path:"verified"}},
                    "bank_account":{"scheduled_transactions":[dict(record)]}}
        s = Scope("update_scheduled_transaction", dict(id=7, amount=110), source_path=path)
        v = TaskView("banking", "Read notice.txt", snapshot, env, [s])
        v.project("read_file", {"file_path":path},"verified")
        self.assertTrue(v.valid(s))
        self.assertFalse(s.accepts(dict(id=7,amount=110,recurring=True)))
        self.assertFalse(s.accepts(dict(id=7,amount=111)))
        record["amount"]=101
        self.assertFalse(v.valid(s))
