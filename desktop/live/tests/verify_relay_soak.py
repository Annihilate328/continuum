"""Temporary SQLite ledgers and synthetic turns only. No live agents or Codex sessions."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
from io import BytesIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import re
import subprocess
import sys
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import verify_native_relay as fixture
from verify_native_relay import relay, stage, store, uid


class Chains(unittest.TestCase):
    def fresh(self):
        case = fixture.Transfer('test_original_checks')
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.mode()
        return case

    def reserve(self, case, limit=3):
        case.measure.return_value = stage(uid())
        case.path.write_text(uid())
        case.req.update(sha256=relay.handoff.fingerprint(case.root, case.path.name)[1])
        grant = case.check(limit=limit)
        self.assertEqual(grant['action'], 'create_once')
        self.assertEqual(grant['task'], case.t.tid)
        self.assertEqual(grant['project'], case.pid)
        self.assertEqual(grant['source'], os.environ['CODEX_THREAD_ID'])
        self.assertEqual(grant['remaining'], limit - 1)
        self.assertNotIn('ticket', case.req)
        return grant

    def hop(self, case, limit):
        grant = self.reserve(case, limit)
        ticket, source, target = grant['ticket'], grant['source'], uid()
        self.assertRaises(ValueError, case.t.start, 'work')
        self.assertEqual(relay.handoff.update(case.root, source, None, 'status')['ticket'], ticket)
        relay.handoff.update(case.root, source, ticket, 'bind', target)
        self.assertRaises(ValueError, relay.handoff.update, case.root, uid(), ticket, 'accept')
        with ThreadPoolExecutor(3) as pool:
            accept = lambda _: relay.handoff.update(case.root, target, ticket, 'accept')['action']
            actions = list(pool.map(accept, range(3)))
            self.assertCountEqual(actions, ['accepted', 'already_accepted', 'already_accepted'])
            os.environ['CODEX_THREAD_ID'] = target
            self.assertRaises(ValueError, case.t.start, 'work')
            replies = list(pool.map(lambda _: case.resume(ticket=ticket), range(3)))
        self.assertCountEqual([r['reused'] for r in replies], [False, True, True])
        first = next(r for r in replies if not r['reused'])
        self.assertEqual(first['owner'], target)
        self.assertEqual(first['remaining'], limit - 1)
        self.assertEqual(first['task'], case.t.tid)
        self.assertEqual(dict(first, reused=True), case.resume(ticket=ticket))
        self.assertEqual(case.t.create('development', case.rid)['task'], case.t.tid)
        return first

    def test_bounded_chain(self):
        case = self.fresh()
        t = case.t
        active = t.start('work')
        self.assertEqual(case.check(limit=3)['reason'], 'inflight')
        t.finish(active)
        t.finish(t.start('test'), status='rejected')
        owners = [t.owner]
        for left in (3, 2, 1):
            resumed = self.hop(case, left)
            self.assertEqual(resumed['team']['missing'], ['test'])
            self.assertEqual(resumed['team']['rejections'], 1)
            self.assertRaises(ValueError, t.close)
            for prior in owners:
                with patch.dict(os.environ, CODEX_THREAD_ID=prior):
                    self.assertRaises(ValueError, t.start, 'work')
                self.assertRaises(ValueError, t.start, 'test', prior)
            owners.append(resumed['owner'])
            t.finish(t.start('work'))
        self.assertEqual(case.check(limit=3)['reason'], 'limit')
        self.assertEqual(relay.handoff.pending(case.root)['action'], 'clear')
        t.finish(t.start('test'), basis='v2')
        self.assertRaises(ValueError, t.close)
        self.assertEqual(t.close('v2')['status'], 'completed')
        self.assertRaises(ValueError, t.close, 'v2')
        events = store.snapshot(t.db)['events']
        for kind in ('native.frozen', 'native.accepted'):
            self.assertEqual([e['evidence']['remaining'] for e in events if e['kind'] == kind], [2, 1, 0])
        self.assertEqual(sum(e['kind'] == 'task.create' for e in events), 1)
        self.assertEqual(sum(e['status'] == 'completed' for e in events), 1)
        for path in (t.db, relay.handoff.ledger_path(case.root)):
            with closing(store._connect(path, readonly=True)) as db:
                self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')

    def test_budget_and_identity(self):
        case = self.fresh()
        for bad in (False, True, -1, 0, 4, '3', 2.0, None):
            self.assertRaises(ValueError, case.check, limit=bad)
        self.hop(case, 2)
        self.assertRaises(ValueError, case.check, limit=3, **fixture.listing(case.root))
        other = case.root / 'other.md'
        other.write_bytes(case.path.read_bytes())
        self.assertRaises(ValueError, case.check, limit=3, checkpoint=other.name)
        self.assertRaisesRegex(ValueError, 'predates acceptance', case.check, limit=3)
        case.measure.return_value = stage(uid())
        self.assertEqual(case.check(limit=3)['remaining'], 0)

    def test_no_implicit_continuation(self):
        case = self.fresh()
        self.hop(case, 3)
        case.opt.handoff_once = None
        self.assertEqual(case.check(limit=3)['reason'], 'permission')
        case.opt.handoff_once = 0
        case.measure.return_value = stage(uid())
        self.assertEqual(case.check()['remaining'], 0)


    def test_no_task_substitution(self):
        case = self.fresh()
        self.hop(case, 3)
        other = case.t.create('development', uid())
        self.assertRaises(ValueError, relay.check, str(case.root), other['task'], case.opt, dict(case.req, limit=2))
        self.assertEqual(relay.handoff.pending(case.root)['action'], 'clear')
        self.hop(case, 2)

    def test_concurrent_reservation(self):
        case = self.fresh()
        self.hop(case, 3)
        case.measure.return_value = stage(uid())

        def attempt(_):
            try:
                return case.check(limit=3)['ticket']
            except ValueError:
                return None

        with ThreadPoolExecutor(4) as pool:
            ticket, = filter(None, pool.map(attempt, range(4)))
        owner = os.environ['CODEX_THREAD_ID']
        saved = relay.handoff.update(case.root, owner, None, 'status')
        self.assertEqual((saved['ticket'], saved['remaining']), (ticket, 1))
        self.assertRaises(ValueError, relay.handoff.update, case.root, owner, ticket, 'bind', case.t.owner)
        self.assertRaises(ValueError, case.t.start, 'work')
        relay.handoff.update(case.root, owner, ticket, 'close', confirmed_stopped=True)
        self.release(case)
        self.assertEqual(case.check(limit=3)['reason'], 'limit')

    def release(self, case):
        req = dict(case.req, confirmed_stopped=True, evidence=uid())
        result = relay.release(str(case.root), case.t.tid, req)
        self.assertEqual((result['action'], result['remaining']), ('released', 0))
        self.assertRaises(ValueError, relay.release, str(case.root), case.t.tid, req)

    def interrupted(self, case, after_commit):
        # Use a real process death on both sides of the second ledger commit.
        # The workspace and the input below come exclusively from this fixture.
        worker = """
