"""Isolated projection checks. Run: python tests/verify_operations.py"""
from copy import deepcopy
from pathlib import Path
import sys
import unittest
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import native_team
import operations

A = '2026-01-01T00:00:00Z'
B = '2026-01-01T01:00:00+01:00'
OWNER = '11111111-1111-4111-8111-111111111111'
NEXT = '22222222-2222-4222-8222-222222222222'
LAST = '33333333-3333-4333-8333-333333333333'


def task(pid, tid, **kw):
    return dict(project_id=pid, id=tid, title='任务 ' + tid, status='running',
                created_at=A, updated_at=B, assignments=[], **kw)


def event(n, kind, body, tid='root', pid='p', source=native_team.SOURCE, **kw):
    return dict(id=n, kind=kind, evidence=body, project_id=pid, task_id=tid,
                source=source, recorded_at=A, assignment_id=None, status=None, **kw)


def job(rid='r', tid='root', pid='p', **kw):
    j = dict(request_id=rid, task_id=tid, project_id=pid, thread_id='thread',
             turn_id='turn', status='completed', model='requested',
             used=30, cached=70, input_tokens=20, output_tokens=10,
             created_at=A, updated_at=B, receipts={'thread': {'model': 'actual'}},
             result=True)
    j.update(kw)
    return j


def data():
    return dict(tasks=[task('p', 'root')], flows=[], events=[], queue=[])


