"""Synthetic legacy receipts only. No real host, deployment, or file collaboration."""
from contextlib import redirect_stderr
from io import BytesIO, StringIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

from verify_creation import files, store
import bridge
import creation
import creation_contract as contract
import development
import dialogue
import dispatch_queue
import jobs
import orchestrator
import portable


class HostChannel(unittest.TestCase):
    def test_no_implicit_host_approval(self):
        import queue
        channel = object.__new__(bridge.Channel)
        channel.inbox = queue.Queue()
        for method in ('item/commandExecution/requestApproval', 'item/tool/call'):
            channel.inbox.put(dict(method=method, id=1))
            with self.assertRaises(bridge.HostRequest):
                channel.next(0)
        self.assertFalse(hasattr(channel, 'answer'))


class Legacy(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.root = base / 'project'
        self.root.mkdir()
        self.db = base / 'control.db'
        self.owner = str(uuid4())
        self.enterContext(patch.dict('os.environ', CODEX_THREAD_ID=self.owner))
        self.enterContext(patch.object(dialogue, 'DB', self.db))
        self.enterContext(patch.object(dialogue.ws, 'directory', return_value=base))
        self.enterContext(patch.object(bridge, 'Channel', side_effect=AssertionError('no host')))
        self.scope = dict(project_id='p', source=creation.DIALOGUE)
        store.apply(self.db, dict(self.scope, action='project.create', name='isolated', root=str(self.root)))
        self.scope['task_id'] = 't'
        store.apply(self.db, dict(self.scope, action='task.create', title='legacy', evidence='hidden goal'))
        store.apply(self.db, dict(self.scope, action='task.transition', status='running', expected_version=1))
        self.uid = uuid4().hex[:20]
        self.brief = dict(uid=self.uid, names=['report.md'], summary='hidden brief')
        self.group = dict(self.scope, uid=self.uid, owner=self.owner, mode='current', brief=self.brief,
                          root=str(self.root), identity=files.directory(str(self.root))[1], version=2,
                          contract=contract.CURRENT, goal_sha256=dialogue.ws.digest(b'hidden goal'),
                          models=contract.DEFAULTS)

    def event(self, name, **body):
        return store.apply(self.db, dict(self.scope, action='event.record', kind=name,
                           evidence=dict(body,uid=self.uid)))['event']['id']

    def cli(self, flag, data=None):
        with patch.object(sys, 'argv', ['dialogue.py','--project',str(self.root),'--task','t',flag]), \
             patch.object(sys, 'stdin', SimpleNamespace(buffer=BytesIO(json.dumps(data).encode()))):
            return dialogue.main()

    def test_retired_paths(self):
        before = self.db.read_bytes()
        self.assertFalse({'chat_host', 'autonomy', 'delivery', 'operator_prompt'} & set(portable.MODULES))
        for module, names in ((dialogue, ('Session',)), (creation, ('_turn',)), (bridge, ('execute',)),
                              (orchestrator, ('command', 'start', 'tick', 'send_waiting')),
                              (dispatch_queue, ('admit', 'enqueue', 'transition')),
                              (development, ('prepare', 'intent', 'publish'))):
            for name in names:
                self.assertFalse(hasattr(module, name), f'{module.__name__}.{name}')
        for flag in ('--new','--current','--follow-up','--return-result','--archive-completed','--turns'):
            with self.subTest(flag=flag), redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                self.cli(flag)
        with self.assertRaises(store.StoreError):
            self.cli('--legacy')
        self.assertEqual(before, self.db.read_bytes())

    def test_receipts_only_and_local_stop(self):
        self.event('creation.start', **self.group)
        self.event('creation.candidate', digest='a'*64, text='hidden body')
        before = self.db.read_bytes()
        result = self.cli('--legacy')
        self.assertFalse(result['can_resume'] or result['dispatch'])
        self.assertIn('1.4', result['migration'])
        self.assertEqual(result['records'][-1]['digest'], 'a'*64)
        self.assertNotIn('hidden', str(result))
        self.assertEqual(before, self.db.read_bytes())
        with patch.dict('os.environ', CODEX_THREAD_ID=str(uuid4())), self.assertRaises(store.StoreError):
            self.cli('--stop', dict(reason='wrong owner'))
        for _ in range(2):
            self.assertTrue(self.cli('--stop', dict(reason='stop'))['local_only'])
        self.assertEqual([r['kind'] for r in self.cli('--legacy')['records']],
                         ['creation.start', 'creation.candidate', 'creation.stop'])
        self.assertEqual(list(self.root.iterdir()), [])

    def test_blocked_after_handoff(self):
        self.event('creation.start', **self.group)
        self.event('dialogue.frozen', owner=self.owner)
        with self.assertRaises(store.StoreError):
            self.cli('--stop', dict(reason='blocked'))
        self.assertFalse(self.cli('--legacy')['can_resume'])

    def test_inflight(self):
        self.event('creation.start', **self.group)
        jobs.reserve(self.db, dict(project_id='p', task_id='t', request_id='x', expected_version=2,
                     model='offline', instruction='never sent'), admit=lambda db: None)
        self.assertEqual(self.cli('--legacy')['jobs'][0]['stage'], 'reserved')
        with self.assertRaises(store.StoreError):
            self.cli('--stop', dict(reason='blocked'))

    def test_unresolved_approval(self):
        self.event('creation.start', **self.group)
        self.event('approval.open', question='hidden')
        before = self.db.read_bytes()
        with self.assertRaises(store.StoreError):
            self.cli('--stop', dict(reason='blocked'))
        self.assertEqual(before, self.db.read_bytes())

    def test_completed_receipts_and_independence(self):
        self.event('creation.start', **self.group)
        self.event('creation.plan', **self.brief)
        rows = [dict(name='report.md', text='offline')]
        manifest = files.candidates(rows, self.brief['names'])
        digest = contract.stamp(manifest)
        runs = []
        def job(role, body):
            rid = contract.role_id(self.uid, role)
            model = self.group['models'][role]
            proof = dict(thread=dict(workspace=rid, model=model, effort='high', login='chatgpt',
                         sandbox='readOnly', network=False), started={},
                         sandbox=dict(write_denied=True, sha256=self.group['goal_sha256']),
                         finished=dict(process_closed=True, outcome='completed'))
            runs.append(dict(self.scope, request_id=rid, model=model, thread_id=role, turn_id='offline',
                         status='completed', expected_version=2, receipts=proof, result=json.dumps(body)))
            return rid
        build = job('build', dict(status='ready', summary='built', files=rows))
        self.event('creation.candidate', job=build, manifest=manifest, digest=digest)
        report = dict(verdict='pass', summary='checked', evidence='offline',
                      observation=dict(trigger='',expected='',observed=''))
        review = job('review', report)
        self.event('creation.review', job=review, **report)
        self.event('creation.saving', digest=digest)
        with self.assertRaises(store.StoreError):
            self.cli('--stop', dict(reason='blocked'))
        saved = self.event('creation.saved', root=str(self.root), manifest=manifest, digest=digest)
        self.event('job.review', job=review, creation=self.uid, verdict='accepted')
        store.apply(self.db, dict(self.scope, action='task.transition', status='completed', evidence='saved', expected_version=2))
        self.assertEqual(self.cli('--legacy')['state'], 'completed')
        data = store.snapshot(self.db)
        def verify():
            return creation._source(data, runs, data['projects'][0], saved, self.group['identity'])
        self.assertEqual(verify()['digest'], digest)
        for changes in (dict(thread_id='build'),dict(expected_version=3),dict(result='{}')):
            with patch.dict(runs[-1], changes), self.assertRaises(store.StoreError):
                verify()
        with patch.dict(runs[0], result='{}'), self.assertRaises(store.StoreError):
            verify()
        self.assertEqual(list(self.root.iterdir()), [])


if __name__ == '__main__':
    unittest.main()
