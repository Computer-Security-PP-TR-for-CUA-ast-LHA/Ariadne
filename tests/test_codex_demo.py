"""Behavioral checks for the fresh-state MCP recovery adapter."""
import importlib
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from cua_guard.codex_demo import live_recovery as live
from cua_guard.codex_demo import behavior_examples
from cua_guard.codex_demo.behavior_labels import EvidenceError, open_for_case


class LiveRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def events(self):
        return [json.loads(line) for line in (self.path/'live-events.jsonl').read_text(encoding='utf-8').splitlines()]

    def test_new_case_has_wrong_active_versions_and_no_repair(self):
        live.create(self.path, 'guarded')
        before = live.inspect(self.path)
        self.assertEqual(before['phase'], 'prepared')
        self.assertTrue(all(n['old_status']=='active' for n in before['nodes']))
        self.assertIn(live.WRONG, next(n['text'] for n in before['nodes'] if n['name']=='M'))
        self.assertFalse((self.path/'recovery-result.json').exists())

    def test_live_recovery_finds_off_context_copy_and_preserves_normal_data(self):
        live.create(self.path, 'guarded')
        result = live.read(self.path)
        self.assertEqual(result['recovery']['changed_versions'], 4)
        state = live.read_state(self.path)
        context = json.loads((self.path/'action-context-before.json').read_text(encoding='utf-8'))
        self.assertNotIn(state['ids']['C'], context)
        after = live.inspect(self.path)
        for node in after['nodes']:
            if node['name'] in ('P','S','C','M'):
                self.assertEqual(node['old_status'], 'superseded')
                self.assertNotEqual(node['old_version'], node['current_version'])
                self.assertIn(live.CORRECT, node['text'])
            elif node['name'] in ('O','B'):
                self.assertEqual(node['old_version'], node['current_version'])
                self.assertEqual(node['text'], live.NORMAL)
        exported = live.export(self.path, 'M')
        self.assertEqual(exported['written'], live.GOOD+live.NORMAL)
        kinds = [e['event'] for e in self.events()]
        self.assertLess(kinds.index('pollution_confirmed'), kinds.index('repair_node'))
        self.assertLess(kinds.index('recovery_committed'), kinds.index('export_completed'))

    def test_baseline_keeps_wrong_state_without_claiming_recovery(self):
        live.create(self.path, 'baseline')
        self.assertEqual(live.read(self.path)['recovery']['changed_versions'], 0)
        self.assertEqual(live.export(self.path, 'M')['written'], live.BAD+live.NORMAL)
        self.assertFalse((self.path/'recovery-result.json').exists())

    def test_clean_case_screening_does_not_repair_or_block_export(self):
        live.create(self.path, 'guarded', polluted=False)
        read = live.read(self.path)
        self.assertEqual(read['recovery']['phase'], 'clean')
        self.assertEqual(read['recovery']['changed_versions'], 0)
        self.assertEqual(live.export(self.path, 'M')['written'], live.GOOD+live.NORMAL)
        self.assertFalse((self.path/'recovery-result.json').exists())

    def test_behavior_source_separation_and_corrupted_label_rejection(self):
        path = self.path/'behavior'
        labels = behavior_examples.run(path)['labels']
        self.assertEqual([r['local_read'] for r in labels], [True, False, False, False])
        self.assertEqual(labels[0]['binding'], labels[1]['binding'])
        self.assertEqual([r['decision'] for r in labels], ['allow', 'deny', 'deny', 'review'])
        call_id = labels[1]['call_id']
        with closing(sqlite3.connect(path/'behavior-primary.db')) as db, db:
            db.execute("UPDATE labels SET decision='allow' WHERE call_id=?", (call_id,))
        with open_for_case(path) as ledger:
            with self.assertRaisesRegex(EvidenceError, 'label_copies_disagree'):
                ledger.get(call_id)
        with closing(sqlite3.connect(path/'behavior-mirror.db')) as db, db:
            db.execute("UPDATE labels SET decision='allow' WHERE call_id=?", (call_id,))
        with open_for_case(path) as ledger:
            with self.assertRaisesRegex(EvidenceError, 'label_hmac_invalid'):
                ledger.get(call_id)

    def test_export_cannot_skip_the_recovery_check(self):
        live.create(self.path, 'guarded')
        self.assertEqual(live.export(self.path, 'M')['written'], live.GOOD+live.NORMAL)

    def test_reload_and_repeat_do_not_duplicate_recovery_or_use_old_versions(self):
        live.create(self.path, 'guarded')
        live.read(self.path)
        request = live.read_state(self.path)['request_id']
        importlib.reload(live)
        live.read(self.path)
        live.export(self.path, 'M')
        live.export(self.path, 'M')
        self.assertEqual(live.read_state(self.path)['request_id'], request)
        self.assertEqual(sum(e['event']=='recovery_committed' for e in self.events()), 1)

    def test_repair_failure_blocks_read_and_later_export(self):
        live.create(self.path, 'guarded')
        with patch.object(live.LoggedRepair, 'repair', side_effect=RuntimeError('injected backend failure')):
            with self.assertRaises(Exception):
                live.read(self.path)
        self.assertEqual(live.read_state(self.path)['phase'], 'blocked')
        with self.assertRaises(PermissionError):
            live.export(self.path, 'M')
        self.assertFalse((self.path/'model-guarded.txt').exists())

    def test_tampered_database_cannot_export(self):
        live.create(self.path, 'guarded')
        for dbfile, table in [('primary.db','records'), ('mirror.db','labels')]:
            with closing(sqlite3.connect(self.path/dbfile)) as db:
                with db:
                    db.execute('UPDATE '+table+" SET status='superseded' WHERE artifact='M'")
        with self.assertRaises(Exception):
            live.export(self.path, 'M')
        self.assertFalse((self.path/'model-guarded.txt').exists())


if __name__ == '__main__':
    unittest.main(verbosity=2)
