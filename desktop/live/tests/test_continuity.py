"""Offline recovery tests. Every ledger is created in an empty temporary directory."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import os
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import continuity
import jobs
import native_team
import store


class Continuity(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.db = self.root / 'isolated.db'
        self.owner = str(uuid4())
        self.enterContext(patch.dict(os.environ, CODEX_THREAD_ID=self.owner))
        self.scope = dict(project_id='p', task_id='t', source=native_team.SOURCE)
        self.resume_args = (self.db, 'p', 't', 3)
        store.apply(self.db, dict(action='project.create', project_id='p', source=native_team.SOURCE,
                                  root=str(self.root), name='local'))
        store.apply(self.db, dict(self.scope, action='task.create', title='private title'))
        self.event('dialogue.native', owner=self.owner)
        self.transition('running', 1)

    def event(self, kind, **body):
        return store.apply(self.db, dict(self.scope, kind=kind, action='event.record',
                                         evidence=body))['event']['id']

    def transition(self, status, version):
        return store.apply(self.db, dict(self.scope, action='task.transition', status=status,
                                         expected_version=version, evidence='transition'))

    def item(self):
        return continuity.report(self.db)['items'][0]

    def reserve(self):
        cmd = dict(project_id='p', task_id='t', request_id='j', expected_version=2,
                   model='offline', instruction='do not run')
        self.assertTrue(jobs.reserve(self.db, cmd, admit=lambda db: None)[1])
        return cmd

    def test_no_write_or_goal_disclosure(self):
        empty = self.db.with_name('absent.db')
        self.assertFalse(continuity.report(empty)['items'])
        self.assertFalse(empty.exists())
        before = self.db.read_bytes()
        self.assertEqual(self.item()['state'], 'resumable')
        self.assertNotIn('private title', json.dumps(self.item()))
        self.assertNotIn(self.owner, json.dumps(self.item()))
        self.assertEqual(self.db.read_bytes(), before)
        self.assertFalse(continuity.report(self.db, project_id='other')['items'])
        self.assertRaises(store.StoreError, continuity.report, self.db, task_id='t')

    def test_native_roundtrip_preserves_original_plan(self):
        import dialogue
        root = str(self.root)
        isolated = self.root / 'native.db'
        with patch.object(dialogue, 'DB', isolated), patch.object(dialogue.ws, 'directory', return_value=self.root):
            request_id = str(uuid4())
            command = dict(action='task.create', goal='offline', profile='sensitive', reason='offline')
            receipt = dialogue.record_native(root, None, command, request_id=request_id)
            pid, tid = receipt['project'], receipt['task']
            paused = dialogue.record_native(root, tid, dict(action='task.transition', status='paused',
                                            expected_version=receipt['version'], evidence='offline'))
            resumed = continuity.resume(isolated, pid, tid, paused['version'])
            original = dialogue.record_native(root, None, command, request_id=request_id)
            self.assertTrue(original['reused'])
            self.assertEqual(original['version'], resumed['version'])
            self.assertEqual(original['task'], tid)
            reconnect = dialogue.connection(root)['tasks']
            self.assertEqual(len(reconnect), 1)
            self.assertEqual(reconnect[0]['team']['missing'], ['test', 'security'])
            self.assertFalse(reconnect[0]['team']['ready'])

    def test_concurrent_resume_and_old_receipt(self):
        self.transition('paused', 2)
        self.assertTrue(self.item()['can_resume'])
        def attempt(_):
            try:
                return continuity.resume(*self.resume_args)
            except store.StoreError as exc:
                return exc.code
        with ThreadPoolExecutor(max_workers=4) as pool:
            answers = list(pool.map(attempt, range(4)))
        self.assertEqual(answers.count('conflict'), 3)
        result = next(r for r in answers if isinstance(r, dict))
        self.assertEqual(result['version'], 4)
        snapshot = store.snapshot(self.db)
        self.assertEqual(snapshot['events'][-1]['id'], result['receipt'])
        self.assertEqual(len(snapshot['tasks']), 1)
        self.assertFalse(jobs.snapshot(self.db))
        self.assertFalse(self.item()['can_resume'])
        self.transition('paused', 4)
        self.assertRaises(store.StoreError, continuity.resume, *self.resume_args)

    def test_owner_hold_and_handoff(self):
        self.transition('paused', 2)
        with patch.dict(os.environ, CODEX_THREAD_ID=str(uuid4())):
            self.assertRaises(store.StoreError, continuity.resume, *self.resume_args)
        self.event('control.global', paused=True)
        self.assertRaises(store.StoreError, continuity.resume, *self.resume_args)
        self.event('control.global', paused=False)
        with jobs._transaction(self.db, write=True) as db:
            store.apply_in(db, dict(self.scope, action='event.record', kind='native.frozen',
                                    evidence=dict(owner=self.owner)), relay=True)
        self.assertEqual(self.item()['state'], 'pending')
        self.assertRaises(store.StoreError, continuity.resume, *self.resume_args)
        self.assertEqual(self.item()['version'], 3)

    def test_inflight_worker(self):
        store.apply(self.db, dict(self.scope, action='assignment.create', assignment_id='worker',
                                  title='work', thread_id=str(uuid4()), write_paths=[]))
        self.transition('paused', 2)
        self.assertEqual(self.item()['assignments'], ['worker'])
        self.assertRaises(store.StoreError, continuity.resume, *self.resume_args)

    def test_crash_before_send(self):
        command = self.reserve()
        self.assertEqual(self.item()['jobs'][0]['stage'], 'reserved')
        jobs.recover(self.db)
        self.assertEqual(self.item()['jobs'][0]['stage'], 'unsent')
        self.assertEqual(self.item()['state'], 'resumable')
        self.assertFalse(jobs.reserve(self.db, command, admit=lambda _: self.fail())[1])
        self.assertRaises(store.StoreError, jobs.update, self.db, 'j', status='starting')

    def test_inconsistent_reservation_does_not_unlock_dispatch(self):
        self.reserve()
        jobs.update(self.db, 'j', status='starting', thread_id='host', receipt=('started', {}))
        self.assertRaises(store.StoreError, jobs.mark_sending, self.db, 'j', 'host')
        jobs.recover(self.db)
        self.assertEqual(self.item()['jobs'][0]['status'], 'unknown')
        self.assertEqual(self.item()['state'], 'pending')

    def test_legacy_without_reservation_is_inconclusive(self):
        self.reserve()
        with jobs._transaction(self.db, write=True) as db:
            db.execute('DELETE FROM job_delivery WHERE request_id=?', ('j',))
        jobs.recover(self.db)
        self.assertEqual(self.item()['jobs'][0]['status'], 'unknown')
        self.assertEqual(self.item()['state'], 'pending')

    def test_crash_after_send_claim(self):
        command = self.reserve()
        jobs.update(self.db, 'j', status='starting', thread_id='host')
        jobs.mark_sending(self.db, 'j', 'host')
        self.assertRaises(store.StoreError, jobs.mark_sending, self.db, 'j', 'host')
        jobs.recover(self.db)
        jobs.recover(self.db)
        self.assertEqual(self.item()['state'], 'pending')
        self.assertEqual(self.item()['jobs'][0]['status'], 'unknown')
        self.assertFalse(jobs.reserve(self.db, command, admit=lambda _: self.fail())[1])
        self.assertRaises(store.StoreError, jobs.reserve, self.db, dict(command, request_id='new'),
                          admit=lambda _: self.fail())

    def test_expired_callback_is_not_a_reply(self):
        self.transition('paused', 2)
        ref = self.event('host.prompt', expires='2000-01-01T00:00:00Z', reason='secret command')
        self.assertNotIn('secret command', json.dumps(self.item()))
        self.assertEqual(self.item()['approvals'], [dict(ref=ref, state='expired')])
        self.assertRaises(store.StoreError, continuity.resume, *self.resume_args)
        self.event('host.reply', ref=ref, decision='expired')
        self.assertEqual(self.item()['state'], 'pending')
        self.assertRaises(store.StoreError, continuity.resume, *self.resume_args)

    def test_no_replay_sent_approval(self):
        ref = self.event('host.prompt', expires='bad')
        self.assertEqual(self.item()['approvals'][0]['state'], 'unverified')
        self.event('host.reply', ref=ref, decision='sent_accept')
        self.assertEqual(self.item()['state'], 'pending')
        self.event('host.resolved', ref=ref)
        self.assertEqual(self.item()['approvals'][0]['state'], 'resolved')
        self.transition('paused', 2)
        self.assertRaises(store.StoreError, continuity.resume, *self.resume_args)

    def test_expired_then_resolved_does_not_act_as_approval(self):
        self.reserve()
        jobs.update(self.db, 'j', status='starting', thread_id='host')
        jobs.mark_sending(self.db, 'j', 'host')
        jobs.update(self.db, 'j', status='running', turn_id='turn')
        ref = self.event('host.prompt', agent='j', expires='2000-01-01T00:00:00Z')
        self.event('host.reply', ref=ref, agent='j', decision='expired')
        self.event('host.resolved', ref=ref, agent='j')
        self.assertEqual(self.item()['state'], 'pending')
        jobs.update(self.db, 'j', status='completed', receipt=('finished', dict(outcome='completed')))
        item = self.item()
        self.assertEqual(item['state'], 'resumable')
        self.assertFalse(item['can_resume'])
        self.assertEqual(item['approvals'][0]['state'], 'expired_resolved')

    def test_crash_after_save_intent(self):
        self.event('creation.saving', uid='x')
        self.assertEqual(self.item()['state'], 'pending')
        self.assertIn('禁止重复写入', self.item()['next'])

    def test_completed_turn_needs_receipt_and_task_closure(self):
        self.reserve()
        jobs.update(self.db, 'j', status='starting', thread_id='host')
        jobs.mark_sending(self.db, 'j', 'host')
        jobs.update(self.db, 'j', status='running', turn_id='turn')
        jobs.update(self.db, 'j', status='completed')
        self.assertEqual(self.item()['state'], 'pending')
        jobs.update(self.db, 'j', progress='confirmed', receipt=('finished', dict(outcome='completed')))
        self.assertEqual(self.item()['state'], 'resumable')
        self.assertEqual(self.item()['jobs'][0]['stage'], 'completed')

    def test_mismatched_approval(self):
        ref = self.event('host.prompt', agent='a', expires='2000-01-01T00:00:00Z')
        self.event('host.reply', ref=ref, agent='b', decision='sent_accept')
        self.event('host.resolved', ref=ref, agent='b')
        self.assertEqual(self.item()['state'], 'pending')

    def test_replaced_draft_and_stale_callback(self):
        self.event('creation.start', uid='one')
        self.event('creation.candidate', uid='one')
        self.event('creation.start', uid='two')
        self.event('creation.candidate', uid='one')
        self.assertEqual(self.item()['state'], 'pending')
        self.event('creation.candidate', uid='two')
        self.event('creation.stop', uid='two')
        self.assertEqual(self.item()['state'], 'pending')
        self.event('creation.continued', uid='two')
        self.assertEqual(self.item()['state'], 'pending')
        self.assertIn('1.4', self.item()['next'])

    def test_no_resume_across_project_hold_or_ambiguous_owner(self):
        self.transition('paused', 2)
        command = dict(action='project.transition', project_id='p', source=native_team.SOURCE)
        store.apply(self.db, dict(command, expected_version=1, status='paused'))
        self.assertRaises(store.StoreError, continuity.resume, *self.resume_args)
        store.apply(self.db, dict(command, expected_version=2, status='active'))
        self.event('dialogue.native', owner=self.owner)
        self.assertRaises(store.StoreError, continuity.resume, *self.resume_args)

    def test_cancelled_is_not_pending_or_delivered(self):
        self.transition('cancelled', 2)
        report = continuity.report(self.db)
        self.assertEqual(report['counts'], dict(completed=0, pending=0, resumable=0, cancelled=1))
        self.assertRaises(store.StoreError, continuity.resume, *self.resume_args)

    def test_closed_task(self):
        self.transition('completed', 2)
        self.assertEqual(self.item()['state'], 'completed')
        self.assertRaises(store.StoreError, continuity.resume, *self.resume_args)


if __name__ == '__main__':
    unittest.main()
