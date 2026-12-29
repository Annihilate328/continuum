"""Synthetic local checks. No business records or host turns."""
from pathlib import Path
import sqlite3
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import creation_contract as contract
import observer
import oversight
import store
import team_insights

A, B = oversight.CHANNELS


def batch(n=3):
    events, runs = [], []
    for model, ms in ((A, 1000), (B, 1500)):
        for i in range(n):
            uid = str(len(events))
            task = 't' + uid
            def record(kind, **data):
                events.append(dict(project_id='p', task_id=task, kind='creation.' + kind,
                                   source=team_insights.SOURCE, evidence=dict(uid=uid, **data)))
            record('start', contract=contract.CURRENT, mode='current', project_id='p', owner='lead', version=2,
                   task_id=task, brief=dict(names=['not-disclosed.txt']))
            for role in team_insights.ROLES:
                rid = contract.role_id(uid, role)
                message = {} if role == 'build' else dict(verdict='revise' if model == B and i == 0 else 'pass')
                record('candidate' if role == 'build' else role, job=rid, **message)
                receipt = dict(thread=dict(provider='openai', effort='high', model=model if role == 'build' else A),
                               finished=dict(outcome='completed', duration_ms=ms))
                runs.append(dict(project_id='p', task_id=task, request_id=rid, model=B, thread_id=rid,
                                 status='completed', expected_version=2, result=True,
                                 turn_id='turn-' + rid, used=ms, input_tokens=500,
                                 output_tokens=ms-500, cached=200, receipts=receipt))
    return events, runs


