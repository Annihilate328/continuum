"""Offline App Server events. No Codex process, profile or real task database."""
from contextlib import closing
from datetime import datetime, timezone
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

from verify_live import LIVE as LIVE
import agent_models
import dialogue
import native_team
from native_relay import handoff
from server_relay import Controller, NativeTransfer, app_server
import store


def uid():
    return str(uuid4())


class Host(app_server.Client):
    def __init__(self, root, project, sid=None):
        super().__init__(SimpleNamespace(poll=lambda: None), root)
        self.sid, self.project_id, self.turn = sid or uid(), project, uid()
        self.info = dict(id=self.sid, sessionId=self.sid, projectId=project, cwd=str(root), turns=[],
                         ephemeral=False, modelProvider='test', status=dict(type='active'))
        self.calls = []
        self.turns[self.sid] = dict(meter=app_server.usage.TurnMeter(self.sid, fresh=True), watch_hook=True)
        self.event('turn/started', dict(threadId=self.sid, turn=dict(id=self.turn, startedAt=int(time.time()))))

    def rpc(self, method, **params):
        self.calls.append(method)
        if method == 'project/read' and params == dict(projectId=self.project_id):
            return dict(project=dict(id=self.project_id, roots=[dict(path=str(self.root))]))
        if method == 'thread/read' and params == dict(threadId=self.sid, includeTurns=False):
            return dict(thread=self.info)
        raise AssertionError(method)

    def controller(self):
        return Controller(self, self.sid, self.project_id)

    def push(self, used):
        total = dict.fromkeys(app_server.usage.TOKENS, 0)
        total.update(inputTokens=used, totalTokens=used)
        self.event('thread/tokenUsage/updated', dict(threadId=self.sid, turnId=self.turn,
                   tokenUsage=dict(last=total, total=total, modelContextWindow=1000)))

    def hook(self, *, used=800, turn=None, observed=None):
        data = dict(action='handoff', used=used, window=1000,
                    observed_at=observed or datetime.now(timezone.utc).isoformat())
        code = handoff.record_hook(self.root, self.sid, 80, data, audit=True, turn=turn or self.turn)
        run = dict(eventName='postToolUse', status='completed', source='project', handlerType='command',
                   executionMode='sync', sourcePath=str(self.root / '.codex/hooks.json'),
                   entries=[dict(kind='context', text='--from-hook ' + code)])
        self.event('hook/completed', dict(threadId=self.sid, turnId=self.turn, run=run))


