"""Offline native controller tests. All events, identities and stores are disposable."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import chdir, closing
from datetime import datetime, timezone
from io import BytesIO
import json
import os
import re
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile

from verify_live import LIVE as LIVE
import agent_models
import dialogue
import native_relay as relay
import portable
import store
import verify_native_team


def uid():
    return str(uuid4())


def listing(root):
    return dict(projects=[dict(projectId=uid(), path=str(root), rootPaths=[str(root)],
                               hostId='local', projectKind='local')])


def stage(turn, used=80, **extra):
    return dict(action='handoff' if used >= 80 else 'monitor', turn=turn, trigger='stage',
                used=used, window=100, threshold=80, percent=used,
                observed_at=datetime.now(timezone.utc).isoformat(), **extra)


def preference(path, pid, mode):
    current = agent_models.selection(store.snapshot(path)['events'], pid, agent_models.CONTEXT)
    return agent_models.update(path, dict(project_id=pid, revision=current['revision'],
        created_at=store.snapshot(path)['projects'][0]['created_at'], context=dict(mode=mode, at=80, warn=75)))


class Transfer(unittest.TestCase):
    def setUp(self):
        self.t = t = verify_native_team.Team('test_retry')
        self.addCleanup(t.doCleanups)
        t.setUp()
        self.enterContext(chdir(t.project))
        self.root, self.turn, self.rid, self.target = t.project, uid(), uid(), uid()
        self.opt = SimpleNamespace(handoff_once=0, confirmed=False)
        self.row = t.create('development', self.rid)
        t.tid = self.row['task']
        self.pid = self.row['project']
        self.path = t.project / 'task.md'
        self.path.write_text(self.rid)
        self.req = dict(listing(t.project), stopped=True, can_finish=False, pending=uid(),
                        expected_version=2, checkpoint=self.path.name,
                        sha256=relay.handoff.fingerprint(t.project, self.path.name)[1])
        self.measure = self.enterContext(patch.object(relay, 'measure', return_value=stage(self.turn)))

    def mode(self, name='auto'):
        preference(self.t.db, self.pid, name)

    def check(self, **kw):
        return relay.check(str(self.root), self.t.tid, self.opt, dict(self.req, **kw))

    def issue(self):
        self.mode()
        grant = self.check()
        self.assertEqual(grant['action'], 'create_once')
        self.req.update(ticket=grant['ticket'])
        return grant['ticket']

    def bind(self, ticket):
        relay.handoff.update(self.root, self.t.owner, ticket, 'bind', self.target)
        relay.handoff.update(self.root, self.target, ticket, 'accept')
        os.environ['CODEX_THREAD_ID'] = self.target

    def resume(self, **kw):
        return relay.resume(str(self.root), self.t.tid, dict(self.req, **kw))

    def test_legacy_request(self):
        original = 'native-' + relay.ws.digest(dialogue.contract.encode([self.pid, self.t.owner, self.rid]).encode())
        with closing(store._connect(self.t.db)) as db:
            row = db.execute("SELECT entity FROM events WHERE kind='task.create'").fetchone()
            task = json.loads(row[0])
            cmd = dict(source=relay.native_team.SOURCE, project_id=self.pid, task_id=self.t.tid,
                       action='task.create', request_id=original, title=task['title'], evidence=self.t.owner)
            db.execute("UPDATE events SET request_id=?, request_hash=? WHERE kind='task.create'",
                       (original, relay.ws.digest(store._json(cmd).encode())))
        self.assertTrue(self.t.create('development', self.rid)['reused'])
        self.bind(self.issue())
        self.resume()
        self.assertEqual(self.t.create('development', self.rid)['task'], self.t.tid)
        self.assertEqual(len(store.snapshot(self.t.db)['tasks']), 1)

    def test_project_request_scope(self):
        with patch.dict(os.environ, CODEX_THREAD_ID=uid()):
            self.assertRaises(ValueError, self.t.create, 'development', self.rid)
        self.assertEqual(len(store.snapshot(self.t.db)['tasks']), 1)

    def test_modes(self):
        self.assertEqual(self.check()['reason'], 'off')
        self.measure.assert_not_called()
        for mode, reason in [('notice','notice'), ('ask','confirm')]:
            self.mode(mode)
            self.assertEqual(self.check()['reason'], reason)
        self.opt.handoff_once = None
        self.mode()
        self.assertEqual(self.check()['reason'], 'permission')
        self.assertTrue(self.check()['repeated'])
        self.assertFalse((self.root / '.pw-handoff').exists())
        self.mode('ask')
        self.opt.handoff_once = 0
        self.opt.confirmed = True
        self.assertEqual(self.check()['action'], 'create_once')

    def test_safe_points(self):
        self.mode()
        for changes, reason in [({'pending':''},'finish'), ({'can_finish':True},'finish'),
                                ({'stopped':False},'inflight'), ({'expected_version':1},'changed')]:
            self.assertEqual(self.check(**changes)['reason'], reason)
        part = self.t.start('work')
        self.assertEqual(self.check()['reason'], 'inflight')
        self.t.finish(part)
        self.assertRaises(ValueError, self.check, projects=[])
        self.assertRaises(ValueError, self.check, sha256=uid())
        self.assertFalse((self.root / '.pw-handoff').exists())

    def test_readings(self):
        self.mode()
        for used, expected in [(74,'below'),(75,'notice'),(79,'notice')]:
            self.measure.return_value = stage(self.turn, used)
            self.assertEqual(self.check()['reason'], expected)
        for latest in (stage(uid()), stage(self.turn, since_compaction=uid()), stage(self.turn, 79),
                       dict(action='unavailable', detail='compaction'), dict(stage(self.turn), window=90)):
            self.measure.side_effect = [stage(self.turn), latest]
            self.assertEqual(self.check()['reason'], 'changed')
        self.measure.side_effect = ValueError()
        self.assertEqual(self.check()['reason'], 'unavailable')
        self.assertFalse((self.root / '.pw-handoff').exists())

    def test_rollback(self):
        import maintenance
        original = relay.freeze
        def crash(*args):
            original(*args)
            raise OSError()
        with patch.object(relay, 'freeze', crash):
            self.assertRaises(OSError, self.issue)
        self.assertRaises(ValueError, self.t.start, 'test')
        self.assertRaises(ValueError, relay.release, str(self.root), self.t.tid, self.req)
        self.assertRaises(store.StoreError, maintenance._idle, self.t.db)
        relay.release(str(self.root), self.t.tid, dict(self.req, confirmed_stopped=True, evidence=uid()))
        maintenance._idle(self.t.db)
        self.assertEqual(self.check()['reason'], 'limit')
        self.t.finish(self.t.start('test'))
        self.t.close()

    def test_revoked(self):
        self.bind(self.issue())
        self.mode('off')
        self.assertRaises(ValueError, self.resume)
        self.assertRaises(ValueError, self.t.start, 'test')
        self.mode()
        self.assertRaises(ValueError, self.resume)
        prior = dialogue.connection(str(self.root))
        recovery = dict(reauthorized=True, confirmed_stopped=True, revision=prior['revision'],
                        hold_revision=prior['hold_revision'], evidence=uid())
        self.assertRaises(ValueError, self.resume, **dict(recovery, revision=0))
        self.assertEqual(self.resume(**recovery)['remaining'], 0)

    def test_changed_record(self):
        self.bind(self.issue())
        self.path.write_text(uid())
        self.assertRaises(ValueError, self.resume)
        self.assertRaises(ValueError, self.t.start, 'test')

    def test_unresolved(self):
        self.mode()
        for kind in ('approval.open','host.prompt'):
            store.apply(self.t.db, dict(action='event.record', source=uid(), project_id=self.pid,
                                        task_id=self.t.tid, kind=kind, evidence=uid()))
            self.assertEqual(self.check()['reason'], 'approval')
        self.assertFalse((self.root / '.pw-handoff').exists())

    def test_reject_before_measure(self):
        self.mode()
        self.assertRaises(ValueError, self.check, hook=None)
        self.t.emit('task.transition', expected_version=2, status='paused', evidence=uid())
        self.assertEqual(self.check()['reason'], 'stopped')
        store.apply(self.t.db, dict(action='event.record', source=uid(), project_id=self.pid,
                                    kind='control.global', evidence=dict(paused=True)))
        self.assertEqual(self.check()['reason'], 'policy')
        self.measure.assert_not_called()

    def test_expiry(self):
        ticket = self.issue()
        with patch.object(relay.handoff.time, 'time', return_value=10**10):
            result = relay.handoff.update(self.root, self.t.owner, ticket, 'bind', self.target)
        self.assertEqual(result['action'], 'expired')
        self.assertRaises(ValueError, relay.release, str(self.root), self.t.tid,
                          dict(self.req, confirmed_stopped=True, evidence=uid()))
        self.assertRaises(ValueError, self.t.start, 'work')

    def test_original_checks(self):
        self.t.finish(self.t.start('test'), status='rejected')
        ticket = self.issue()
        self.assertRaises(ValueError, self.check)
        self.assertRaises(ValueError, self.t.start, 'work')
        self.assertRaises(ValueError, self.resume)
        self.bind(ticket)
        self.assertRaises(ValueError, self.resume, **listing(self.root))
        first = self.resume()
        self.assertFalse(first['reused'])
        self.assertEqual(dict(first, reused=True), self.resume())
        self.assertTrue(self.t.create('development', self.rid)['reused'])
        self.assertEqual(self.check()['reason'], 'limit')
        self.assertRaises(ValueError, self.t.close)
        self.assertRaises(ValueError, self.t.start, 'test', self.t.owner)
        self.t.finish(self.t.start('test'), 'v2')
        self.assertRaises(ValueError, self.t.close)
        self.t.close('v2')
        self.assertRaises(ValueError, self.t.close, 'v2')
        with patch.dict(os.environ, CODEX_THREAD_ID=self.t.owner):
            self.assertRaises(ValueError, self.t.create, 'development', self.rid)
            self.assertFalse(dialogue.connection(str(self.root))['tasks'])
        self.assertEqual(len(store.snapshot(self.t.db)['tasks']), 1)


class Packaged(unittest.TestCase):
    def test_processes(self):
        base = Path(self.enterContext(TemporaryDirectory())).resolve()
        app, root = base / '安装', base / '项目'
        root.mkdir()
        with ZipFile(BytesIO(portable.build())) as archive:
            archive.extractall(app)
        cli, db = app / 'desktop/live/dialogue.py', app / 'records/live/control.db'
        owner, turn, target, key = uid(), uid(), uid(), uid()

        def call(who, args, data=None, fail=False):
            result = subprocess.run([sys.executable, '-I', '-B', '-X', 'utf8', cli, '--project', root, *args],
                input=json.dumps(data or {}).encode(), cwd=root, capture_output=True, timeout=45,
                env=dict(os.environ, CODEX_THREAD_ID=who, CODEX_HOME=str(base / 'empty')))
            self.assertNotIn(b'Traceback', result.stderr)
            self.assertEqual(bool(result.returncode), fail, result.stderr.decode())
            if not fail:
                return json.loads(result.stdout)

        args = ['--connect','--request-id',key]
        payload = dict(goal=key, profile='development', reason=key)
        created = call(owner, args, payload)
        task = created['task']
        record = ['--record','--task',task]
        for flag in ('--observe-context','--handoff-once'):
            self.assertEqual(call(owner, ['--connect',flag])['observation']['reason'], 'off')
            self.assertEqual(call(owner, record+[flag], dict(action='task.checkpoint'))['reason'], 'off')
        preference(db, created['project'], 'auto')
        (root / 'record.md').write_text(key)
        # Run the actual packaged Hook parser against an isolated synthetic rollout.
        home = base / 'empty'
        stamp = datetime.now(timezone.utc)
        path = home / stamp.strftime('sessions/%Y/%m/%d/rollout-%Y-%m-%dT%H-%M-%S-')
        path = path.with_name(path.name + owner + '.jsonl')
        path.parent.mkdir(parents=True)
        start = dict(type='event_msg', payload=dict(type='task_started', turn_id=turn))
        info = dict(model_context_window=1000, last_token_usage=dict(total_tokens=800),
                    total_token_usage=dict(total_tokens=2000))
        count = dict(type='event_msg', timestamp=stamp.isoformat(), payload=dict(type='token_count', info=info))
        path.write_text(json.dumps(start)+'\n'+json.dumps(count)+'\n', encoding='utf8')
        event = dict(hook_event_name='PostToolUse', session_id=owner, cwd=str(root), turn_id=turn,
                     transcript_path=str(path))
        output = subprocess.check_output([sys.executable,'-I','-B','-S',cli.with_name('context_hook.py'),
                                          '--project',root,'--at','80'],input=json.dumps(event).encode(),cwd=root,
                                         env=dict(os.environ, CODEX_THREAD_ID=owner, CODEX_HOME=str(home)),timeout=20)
        hint = json.loads(output)['hookSpecificOutput']['additionalContext']
        signal = re.search(r'--from-hook ([a-f0-9]{32})',hint)[1]
        path.unlink()
        projects = listing(root)
        checkpoint = dict(projects, action='task.checkpoint', stopped=True, can_finish=False, pending=uid(),
                          checkpoint='record.md', sha256=relay.handoff.fingerprint(root,'record.md')[1],
                          expected_version=2, hook=dict(turn=turn, code=signal))
        def send(**changes):
            return call(owner, record+['--handoff-once'], dict(checkpoint, **changes))
        self.assertEqual(send(hook=dict(turn=uid(), code=signal))['reason'], 'unavailable')
        grant = send()
        ticket = grant['ticket']
        self.assertRaises(ValueError, relay.desktop.request, root, projects['projects'][0]['projectId'],
                          owner, 80, ticket)
        self.assertEqual(grant['request']['target']['projectId'], projects['projects'][0]['projectId'])
        call(owner, record+['--handoff-once'], checkpoint, fail=True)
        self.assertEqual(relay.handoff.update(root, owner, None, 'status')['ticket'], ticket)
        relay.handoff.update(root, owner, ticket, 'bind', target)
        self.assertRaises(ValueError, relay.handoff.update, root, uid(), ticket, 'accept')
        relay.handoff.update(root, target, ticket, 'accept')
        accept = dict(projects, action='relay.accept', ticket=ticket)
        call(uid(), record, accept, fail=True)
        with ThreadPoolExecutor(2) as pool:
            replies = list(pool.map(lambda _: call(target, record, accept), range(2)))
        self.assertEqual(sorted(r['reused'] for r in replies), [False, True])
        self.assertEqual(call(target, args, payload)['task'], task)
        self.assertEqual(call(target, ['--connect'])['tasks'][0]['task'], task)
        part = dict(assignment_id=uid(), thread_id=uid())
        start = dict(part, action='agent.start', role='test', title=key)
        call(owner, record, start, fail=True)
        call(target, record, start)
        call(target, record, dict(part, action='agent.finish', status='accepted', expected_version=2,
                                  report=key, evidence=key, basis=key))
        close = dict(action='task.transition', status='completed', expected_version=2, basis=key, evidence=key)
        call(target, record, close)
        call(target, record, close, fail=True)
        events = store.snapshot(db)['events']
        self.assertEqual(sum(e['kind']=='native.accepted' for e in events), 1)
        self.assertEqual(sum(e['status']=='completed' for e in events), 1)
        self.assertNotIn(ticket, str(events))
        self.assertNotIn(signal, str(events))


if __name__ == '__main__':
    unittest.main()