class ProjectionTests(unittest.TestCase):
    def test_empty_and_project_isolation(self):
        d = data()
        d['tasks'].append(task('other', 'root'))
        d['events'] = [event(1, 'dialogue.native', {'owner': NEXT}, pid='other')]
        result = operations.rows(d, [job(pid='other')], 'p')
        self.assertEqual(len(result), 1)
        self.assertIsNone(result[0]['owner'])
        self.assertEqual(result[0]['usage'], [])
        self.assertEqual(operations.rows(d, [], 'missing'), [])
        self.assertEqual(operations.rows(d, [], None), [])

    def test_flow_dependencies_and_usage(self):
        d = data()
        d['tasks'].extend([task('p', 'a'), task('p', 'b')])
        d['flows'] = [dict(project_id='p', task_id='root', nodes={
            'first': dict(task_id='a', title='制作', depends=[], jobs=['r'], model='requested'),
            'second': dict(task_id='b', title='测试', depends=['first'], jobs=[], model='requested')})]
        r = operations.rows(d, [job(tid='a')], 'p')
        self.assertEqual(len(r), 1)
        self.assertEqual(r[0]['agents'][1]['depends'], ['a'])
        u = r[0]['usage'][0]
        self.assertEqual((u['input'], u['output'], u['cached'], u['total']), (20, 10, 70, 30))
        self.assertEqual((u['model'], u['requested']), ('actual', 'requested'))
        self.assertEqual(r[0]['started'], '2026-01-01T00:00:00Z')

    def test_duplicate_partial_and_context_not_consumption(self):
        d = data()
        j = job(context=dict(last=999, window=1000), status='unknown')
        u = operations.rows(d, [j], 'p')[0]['usage'][0]
        self.assertTrue(all(u[k] is None for k in ('input', 'output', 'cached', 'total')))
        duplicate = operations.rows(d, [job(), job(rid='other')], 'p')[0]['usage']
        self.assertEqual(len(duplicate), 1)
        self.assertTrue(duplicate[0]['hasTurn'])
        self.assertEqual(duplicate[0]['total'], 30)
        j = job(used=None, input_tokens=None, output_tokens=None, cached=None,
                context=dict(last=999, window=1000))
        self.assertIsNone(operations.rows(d, [j], 'p')[0]['usage'][0]['total'])
        self.assertFalse(operations.rows(d, [job(turn_id=None)], 'p')[0]['usage'][0]['hasTurn'])

    def test_ambiguous_turn_and_superseded_review(self):
        d = data()
        d['tasks'].append(task('p', 'second'))
        r = operations.rows(d, [job(), job(rid='other', tid='second')], 'p')
        self.assertTrue(all(u['total'] is None for t in r for u in t['usage']))
        d['events'] = [event(1, 'job.finding', dict(job='r', status='blocked')),
                       event(2, 'creation.superseded', dict(uid='a', next_uid='b'))]
        r = operations.rows(d, [job()], 'p')
        self.assertFalse(any(a['kind']=='review' for t in r for a in t['alerts']))

    def test_running_period_is_separate_from_task_age(self):
        d = data()
        d['events'] = [dict(event(1, 'task.transition', {}), status='running',
                            recorded_at='2026-01-03T00:00:00Z')]
        row = operations.rows(d, [], 'p')[0]
        self.assertEqual(row['runningSince'], '2026-01-03T00:00:00Z')
        self.assertNotEqual(row['runningSince'], row['started'])
        d['tasks'][0]['status'] = 'paused'
        self.assertIsNone(operations.rows(d, [], 'p')[0]['runningSince'])

    def test_native_generations_and_no_secrets(self):
        d = data()
        d['events'] = [
            event(1, 'dialogue.native', {'owner': OWNER}),
            event(2, 'dialogue.context', dict(owner=OWNER, reason='ready', used=827, window=1000,
                                             ticket='secret-ticket')),
            event(3, 'native.frozen', dict(owner=OWNER, remaining=2, ticket='secret-ticket')),
            event(4, 'native.accepted', dict(owner=NEXT, source=OWNER, remaining=2)),
            event(5, 'native.frozen', dict(owner=NEXT, remaining=1)),
            event(6, 'native.accepted', dict(owner=LAST, source=NEXT, remaining=1)),
        ]
        before = deepcopy(d)
        row = operations.rows(d, [], 'p')[0]
        self.assertEqual(row['owner'], LAST)
        self.assertEqual([x['stage'] for x in row['transfers']], ['frozen','accepted','frozen','accepted'])
        self.assertEqual(row['transfers'][0]['percent'], 82.7)
        self.assertEqual(row['transfers'][-1]['source'], NEXT)
        self.assertNotIn('secret-ticket', str(row))
        self.assertEqual(d, before)
        d['events'].pop()
        self.assertIsNone(operations.rows(d, [], 'p')[0]['owner'])

    def test_native_assignments_and_alerts(self):
        d = data()
        d['tasks'][0]['assignments'] = [
            dict(id='a', title='制作', thread_id=NEXT, status='active', model='preferred',
                 version=1, write_paths=[], created_at=A, updated_at=A),
            dict(id='b', title='测试', thread_id=LAST, status='issued', model=None,
                 version=1, write_paths=[], created_at=A, updated_at=A)]
        d['events'] = [
            event(1, 'dialogue.native', dict(owner=OWNER, plan=native_team.decide(
                dict(profile='development', reason='测试')))),
            dict(event(2, 'assignment.create', dict(role='work')), assignment_id='a'),
            dict(event(3, 'assignment.create', dict(role='test')), assignment_id='b'),
            event(4, 'approval.open', dict(agent='private raw prompt', reason='额度不足', ticket='secret')),
        ]
        row = operations.rows(d, [job(status='failed')], 'p')[0]
        self.assertEqual(row['agents'][1]['depends'], [])
        self.assertTrue(row['agents'][1]['inferred'])
        self.assertIsNone(row['agents'][0]['model'])
        self.assertEqual(row['agents'][0]['requested'], 'preferred')
        self.assertEqual({a['kind'] for a in row['alerts']}, {'execution', 'quota'})
        self.assertNotIn('private raw prompt', str(row))
        self.assertNotIn('secret', str(row))

    def test_approval_receipt_and_quota(self):
        d = data()
        d['events'] = [event(1, 'approval.open', dict(agent='x', reason='确认')),
                       event(2, 'approval.receipt', dict(ref=1, decision='confirmed', reason='ok')),
                       event(3, 'control.policy', dict(cap=30, model=None, parallel=None))]
        row = operations.rows(d, [job()], 'p')[0]
        self.assertEqual([a['kind'] for a in row['alerts']], ['quota'])
        self.assertEqual(row['status'], 'running')

    def test_context_restrictions_and_resolution(self):
        for reason, kind in [('permission', 'permission'), ('limit', 'quota'),
                             ('approval', 'approval'), ('changed', 'transfer')]:
            with self.subTest(reason=reason):
                d = data()
                d['events'] = [event(1, 'dialogue.native', dict(owner=OWNER)),
                               event(2, 'dialogue.context', dict(owner=OWNER, reason=reason,
                                                                detail='private ticket'))]
                row = operations.rows(d, [], 'p')[0]
                self.assertEqual([a['kind'] for a in row['alerts']], [kind])
                self.assertNotIn('private ticket', str(row))
                d['events'].extend([event(3, 'native.frozen', dict(owner=OWNER)),
                                    event(4, 'native.accepted', dict(owner=NEXT, source=OWNER))])
                row = operations.rows(d, [], 'p')[0]
                self.assertEqual(row['alerts'], [])
                self.assertEqual(row['owner'], NEXT)

    def test_release_and_project_scoping(self):
        d = data()
        d['tasks'].append(task('p', 'second'))
        d['events'] = [event(1, 'dialogue.native', dict(owner=OWNER)),
                       event(2, 'native.frozen', dict(owner=OWNER)),
                       event(3, 'native.released', dict(owner=OWNER, remaining=0)),
                       event(4, 'control.policy', dict(cap=30, model=None, parallel=None), tid=None),
                       event(5, 'approval.open', dict(reason='确认'), tid='second')]
        rows = {r['id']: r for r in operations.rows(d, [job()], 'p')}
        self.assertEqual(rows['root']['owner'], OWNER)
        self.assertEqual(rows['root']['transfers'][-1]['target'], OWNER)
        self.assertEqual(sum(a['kind'] == 'quota' for r in rows.values() for a in r['alerts']), 1)
        self.assertNotIn('approval', [a['kind'] for a in rows['root']['alerts']])
        self.assertIn('approval', [a['kind'] for a in rows['second']['alerts']])

    def test_file_handoff_remaining_is_not_turns(self):
        d = data()
        source = '原对话 · 文件协作'
        d['events'] = [event(1, 'dialogue.opened', dict(owner=OWNER), source=source),
                       event(2, 'dialogue.frozen', dict(owner=OWNER, remaining=17), source=source),
                       event(3, 'dialogue.accepted', dict(owner=NEXT, predecessor=OWNER, remaining=17), source=source)]
        r = operations.rows(d, [], 'p')[0]
        self.assertEqual([t['remaining'] for t in r['transfers']], [0, 0])
        self.assertEqual(r['owner'], NEXT)

    def test_file_owner_and_unregistered_turns(self):
        d = data()
        d['events'] = [event(1, 'creation.start', dict(owner=OWNER), source='原对话 · 文件协作')]
        r = operations.rows(d, [job(thread_id=NEXT), job(rid='r2', thread_id=NEXT, turn_id='turn2')], 'p')[0]
        self.assertEqual(r['owner'], OWNER)
        self.assertEqual(len(r['agents']), 1)
        self.assertEqual(r['agents'][0]['role'], 'turn')
        self.assertTrue(all(u['hasTurn'] for u in r['usage']))

    def test_rework_preserves_owner_and_current_file_state(self):
        d = data()
        source = '原对话 · 文件协作'
        d['events'] = [event(1, 'creation.start', dict(uid='a', owner=OWNER), source=source),
                       event(2, 'dialogue.frozen', dict(owner=OWNER), source=source),
                       event(3, 'dialogue.accepted', dict(owner=NEXT, predecessor=OWNER), source=source),
                       event(4, 'creation.start', dict(uid='b', owner=OWNER), source=source),
                       event(5, 'creation.stop', dict(uid='a'), source=source)]
        r = operations.rows(d, [], 'p')[0]
        self.assertEqual(r['owner'], NEXT)
        self.assertEqual(r['status'], 'running')
        d['events'].append(event(6, 'creation.partial', dict(uid='b'), source=source))
        self.assertEqual(operations.rows(d, [], 'p')[0]['status'], 'blocked')
        d['events'].append(event(7, 'creation.continued', dict(uid='b'), source=source))
        self.assertEqual(operations.rows(d, [], 'p')[0]['status'], 'running')

    def test_latest_thread_and_quota_signal(self):
        d = data()
        later = job(rid='second', thread_id=NEXT, turn_id='two', status='failed',
                    progress='宿主报告已达使用上限。未自动重发。', updated_at='2026-01-02T00:00:00Z')
        r = operations.rows(d, [job(thread_id=NEXT), later], 'p')[0]
        self.assertEqual(len(r['agents']), 1)
        self.assertEqual(r['agents'][0]['status'], 'failed')
        self.assertIn('quota', [a['kind'] for a in r['alerts']])


if __name__ == '__main__':
    unittest.main()