class ServerRelay(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.root, self.db = base / 'project', base / 'control.db'
        self.root.mkdir()
        self.enterContext(patch.object(dialogue, 'DB', self.db))
        self.enterContext(patch.object(dialogue.ws, 'directory', lambda path, **kw: path))
        self.env = os.environ.get('CODEX_THREAD_ID')
        self.project, self.rid = uid(), uid()
        self.host = Host(self.root, self.project)
        self.owner = self.host.controller()
        self.create = dict(action='task.create', goal=uid(), profile='simple', reason='校验本地单项计算')
        self.row = self.owner.record(None, self.create, request_id=self.rid)
        self.tid, self.pid = self.row['task'], self.row['project']
        self.preference('auto')
        self.record = 'pending.txt'
        (self.root / self.record).write_text(self.rid)
        self.sha = handoff.fingerprint(self.root, self.record)[1]
        self.close = dict(action='task.transition', status='completed', expected_version=2, evidence=uid())

    def tearDown(self):
        self.assertIsNone(native_team._server.get())
        self.assertEqual(os.environ.get('CODEX_THREAD_ID'), self.env)

    def preference(self, mode):
        data = store.snapshot(self.db)
        current = agent_models.selection(data['events'], self.pid, agent_models.CONTEXT)
        agent_models.update(self.db, dict(project_id=self.pid, revision=current['revision'],
                            created_at=data['projects'][0]['created_at'], context=dict(mode=mode, at=80, warn=75)))

    def arm(self, **kw):
        return NativeTransfer(self.owner, self.tid, self.record, self.sha, self.rid, **kw)

    def issue(self):
        transfer = self.arm()
        before = self.host.calls[:]
        self.host.push(800)
        self.host.hook()
        self.assertEqual(self.host.calls, before)
        self.assertNotIn('request', transfer.grant)
        self.assertEqual(transfer.grant['task'], self.tid)
        return transfer.grant['ticket']

    def test_handoff_and_delivery(self):
        ticket = self.issue()
        self.assertRaises(ValueError, self.owner.record, self.tid, self.close)
        target = Host(self.root, self.project).controller()
        handoff.update(self.root, self.host.sid, ticket, 'bind', target.sid)
        self.assertRaises(ValueError, target.resume, self.tid, ticket)
        handoff.update(self.root, target.sid, ticket, 'accept')
        self.assertRaises(ValueError, target.record, self.tid, self.close)
        self.assertRaises(ValueError, Host(self.root, uid(), target.sid).controller().resume, self.tid, ticket)
        taken = target.resume(self.tid, ticket)
        self.assertFalse(taken['reused'])
        self.assertEqual(taken['remaining'], 0)
        self.assertEqual(taken['goal'], self.create['goal'])
        self.assertTrue(target.resume(self.tid, ticket)['reused'])
        self.assertRaises(ValueError, self.owner.record, self.tid, self.close)
        self.assertRaises(ValueError, self.owner.record, None, self.create, request_id=self.rid)
        self.assertRaises(ValueError, Host(self.root, uid(), target.sid).controller().record, self.tid, self.close)
        self.assertEqual(target.record(None, self.create, request_id=self.rid)['task'], self.tid)
        self.assertEqual(target.record(self.tid, self.close)['status'], 'completed')
        self.assertRaises(ValueError, target.record, self.tid, self.close)
        result = store.snapshot(self.db)
        self.assertEqual(len(result['tasks']), 1)
        frozen, accepted = [e['evidence'] for e in result['events'] if e['kind'].startswith('native.')]
        self.assertEqual(frozen['owner'], self.host.sid)
        self.assertEqual(accepted['owner'], target.sid)
        self.assertEqual(accepted['server_project'], self.project)
        self.assertNotIn('desktop', accepted)
        self.assertEqual(handoff.pending(self.root)['action'], 'clear')

    def test_channel_isolation(self):
        with closing(store._connect(self.db, readonly=True)) as db:
            self.assertRaises(ValueError, dialogue.native_record, db, self.pid, self.tid, self.host.sid)
        self.assertRaises(ValueError, store.apply, self.db, dict(self.close, project_id=self.pid,
                          task_id=self.tid, source=native_team.SOURCE))
        self.assertRaises(ValueError, Host(self.root, uid(), self.host.sid).controller().record,
                          self.tid, self.close)

    def test_turn_and_host_scope(self):
        for key, value in [('sessionId',uid()), ('projectId',uid()), ('parentThreadId',uid()),
                           ('status',dict(type='idle')), ('status',dict(type='active', activeFlags=['waitingOnApproval']))]:
            with self.subTest(key=key), patch.dict(self.host.info, {key:value}):
                self.assertRaises(ValueError, self.host.controller)
        with patch.object(self.host, 'approvals', 1):
            self.assertRaises(ValueError, self.owner.record, self.tid, self.close)
        self.host.turns[self.host.sid]['end'] = dict(status='completed')
        self.assertRaises(ValueError, self.owner.record, self.tid, self.close)

    def test_stale_signal(self):
        self.arm()
        self.host.push(800)
        self.assertRaises(ValueError, self.host.hook, observed=datetime.fromtimestamp(time.time()-5,timezone.utc).isoformat())

    def test_unverified_signal(self):
        self.arm()
        self.assertRaises(ValueError, self.host.hook)
        self.assertEqual(handoff.pending(self.root)['action'], 'clear')

    def test_changed_push(self):
        self.arm()
        self.host.push(810)
        self.assertRaises(ValueError, self.host.hook)

    def test_wrong_turn(self):
        self.arm()
        self.host.push(800)
        self.assertRaises(ValueError, self.host.hook, turn=uid())

    def test_changed_version(self):
        self.arm(expected_version=1)
        self.host.push(800)
        self.assertRaises(ValueError, self.host.hook)
        self.assertEqual(handoff.pending(self.root)['action'], 'clear')

    def test_no_implicit_confirmation(self):
        self.preference('ask')
        self.arm()
        self.host.push(800)
        self.assertRaises(ValueError, self.host.hook)
        self.assertEqual(handoff.pending(self.root)['action'], 'clear')


if __name__ == '__main__':
    unittest.main()