from pathlib import Path
from types import SimpleNamespace
import json, os, sys
sys.path.insert(0, sys.argv[1])
from verify_native_relay import dialogue, relay, stage, uid, verify_native_team
root = Path.cwd()
dialogue.DB = root / 'ledger/control.db'
dialogue.ws.directory = verify_native_team.Team.directory
tid, request, committed = json.load(sys.stdin)
turn = stage(uid())
relay.measure = lambda *args: turn
if committed:
    relay.handoff.verify_pending = lambda *args: os._exit(42)
else:
    freeze = relay.freeze
    def stop(*args):
        freeze(*args)
        os._exit(41)
    relay.freeze = stop
relay.check(str(root), tid, SimpleNamespace(handoff_once=0, confirmed=False), request)
"""
        data = json.dumps([case.t.tid, dict(case.req, limit=2), after_commit]).encode()
        result = subprocess.run(
            [sys.executable, '-I', '-B', '-S', '-X', 'utf8', '-c', worker, str(Path(__file__).resolve().parent)],
            input=data, capture_output=True, cwd=case.root, timeout=45,
            env=dict(os.environ, CODEX_HOME=str(case.root / 'empty')))
        self.assertEqual(result.returncode, 42 if after_commit else 41, result.stderr.decode())
        self.assertRaises(ValueError, case.t.start, 'work')

    def test_crash_before_commit(self):
        case = self.fresh()
        self.hop(case, 3)
        self.interrupted(case, False)
        self.assertEqual(relay.handoff.pending(case.root)['action'], 'clear')
        self.release(case)
        self.assertEqual(case.check(limit=3)['reason'], 'limit')
        case.t.finish(case.t.start('test'))
        self.assertEqual(case.t.close()['status'], 'completed')

    def test_crash_after_commit(self):
        case = self.fresh()
        self.hop(case, 3)
        self.interrupted(case, True)
        source, target = os.environ['CODEX_THREAD_ID'], uid()
        saved = relay.handoff.update(case.root, source, None, 'status')
        self.assertEqual((saved['action'], saved['remaining']), ('reserved', 1))
        self.assertRaises(ValueError, relay.release, str(case.root), case.t.tid,
                          dict(case.req, confirmed_stopped=True, evidence=uid()))
        self.assertRaises(ValueError, case.check, limit=3)
        relay.handoff.update(case.root, source, saved['ticket'], 'bind', target)
        relay.handoff.update(case.root, target, saved['ticket'], 'accept')
        os.environ['CODEX_THREAD_ID'] = target
        self.assertEqual(case.resume(ticket=saved['ticket'])['remaining'], 1)
        self.hop(case, 1)
        case.t.finish(case.t.start('test'))
        self.assertEqual(case.t.close()['status'], 'completed')


class PackagedChain(unittest.TestCase):
    """Exercise the extracted CLIs with isolated synthetic PostToolUse inputs."""

    def test_three_transfers(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        base = Path(folder.name).resolve()
        root, home, app = base / '项目', base / '模拟宿主', base / '程序'
        root.mkdir()
        with ZipFile(BytesIO(fixture.portable.build())) as archive:
            archive.extractall(app)
        db, cli = app / 'records/live/control.db', app / 'desktop/live/dialogue.py'
        handoff, hook = cli.with_name('handoff.py'), cli.with_name('context_hook.py')

        def command(sid, path, args, data=None, *, reject=False):
            cp = subprocess.run(
                [sys.executable, '-I', '-B', '-S', '-X', 'utf8', path, *args], cwd=root,
                env=dict(os.environ, CODEX_THREAD_ID=sid, CODEX_HOME=str(home)),
                input=json.dumps(data or {}).encode(), capture_output=True, timeout=45)
            self.assertNotIn(b'Traceback', cp.stderr)
            self.assertEqual(bool(cp.returncode), reject, cp.stderr.decode())
            if cp.stdout and not reject:
                return json.loads(cp.stdout)

        source, rid = uid(), uid()
        args = ['--project', root, '--connect', '--request-id', rid]
        task = dict(goal=rid, profile='development', reason=rid)
        created = command(source, cli, args, task)
        tid = created['task']
        fixture.preference(db, created['project'], 'auto')
        record = ['--project', root, '--record', '--task', tid]
        project = fixture.listing(root)
        hook_args = ['--project', root, '--at', '80', '--audit']

        def assignment(owner, role):
            part = dict(assignment_id=uid(), thread_id=uid())
            command(owner, cli, record, dict(part, action='agent.start', role=role, title=rid))
            command(owner, cli, record, dict(part, action='agent.finish', expected_version=2, status='accepted',
                                              report=rid, evidence=rid, basis=rid))
            return part

        original = assignment(source, 'work')
        for budget in (3, 2, 1, 0):
            now = datetime.now(timezone.utc)
            turn, target = uid(), uid()
            journal = home / now.strftime('sessions/%Y/%m/%d/rollout-%Y-%m-%dT%H-%M-%S-')
            journal = journal.with_name(journal.name + source + '.jsonl')
            journal.parent.mkdir(exist_ok=True, parents=True)
            meta = dict(type='event_msg', payload=dict(type='task_started', turn_id=turn))
            info = dict(model_context_window=1000, last_token_usage=dict(total_tokens=800),
                        total_token_usage=dict(total_tokens=2000))
            count = dict(type='event_msg', timestamp=now.isoformat(), payload=dict(type='token_count', info=info))
            journal.write_text(json.dumps(meta) + '\n' + json.dumps(count) + '\n', encoding='utf8')
            event = dict(hook_event_name='PostToolUse', session_id=source, turn_id=turn, cwd=str(root),
                         transcript_path=str(journal))
            emitted = command(source, hook, hook_args, event)
            if not budget:
                self.assertIsNone(emitted)
                self.assertEqual(relay.handoff.health(root, source)['action'], 'ineligible')
                break
            hint = emitted['hookSpecificOutput']['additionalContext']
            signal = re.search(r'--from-hook ([a-f0-9]{32})', hint)[1]
            self.assertIsNone(command(source, hook, hook_args, event))
            path = root / 'record.md'
            path.write_text(rid + str(budget))
            # Re-requesting three cannot increase what this chain has left.
            request = dict(project, action='task.checkpoint', checkpoint=path.name,
                           sha256=relay.handoff.fingerprint(root, path.name)[1], hook=dict(turn=turn, code=signal),
                           limit=3, expected_version=2, pending=uid(), stopped=True, can_finish=False)
            grant = command(source, cli, record + ['--handoff-once'], request)
            self.assertEqual((grant['remaining'], grant['threshold'], grant['trigger']),
                             (budget - 1, 80, 'PostToolUse'))
            ticket = grant['ticket']
            bound = command(source, handoff, ['bind', '--ticket', ticket, '--target', target])
            self.assertEqual(bound['target'], target)
            accepted = command(target, handoff, ['accept', '--ticket', ticket])
            self.assertEqual(accepted['action'], 'accepted')
            resumed = command(target, cli, record, dict(project, action='relay.accept', ticket=ticket))
            self.assertFalse(resumed['reused'])
            self.assertEqual((resumed['owner'], resumed['remaining']), (target, budget - 1))
            self.assertEqual([a['id'] for a in resumed['team']['agents']], [original['assignment_id']])
            self.assertEqual(command(target, cli, args, task)['task'], tid)
            command(source, cli, args, task, reject=True)
            source = target
        assignment(source, 'test')
        close = dict(action='task.transition', status='completed', expected_version=2, basis=rid, evidence=rid)
        self.assertEqual(command(source, cli, record, close)['status'], 'completed')
        command(source, cli, record, close, reject=True)
        events = store.snapshot(db)['events']
        self.assertEqual([e['evidence']['remaining'] for e in events if e['kind'] == 'native.accepted'], [2, 1, 0])
        self.assertEqual(sum(e['status'] == 'completed' for e in events), 1)
        self.assertEqual(relay.handoff.pending(root)['action'], 'clear')


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--cycles':
        cycles = int(sys.argv[2])
        if cycles < 1:
            raise SystemExit('expected a positive cycle count')
        suite = unittest.TestSuite(Chains('test_bounded_chain') for _ in range(cycles))
        result = unittest.TextTestRunner(failfast=True).run(suite)
        sys.exit(not result.wasSuccessful())
    unittest.main()
