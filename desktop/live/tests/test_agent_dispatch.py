"""Exercise native preferences on a disposable ledger. No host or model calls."""
from pathlib import Path
import sys
from threading import RLock
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify_native_team
import agent_models
import checkpoint
import dialogue
import dispatch_queue
import local_folder
import local_service
import maintenance
import native_usage
import observer
import project_trash
import store


class Dispatch(unittest.TestCase):
    def setUp(self):
        self.t = t = verify_native_team.Team('test_retry')
        self.addCleanup(t.doCleanups)
        t.setUp()
        result = t.create('development')
        self.pid, t.tid = result['project'], result['task']
        self.initial = result['dispatch']
        self.created = store.snapshot(t.db)['projects'][0]['created_at']
        self.cap = dict(models={'a':['low'], 'b':['high']}, parent='a', allow_model=True, allow_effort=True)

    def view(self):
        return observer.read(self.t.db, self.pid)['dispatch']

    def save(self, value, scope='project', revision=None):
        return agent_models.update(self.t.db, dict(project_id=self.pid, created_at=self.created,
            scope=scope, revision=revision or self.view()['revision'], dispatch=value))

    def plan(self, aid, cap=None, **kw):
        return self.t.emit('agent.plan', assignment_id=aid, capabilities=cap or self.cap, **kw)['dispatch']

    def start(self, aid, thread='/root/test', **kw):
        result = self.t.emit('agent.start', assignment_id=aid, thread_id=thread, title=aid, role='test', **kw)
        return dict(assignment_id=aid, thread_id=thread, expected_version=result['version'])

    def test_finish_with_decision(self):
        first = self.t.start('work', '/root/work')
        done = dict(status='accepted', basis='v1', report='ok', evidence='checked')
        plan = dict(action='agent.plan', assignment_id='check', capabilities=self.cap)
        close = dict(action='task.transition', status='completed', expected_version=2, evidence='ok', basis='v1')
        def finish(part, then, status='accepted'):
            return dialogue.record_native(str(self.t.project), self.t.tid,
                dict(done, **part, action='agent.finish', then=then, status=status), brief=True)
        before = store.snapshot(self.t.db)
        for bad in (None, {}, close, dict(plan, then=close), dict(plan, assignment_id=first['assignment_id'])):
            self.assertRaises(store.StoreError, finish, first, bad)
        self.assertRaises(store.StoreError, finish, first, plan, 'rejected')
        self.assertEqual(store.snapshot(self.t.db), before)
        result = finish(first, plan)
        self.assertTrue(result['dispatch']['ready'])
        self.assertEqual(result['team']['awaiting'], ['check'])
        self.assertRaises(store.StoreError, finish, first, plan)
        check = self.start('check', fork_turns='none')
        for bad in (dict(close, basis='other'), dict(close, expected_version=1), dict(close, status='paused')):
            self.assertRaises(store.StoreError, finish, check, bad)
        final = finish(check, close)
        self.assertEqual((final['completed'], final['task_version'], final['status']), (3, 3, 'accepted'))
        self.assertEqual(store.snapshot(self.t.db)['tasks'][0]['status'], 'completed')

    def test_default_project_global_revisions(self):
        self.assertEqual(self.initial, self.view())
        first = dict(model='b', reasoning_effort='inherit')
        second = dict(model='auto', reasoning_effort='low')
        self.save(first, 'global')
        self.assertRaises(store.StoreError, self.save, second, revision=self.initial['revision'])
        self.save(second)
        other = self.t.project/'other'
        other.mkdir()
        self.assertEqual(dialogue.connection(str(other))['dispatch']['preference'], first)
        self.assertEqual(dialogue.connection(str(self.t.project))['dispatch']['preference'], second)
        pid = local_folder.register(self.t.db, dict(action='add', name='', root=str(other),
            initial=dict(dispatch=None, repair=None)))['project']
        self.assertEqual(observer.read(self.t.db, pid)['dispatch']['preference'], first)
        self.assertEqual(self.save(None)['preference'], first)
        self.assertEqual(self.save(first, 'global'), self.view())
        self.assertRaises(store.StoreError, self.save, None, 'global')
        self.assertRaises(store.StoreError, self.save, dict(first, reasoning_effort=False))

    def test_condition_matches_replay_and_is_not_implicit(self):
        request = dict(action='task.create', goal='offline')
        rid = str(uuid4())
        create = lambda data: dialogue.record_native(str(self.t.project), None, data, request_id=rid)
        for value in (None, '', 'x'*101, 'a\nb', ' 带前置空格'):
            self.assertRaises(store.StoreError, create, dict(request, condition=value))
        tagged = dict(request, condition='v1')
        first = create(tagged)
        self.assertEqual(create(tagged)['task'], first['task'])
        self.assertRaises(store.StoreError, create, request)
        self.assertRaises(store.StoreError, create, dict(request, condition='v2'))
        events = [e['evidence'] for e in store.snapshot(self.t.db)['events'] if e['kind']=='dialogue.native']
        self.assertNotIn('condition', events[0])
        self.assertEqual(events[1]['condition'], 'v1')

    def test_strict_request_not_a_host_receipt(self):
        self.save(dict(model='b', reasoning_effort='auto'))
        self.assertRaises(store.StoreError, self.start, 'direct')
        plan = self.plan('p', choice=dict(model='a', reasoning_effort='high'))
        self.assertEqual(plan['spawn'], dict(model='b', reasoning_effort='high', fork_turns='none'))
        self.assertEqual(self.view()['catalog']['models'], self.cap['models'])
        self.assertRaises(store.StoreError, self.plan, 'p')
        self.assertRaises(store.StoreError, self.start, 'p', fork_turns='none')
        self.assertRaises(store.StoreError, self.start, 'p', model='a', reasoning='high', fork_turns='none')
        self.assertFalse(store.snapshot(self.t.db)['tasks'][0]['assignments'])
        self.start('p', model='b', reasoning='high', fork_turns='none')
        data = store.snapshot(self.t.db)
        self.assertEqual(data['tasks'][0]['assignments'][0]['model'], 'b')
        self.assertEqual(next(e['evidence']['dispatch'] for e in data['events']
                              if e['kind']=='assignment.create'), plan)
        self.assertRaises(store.StoreError, self.t.emit, 'agent.failed', assignment_id='p', reason='refused')

    def test_unsupported_block_and_user_override(self):
        self.save(dict(model='b', reasoning_effort='high'))
        for aid, cap in [('effort',dict(self.cap, allow_effort=False)), ('model',dict(self.cap, allow_model=False)),
                         ('unknown',dict(self.cap, models={})), ('bad',dict(self.cap, models={'b':['low']}))]:
            blocked = self.plan(aid, cap)
            self.assertFalse(blocked['ready'] or blocked['spawn'])
            self.assertTrue(blocked['reason'])
            self.assertRaises(store.StoreError, self.start, aid)
        self.assertFalse(self.plan('all', fork_turns='all')['ready'])
        override = dict(model='a', reasoning_effort='low')
        self.assertEqual(self.plan('user', override=override)['spawn'], dict(override, fork_turns='none'))
        self.assertFalse(self.t.emit('agent.failed', assignment_id='user', reason='refused')['dispatch']['ready'])
        self.assertRaises(store.StoreError, self.start, 'user', model='a', reasoning='low', fork_turns='none')
        self.save(dict(model='inherit', reasoning_effort='inherit'))
        self.assertEqual(self.plan('inherit', choice=override, fork_turns='all')['spawn'], dict(fork_turns='all'))
        self.assertEqual(self.plan('one', override=dict(reasoning_effort='low'))['spawn'],
                         dict(fork_turns='none', reasoning_effort='low'))
        self.assertFalse(self.plan('no-parent',dict(self.cap, parent=None),override=dict(reasoning_effort='low'))['ready'])
        events = store.snapshot(self.t.db)['events']
        self.assertLess(sum(e['kind']==agent_models.CATALOG for e in events), sum(e['kind']=='dialogue.dispatch' for e in events))

    def test_reuse_requires_matching_evidence_and_thread(self):
        first = self.start('original')
        self.assertRaises(store.StoreError, self.plan, 'active', reuse='original')
        self.t.finish(first)
        self.save(dict(model='b', reasoning_effort='high'))
        self.assertFalse(self.plan('unknown', reuse='original')['ready'])
        record = dict(turns=[dict(assignment='original')], route=dict(model='b', effort='high'))
        store.apply(self.t.db, dict(action='event.record', project_id=self.pid, task_id=self.t.tid,
            kind=native_usage.KIND, source=native_usage.SOURCE, evidence=dict(records=[record])))
        plan = self.plan('next', reuse='original')
        self.assertTrue(plan['ready'])
        self.assertEqual(plan['thread'], first['thread_id'])
        self.assertEqual(plan['spawn'], {})
        self.assertRaises(store.StoreError, self.plan, 'pending', reuse='original')
        self.assertRaises(store.StoreError, self.start, 'next', '/root/other', fork_turns='reuse')
        self.t.finish(self.start('next', fork_turns='reuse'))
        self.assertRaises(store.StoreError, self.plan, 'stale', reuse='original')

    def test_budget_and_invalid_inputs(self):
        self.assertFalse(self.plan('short', remaining=2, reserve=2)['ready'])
        self.assertTrue(self.plan('ok', remaining=3, reserve=2)['ready'])
        before = store.snapshot(self.t.db)
        for fields in (dict(remaining=1), dict(reserve=0, remaining=True), dict(reserve=-1, remaining=1),
                       dict(fork_turns='reuse'), dict(choice=dict(model='invalid id')), dict(cap={'test':'x'})):
            self.assertRaises(store.StoreError, self.plan, 'invalid', **fields)
        with patch.dict('os.environ', CODEX_THREAD_ID=str(uuid4())):
            self.assertRaises(store.StoreError, self.plan, 'wrong-owner')
        self.assertEqual(store.snapshot(self.t.db), before)
        self.t.emit('task.transition', status='paused', expected_version=2, evidence='paused')
        self.assertRaises(store.StoreError, self.plan, 'paused')

    def test_unconfirmed_launch_blocks_closure(self):
        self.t.tid = self.t.create('simple')['task']
        self.assertFalse(self.plan('blocked', remaining=0, reserve=0)['ready'])
        self.assertTrue(self.plan('pending')['ready'])
        self.assertRaises(store.StoreError, self.t.close)
        team = dialogue.connection(str(self.t.project))['tasks'][0]['team']
        self.assertEqual(team['awaiting'], ['pending'])
        self.t.emit('agent.failed', assignment_id='pending', reason='refused')
        self.assertEqual(self.t.close()['status'], 'completed')

    @staticmethod
    def console(t):
        return SimpleNamespace(db=t.db, gate=RLock(), callbacks={}, metering=False,
                                 access={}, creating=set(), project_tickets={})

    def check_guards(self, t, pid, busy):
        server = self.console(t)
        preview = dict(action='preview', operation='trash', project_id=pid, version=1)
        life = local_service.Lifecycle()
        self.assertTrue(life.begin())
        for fn, args in ((maintenance._idle, (t.db,)), (life.stop, (server,)),
                         (project_trash.command, (server, preview))):
            if busy:
                self.assertRaises(store.StoreError, fn, *args)
            else:
                fn(*args)
        self.assertEqual(life.stopping, not busy)
        snapshot = dict(store.snapshot(t.db), flows=[], resources=[])
        self.assertEqual(checkpoint.global_readiness(snapshot, [])['state'], 'writes' if busy else 'idle')

    def test_guard_is_scoped_and_follows_registration(self):
        t = self.t
        self.assertFalse(self.plan('blocked', remaining=0, reserve=0)['ready'])
        self.check_guards(t, self.pid, False)
        first = t.tid
        self.plan('same')
        t.tid = t.create('development')['task']
        self.plan('same')
        t.emit('agent.failed', assignment_id='same', reason='refused')
        self.check_guards(t, self.pid, True)
        t.tid = first
        part = self.start('same', fork_turns='none')
        self.check_guards(t, self.pid, True)
        t.finish(part)
        self.check_guards(t, self.pid, False)

    def test_trash_rechecks_pending_call_on_confirm(self):
        t = self.t
        server = self.console(t)
        cmd = dict(action='preview', operation='trash', project_id=self.pid, version=1)
        ticket = project_trash.command(server, cmd)['ticket']
        self.plan('pending')
        with self.assertRaisesRegex(store.StoreError, '分工'):
            project_trash.command(server, dict(cmd, action='confirm', ticket=ticket, typed=''))
        other = t.project / 'other'
        other.mkdir()
        pid = local_folder.register(t.db, dict(action='add', name='', root=str(other)))['project']
        self.assertEqual(project_trash.command(server, dict(cmd, project_id=pid))['project_id'], pid)

    def test_upgrade_checks_pending_file_receipts_per_project(self):
        t = self.t
        def event(kind, pid):
            return dict(kind='creation.' + kind, project_id=pid, source='fixture', evidence=dict(uid='same'))
        events = [event('start', 'one'), event('saved', 'two')]
        with dispatch_queue.jobs._transaction(t.db) as db, patch.object(store, 'read_events', return_value=events):
            self.assertFalse(dispatch_queue.busy(db))
            self.assertTrue(dispatch_queue.busy(db, switching=True))
            events.append(event('stop', 'one'))
            self.assertFalse(dispatch_queue.busy(db, switching=True))
            events.append(event('continued', 'one'))
            self.assertTrue(dispatch_queue.busy(db, switching=True))

    def test_cancel_requires_dispatch_result(self):
        cancel = dict(status='cancelled', expected_version=2, evidence='stop')
        for started in (True, False):
            with self.subTest(started=started):
                t = self.t
                if not started:
                    t.tid = t.create('development')['task']
                self.assertTrue(self.plan('pending')['ready'])
                before = store.snapshot(t.db)
                with self.assertRaisesRegex(store.StoreError, '派发'):
                    t.emit('task.transition', **cancel)
                self.assertEqual(store.snapshot(t.db), before)
                if started:
                    part = self.start('pending', fork_turns='none')
                    self.assertRaises(store.StoreError, t.emit, 'task.transition', **cancel)
                    t.finish(part)
                else:
                    t.emit('agent.failed', assignment_id='pending', reason='not sent')
                t.emit('task.transition', **cancel)
                self.check_guards(t, self.pid, False)

    def test_pending_dispatch_blocks_handoff(self):
        import verify_native_relay
        transfer = verify_native_relay.Transfer('test_safe_points')
        self.addCleanup(transfer.doCleanups)
        transfer.setUp()
        transfer.mode()
        transfer.t.emit('agent.plan', assignment_id='worker', capabilities=self.cap)
        self.assertEqual(transfer.check()['reason'], 'inflight')
        transfer.t.emit('agent.failed', assignment_id='worker', reason='not sent')
        self.check_guards(transfer.t, transfer.pid, False)
        ticket = transfer.issue()
        self.check_guards(transfer.t, transfer.pid, True)
        transfer.bind(ticket)
        transfer.resume()
        self.check_guards(transfer.t, transfer.pid, False)


if __name__ == '__main__':
    unittest.main()