class Insights(unittest.TestCase):
    def test_matching(self):
        events, runs = batch()
        result = team_insights.advice(events, runs, 'p')
        self.assertNotIn('not-disclosed', str(result))
        self.assertEqual(result['build']['suggestion'], A)
        self.assertEqual(result['build']['rows'][1]['revise'], 1)
        self.assertEqual(result['build']['rows'][0]['tokens'], 1000)
        self.assertIsNone(result['test']['suggestion'])
        self.assertNotIn('plan', result)
        self.assertEqual(team_insights.advice(events, runs, 'other'), {})

    def test_incomplete_or_ambiguous(self):
        for reason in ('registered', 'partial', 'reconciled', 'duration', 'bad_total', 'duplicate',
                       'rework', 'thread', 'missing', 'status', 'scope', 'partner', 'role', 'foreign',
                       'version', 'owner', 'result', 'reused'):
            with self.subTest(reason=reason):
                events, runs = batch()
                job = runs[0]
                if reason == 'registered':
                    job['receipts'].pop('thread')
                elif reason == 'partial':
                    job['used'] = None
                elif reason == 'reconciled':
                    job['receipts']['finished']['reconciled'] = True
                elif reason == 'duration':
                    job['receipts']['finished']['duration_ms'] = None
                elif reason == 'bad_total':
                    job['used'] += 1
                elif reason == 'duplicate':
                    runs.append(dict(job, request_id='other'))
                elif reason == 'rework':
                    events[0]['evidence']['feedback'] = dict(attempt=2)
                elif reason == 'thread':
                    job['thread_id'] = runs[1]['thread_id']
                elif reason == 'missing':
                    del events[3]
                elif reason == 'status':
                    job['status'] = 'unknown'
                elif reason == 'scope':
                    events[0]['evidence']['run_tests'] = True
                elif reason == 'partner':
                    runs[1]['receipts']['thread']['model'] = B
                elif reason == 'role':
                    events[1]['evidence']['job'] = 'unrelated'
                elif reason == 'foreign':
                    job['project_id'] = 'other'
                elif reason == 'version':
                    job['expected_version'] = 1
                elif reason == 'owner':
                    job['thread_id'] = 'lead'
                elif reason == 'result':
                    job['result'] = None
                elif reason == 'reused':
                    runs.append(dict(job, request_id='another', turn_id='another'))
                advice = team_insights.advice(events, runs, 'p')
                self.assertIsNone(advice['build']['suggestion'])

    def test_tradeoff(self):
        events, runs = batch()
        for j in runs:
            if j['receipts']['thread']['model'] == A:
                j['receipts']['finished']['duration_ms'] = 3000
        self.assertIsNone(team_insights.advice(events, runs, 'p')['build']['suggestion'])

    def test_snapshot(self):
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.execute('BEGIN')
        store._schema(db, initialize=True)
        for pid in ('p', 'q'):
            store.apply_in(db, dict(action='project.create', project_id=pid, name=pid,
                                    root=str(Path.cwd() / pid), source='test'))
            for index in range(100):
                store.apply_in(db, dict(action='task.create', project_id=pid, task_id=str(index),
                                        title='test', source='test'))
        store.apply_in(db, dict(action='event.record', project_id='q', kind='control.global',
                                source='test', evidence=dict(paused=True, reason='hidden')))
        queries = []
        db.set_trace_callback(queries.append)
        view, runs = observer._local(db, True, 'p')
        self.assertEqual(len(view['projects']), 2)
        self.assertEqual(len(view['tasks']), 100)
        self.assertTrue(all(e['project_id']=='p' for e in view['events']))
        self.assertTrue(oversight.global_hold(view['events'])['paused'])
        self.assertNotIn('hidden', str(view))
        self.assertEqual(len([s for s in queries if 'FROM assignments' in s]), 1)
        self.assertEqual(runs, [])


    def test_controlled_refresh(self):
        from http.client import HTTPConnection
        import json
        from tempfile import TemporaryDirectory
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from verify_operations_api import service
        tmp = Path(self.enterContext(TemporaryDirectory()))
        db = tmp / 'control.db'
        store.apply(db, dict(action='project.create', project_id='p', name='test', root=str(tmp), source='test'))
        with service(db) as server:
            def read(revision=''):
                conn = HTTPConnection('127.0.0.1', server.server_port, timeout=5)
                try:
                    headers = {'X-Continuum-View':revision} if revision else {}
                    conn.request('GET', '/api/observe?project=p&agents=1', headers=headers)
                    response = conn.getresponse()
                    self.assertEqual(response.status, 200)
                    return response.getheader('X-Continuum-View'), json.loads(response.read())
                finally:
                    conn.close()
            first, payload = read()
            self.assertTrue(first)
            self.assertTrue(payload['nonce'])
            self.assertEqual(read(first)[1], dict(unchanged=True, revision=first, workspace=payload['workspace']))
            store.apply(db, dict(action='task.create', project_id='p', task_id='new', title='task', source='test'))
            second, updated = read(first)
            self.assertNotEqual(first, second)
            self.assertEqual(updated['tasks'][0]['id'], 'new')
            self.assertNotIn('usage', updated['projects'][0]['ops'][0])
            server.review_only = True
            self.assertTrue(read(second)[1]['readonly'])

    def test_native_progress(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import native_team
        import operations
        from verify_operations import A as at, NEXT, OWNER, data, event
        d = data()
        d['tasks'][0]['assignments'] = [
            dict(id='a', title='制作中', thread_id=NEXT, status='active', model=None,
                 version=1, write_paths=[], created_at=at, updated_at=at)]
        d['events'] = [
            event(1, 'dialogue.native', dict(owner=OWNER, plan=native_team.decide(
                dict(profile='sensitive', reason='不返回原文')))),
            dict(event(2, 'assignment.create', dict(role='work')), assignment_id='a'),
        ]
        state = operations.rows(d, [], 'p')[0]['acceptance']
        self.assertEqual(state['waiting'], ['制作中'])
        self.assertEqual(state['required'], 2)
        self.assertEqual(len(state['missing']), 2)
        self.assertTrue(state['pending'])
        self.assertFalse(state['ready'])
        self.assertNotIn('不返回原文', str(state))


if __name__ == '__main__':
    unittest.main()
