"""Offline file collaboration. The ledger and checkpoints are real, the host is absent."""
from copy import copy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from verify_creation import LIVE
import agent_models
import creation
import dialogue
import dialogue_relay as relay
import store


def uid():
    return str(uuid4())


class Stage(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(TemporaryDirectory())).resolve()
        root = base / 'project'
        root.mkdir()
        self.db = base / 'control.db'
        self.progress = base / 'work' / 'handoff'
        self.enterContext(patch.object(dialogue, 'DB', self.db))
        self.enterContext(patch.object(relay.ws, 'base', return_value=self.progress.parent))
        self.enterContext(patch.object(relay.ws, 'directory', self.directory))
        self.enterContext(patch.object(relay.bridge, 'Channel', side_effect=AssertionError('no host')))
        self.enterContext(patch.object(relay.chat_host, 'notify'))
        self.turn = uid()
        self.current = self.enterContext(patch.object(relay, 'current_turn', return_value=self.turn))
        self.reading = dict(action='handoff', used=82, window=100, percent=82, threshold=80,
                            observed_at=datetime.now(timezone.utc).isoformat())
        self.check = self.enterContext(patch.object(relay.handoff, 'check', return_value=self.reading))
        self.real_receive = relay.receive
        self.receive = self.enterContext(patch.object(relay, 'receive', return_value=dict(successor=uid())))
        self.s = s = object.__new__(dialogue.Session)
        s.pid, s.task, s.owner, s.turn = uid(), uid(), uid(), None
        s.host, s.models, s.root, s.goal = {}, dict(plan='plan'), root, 'prepare a report'
        s.frozen, s.fix, s.save, s.limit, s.run_tests = False, True, True, 4, False
        s.group = dict(uid=uuid4().hex[:20], owner=s.owner, project_id=s.pid, task_id=s.task, brief={})
        s.server = SimpleNamespace(db=self.db, creating={s.group['uid']})
        s.call = Mock(return_value={})
        s.inspect = Mock(return_value=dict(verified=True))
        self.steps = dict(start=s.group, candidate=dict(digest=uid()))
        s._state = lambda db: (self.steps, 3, [])
        self.scope = dict(project_id=s.pid, source=creation.DIALOGUE)
        store.apply(self.db, dict(self.scope, action='project.create', name='isolated', root=str(root)))
        self.scope['task_id'] = s.task
        store.apply(self.db, dict(self.scope, action='task.create', title='files', evidence=s.goal))
        store.apply(self.db, dict(self.scope, action='task.transition', status='running', expected_version=1))

    @staticmethod
    def directory(path, *, create=False):
        if create:
            path.mkdir(parents=True, exist_ok=True)
        return path

    def pref(self, mode='auto'):
        data = store.snapshot(self.db)
        p = agent_models.selection(data['events'], self.s.pid, agent_models.CONTEXT)
        agent_models.update(self.db, dict(project_id=self.s.pid, revision=p['revision'],
            created_at=data['projects'][0]['created_at'], context=dict(mode=mode, warn=75, at=80)))

    def events(self, name):
        return [e['evidence'] for e in store.snapshot(self.db)['events'] if e['kind']=='dialogue.'+name]

    def watch(self):
        self.pref()
        return relay.policy(self.s, once=0)

    def test_modes_and_duplicate(self):
        self.assertIsNone(relay.policy(self.s, once=0))
        for mode, expected in [('auto','permission'), ('notice','notice'), ('ask','confirm')]:
            self.pref(mode)
            self.assertIsNone(relay.policy(self.s))
            for i in range(2):
                self.s.call.return_value = {}
                watch = relay.policy(self.s, observe=True) if mode=='auto' else relay.policy(self.s, once=0)
                _, value = watch.invoke(self.s, 'test_files', {})
                self.assertEqual('context_note' in value, i == 0)
            self.assertEqual(self.events('context')[-1]['reason'], expected)
        self.assertEqual(len(self.events('context')), 3)
        self.assertFalse(self.progress.exists())
        self.receive.assert_not_called()

    def test_revoke(self):
        watch = self.watch()
        self.pref('off')
        watch.invoke(self.s, 'test_files', {})
        self.check.assert_not_called()
        self.assertFalse(self.events('frozen'))

    def test_pause(self):
        watch = self.watch()
        store.apply(self.db, dict(self.scope, action='event.record', task_id=None,
                                  kind='control.global', evidence=dict(paused=True)))
        watch.invoke(self.s, 'test_files', {})
        self.check.assert_not_called()
        self.receive.assert_not_called()

    def test_recheck(self):
        earlier = (datetime.now(timezone.utc)-timedelta(seconds=10)).isoformat()
        for latest in [dict(self.reading, window=101), dict(self.reading, since_compaction=earlier),
                       dict(self.reading, observed_at=earlier), dict(action='unavailable', detail='reading'),
                       dict(self.reading, action='monitor', used=79, percent=79), ValueError()]:
            self.check.side_effect = [self.reading, latest]
            self.watch().invoke(self.s, 'test_files', {})
            self.assertFalse(self.s.frozen)
            self.assertFalse(self.progress.exists())
        self.check.side_effect = None
        self.current.side_effect = [self.turn, uid()]
        self.watch().invoke(self.s, 'test_files', {})
        self.receive.assert_not_called()
        self.assertFalse(self.events('frozen'))

    def test_unresolved(self):
        store.apply(self.db, dict(self.scope, action='event.record', kind='approval.open',
                                  evidence=dict(agent='review', reason='pending')))
        self.watch().invoke(self.s, 'test_files', {})
        self.assertFalse(self.events('frozen'))
        self.receive.assert_not_called()

    def test_missing_evidence(self):
        watch = self.watch()
        for bad in [dict(action='handoff'), dict(self.reading, threshold=79),
                    dict(self.reading, used=79), dict(self.reading, window=0), TimeoutError()]:
            self.check.side_effect = [bad]
            watch.invoke(self.s, 'test_files', {})
            self.assertEqual(self.events('context')[-1]['reason'], 'unavailable')
        self.assertFalse(self.progress.exists())
        self.receive.assert_not_called()

    def test_host_binding(self):
        self.s.host, self.s.turn = dict(model='plan'), self.turn
        watch = self.watch()
        self.s.group['deadline'] = 1
        watch.invoke(self.s, 'test_files', {})
        self.check.assert_called_once_with(self.s.owner, 80, audit=True, turn=self.turn)
        self.s.owner = uid()
        self.assertRaises(store.StoreError, watch.invoke, self.s, 'test_files', {})
        self.current.assert_not_called()
        self.receive.assert_not_called()

    def test_deliverable_or_exhausted(self):
        watch = self.watch()
        self.steps['review'] = dict(verdict='pass')
        watch.invoke(self.s, 'revise_files', dict(focus='change'))
        del self.steps['review']
        self.s._state = lambda db: (self.steps, 0, [])
        watch.invoke(self.s, 'review_files', {})
        self.assertFalse(self.progress.exists())
        self.receive.assert_not_called()

    def test_inflight_revocation(self):
        watch = self.watch()
        def revoke(*args, **kw):
            self.pref('off')
            return self.reading
        self.check.side_effect = revoke
        watch.invoke(self.s, 'test_files', {})
        self.assertEqual(self.check.call_count, 1)
        self.assertFalse(self.events('context'))
        self.receive.assert_not_called()

    def test_crash_between_commits(self):
        original = relay.handoff.reserve
        def crash(*args, **kw):
            freeze = kw['freeze']
            def abort(grant):
                freeze(grant)
                raise OSError('simulate loss before ticket commit')
            return original(*args, **dict(kw, freeze=abort))
        watch = self.watch()
        with patch.object(relay.handoff, 'reserve', crash):
            self.assertRaises(OSError, watch.invoke, self.s, 'test_files', {})
        self.assertTrue(self.s.frozen)
        self.assertFalse(self.s.server.creating)
        self.assertEqual(len(self.events('frozen')), 1)
        self.assertRaises(store.StoreError, creation.check_control, self.s.server,
                          store.snapshot(self.db), self.s.group)
        self.assertRaises(relay.bridge.Blocked, watch.invoke, self.s, 'test_files', {})
        self.receive.assert_not_called()

    def recipient(self):
        self.pref('ask')
        relay.policy(self.s, once=0, confirmed=True).invoke(self.s, 'review_files', {})
        source, root, grant, record, args = self.receive.call_args.args
        self.assertTrue(source.frozen)
        self.assertEqual(record['remaining'], 3)
        relay.handoff.verify_pending(root, source.owner, grant)
        target = copy(source)
        target.server = copy(source.server)
        target.server.creating = {record['uid']}
        target.owner, target.turn = uid(), uid()
        relay.handoff.update(root, source.owner, grant['ticket'], 'bind', target.owner)
        return relay.Receiver(root, grant, record, args), target

    def test_accepted(self):
        receiver, target = self.recipient()
        _, result = receiver.invoke(target, 'inspect_files', {})
        self.assertEqual(result['pending'], dict(tool='review_files', arguments={}))
        self.assertEqual(result['goal'], self.s.goal)
        self.assertEqual(receiver.invoke(target, 'inspect_files', {})[1], result)
        self.assertEqual(len(self.events('accepted')), 1)
        creation.check_control(target.server, store.snapshot(self.db), target.group)
        self.assertRaises(store.StoreError, creation.check_control, self.s.server,
                          store.snapshot(self.db), self.s.group)

    def test_lost_receipt(self):
        receiver, target = self.recipient()
        receipt = relay.handoff.update(receiver.root, target.owner, receiver.grant['ticket'], 'accept')
        self.assertEqual(receipt['action'], 'accepted')
        receiver.invoke(target, 'inspect_files', {})
        self.assertEqual(receiver.receipt, receipt)
        self.assertEqual(len(self.events('accepted')), 1)
        self.assertTrue(self.s.frozen)
        self.assertFalse(target.frozen)

    def test_revoked_in_transit(self):
        receiver, target = self.recipient()
        self.pref('off')
        self.assertRaises(store.StoreError, receiver.invoke, target, 'inspect_files', {})
        self.assertFalse(self.events('accepted'))
        self.assertIsNone(receiver.receipt)
        self.assertTrue(target.frozen and self.s.frozen)

    def test_changed_candidate(self):
        receiver, target = self.recipient()
        self.steps['candidate']['digest'] = uid()
        self.assertRaises(store.StoreError, receiver.invoke, target, 'inspect_files', {})
        self.assertFalse(self.events('accepted'))
        self.assertIsNone(receiver.receipt)
        self.assertTrue(target.frozen and self.s.frozen)
        self.assertRaises(store.StoreError, creation.check_control, target.server,
                          store.snapshot(self.db), target.group)

    def test_offline_delivery(self):
        self.offline_delivery(False)

    def test_interrupted_delivery(self):
        self.offline_delivery(True)

    def offline_delivery(self, interrupt):
        # Exercise the ordinary receiver path with no host connection, job or output files.
        self.s.server.creation_exe = None
        self.s.stop = Mock()
        owner, turn = uid(), uid()
        info = dict(thread=dict(id=owner, cwd=str(self.s.root), modelProvider='openai',
                                status=dict(type='idle'), turns=[]), cwd=str(self.s.root),
                    sandbox=dict(type='readOnly'), approvalPolicy='on-request', approvalsReviewer='user',
                    model='plan', reasoningEffort='high')
        def drive(client, target, payload, *, relay):
            self.assertEqual(target.owner, owner)
            target.turn = turn
            self.assertTrue(target.frozen)
            relay.invoke(target, 'inspect_files', {})
            self.assertFalse(target.frozen)
            if interrupt:
                raise dialogue.bridge.Blocked('duplicate call')
            return 'done', dict(receipt=7)
        self.receive.side_effect = self.real_receive
        with patch.object(relay.bridge, 'Channel'), patch.object(relay.bridge, 'initialize'), \
                patch.object(relay.bridge, 'prepare', return_value=info) as prepare, \
                patch.object(relay.chat_host, 'drive', drive), \
                patch.object(relay.chat_host, 'readback', return_value=dict(receipt=7)):
            if interrupt:
                self.assertRaises(relay.bridge.Blocked, self.watch().invoke, self.s, 'review_files', {})
                self.s.stop.assert_called_once()
                self.assertTrue(self.s.frozen)
                self.assertFalse(self.events('transferred'))
                return
            _, result = self.watch().invoke(self.s, 'review_files', {})
        self.assertEqual(prepare.call_count, 1)
        self.assertEqual(result['successor'], owner)
        self.assertEqual(self.events('transferred')[0]['target_turn'], turn)
        self.assertEqual(len(self.events('accepted')), 1)
        self.s.call.assert_not_called()


if __name__ == '__main__':
    unittest.main()
