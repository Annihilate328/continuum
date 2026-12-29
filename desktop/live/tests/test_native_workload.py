"""Synthetic ledgers only. Workload is a scoped advisory, never a closure decision."""
from contextlib import closing
import json
import sys
from pathlib import Path
import unittest
from unittest.mock import patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify_native_team
import verify_native_relay
import native_team
import store


class Workload(unittest.TestCase):
    def fixture(self, case):
        self.addCleanup(case.doCleanups)
        case.setUp()
        return case

    def setUp(self):
        self.t = self.fixture(verify_native_team.Team())
        row = self.t.create('research')
        self.pid, self.t.tid = row['project'], row['task']

    def counts(self):
        before = self.t.db.read_bytes()
        result = native_team.workload(self.t.db, self.pid, self.t.owner)
        self.assertEqual(before, self.t.db.read_bytes())
        return result

    def test_progress_uses_existing_basis_recheck_and_closure(self):
        t = self.t
        self.assertEqual(self.counts(), dict(tasks=1, remaining=2, pending=0, ready=0))
        work, early = t.start('research'), t.start('review')
        self.assertEqual(self.counts(), dict(tasks=1, remaining=2, pending=2, ready=0))
        t.finish(early)
        t.finish(work)
        self.assertEqual(self.counts(), dict(tasks=1, remaining=1, pending=0, ready=0))
        t.finish(t.start('review'))
        self.assertEqual(self.counts(), dict(tasks=1, remaining=0, pending=0, ready=1))
        t.close()
        self.assertIsNone(self.counts())

    def test_only_this_project_and_current_owner(self):
        t = self.t
        t.create('sensitive')
        with patch.dict('os.environ', CODEX_THREAD_ID=str(uuid4())):
            t.create('research')
        other = t.project / 'another-project'
        other.mkdir()
        with patch.object(t, 'project', other):
            second = t.create('research')['project']
        self.assertNotEqual(self.pid, second)
        with patch.object(native_team, 'read', wraps=native_team.read) as replay:
            self.assertEqual(self.counts(), dict(tasks=2, remaining=4, pending=0, ready=0))
            self.assertEqual(replay.call_count, 2)
        self.assertEqual(native_team.workload(t.db, second, t.owner)['tasks'], 1)
        with closing(store._connect(t.db)) as db:
            db.execute("UPDATE projects SET status='trashed' WHERE id=?", (second,))
        self.assertIsNone(native_team.workload(t.db, second, t.owner))
        self.assertIsNone(native_team.workload(t.db, self.pid, str(uuid4())))
        self.assertIsNone(native_team.workload(t.db, self.pid, None))
        missing = t.db.with_name('absent.db')
        self.assertIsNone(native_team.workload(missing, self.pid, t.owner))
        self.assertFalse(missing.exists())

    def test_suspended_and_cancelled_tasks_do_not_signal_readiness(self):
        self.t.emit('task.transition', status='paused', expected_version=2, evidence='hold')
        self.assertIsNone(self.counts())
        self.t.emit('task.transition', status='cancelled', expected_version=3, evidence='cancel')
        self.assertIsNone(self.counts())
        self.t.create('simple')
        store.apply(self.t.db, dict(action='event.record', project_id=self.pid,
                                    kind='control.global', source='local', evidence=dict(paused=True)))
        self.assertIsNone(self.counts())

    def test_bad_plan_or_server_project_is_unknown(self):
        with closing(store._connect(self.t.db)) as db:
            for origin in (dict(owner=self.t.owner, server_project='server', plan={'required': []}),
                           dict(owner=self.t.owner), dict(owner=self.t.owner, plan={})):
                db.execute("UPDATE events SET evidence=? WHERE kind='dialogue.native'", (json.dumps(origin),))
                self.assertIsNone(self.counts())

    def test_accepted_handoff_moves_counts_but_freeze_does_not(self):
        f = self.fixture(verify_native_relay.Transfer())
        self.assertEqual(native_team.workload(f.t.db, f.pid, f.t.owner)['remaining'], 1)
        f.bind(f.issue())
        for owner in (f.t.owner, f.target):
            self.assertIsNone(native_team.workload(f.t.db, f.pid, owner))
        f.resume()
        self.assertIsNone(native_team.workload(f.t.db, f.pid, f.t.owner))
        self.assertEqual(native_team.workload(f.t.db, f.pid, f.target),
                         dict(tasks=1, remaining=1, pending=0, ready=0))


if __name__ == '__main__':
    unittest.main()
