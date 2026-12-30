"""Isolated projection checks. Run: python tests/verify_operations.py"""
from copy import deepcopy
from pathlib import Path
import sys
import sqlite3
from unittest.mock import patch
import unittest
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import native_team
import operations
import oversight
import store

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
    def test_refresh_scopes_readings_but_checks_owners_and_pause_across_projects(self):
        import observer
        d = data()
        d['projects'] = [dict(id=p, status='active', created_at=A) for p in ('p', 'q')]
        d['tasks'].append(task('q', 'root'))
        d['events'] = [event(1, 'dialogue.native', dict(owner=OWNER)),
                       event(2, 'dialogue.native', dict(owner=OWNER), pid='q'),
                       event(3, 'dialogue.context', dict(used=5, window=10, ticket='hidden')),
                       event(4, 'dialogue.context', dict(used=9, window=10), pid='q'),
                       event(5, 'control.global', dict(paused=True), tid=None, pid='q')]
        with patch.object(observer, 'snapshot', side_effect=lambda *a, **kw: (deepcopy(d), [])):
            view = observer.operations_view(Path('fixture.db'))
            home = observer.read(Path('fixture.db'), home=True)
        rows = [p['ops'][0] for p in view['projects']]
        self.assertTrue(view['paused'] and home['paused'] and all(r['analysis']['shared'] for r in rows))
        self.assertEqual([r['monitoring']['lastReading']['used'] for r in rows], [5, 9])
        self.assertNotIn('hidden', str(view))

    def test_same_task_different_steps_and_pending_retry(self):
        d = data()
        d['flows'] = [dict(project_id='p', task_id='root', nodes={
            'plan': dict(task_id='root', jobs=['r'], model='requested'),
            'review': dict(task_id='root', depends=['plan'], jobs=['old', 'retry'], model='next')})]
        d['queue'] = [dict(project_id='p', task_id='root', request_id='retry', state='waiting')]
        row = operations.rows(d, [job(thread_id=OWNER),job(rid='old', thread_id=LAST)], 'p')[0]
        a,b = row['agents']
        self.assertEqual((a['roleLabel'],b['roleLabel']),('规划','独立验收'))
        self.assertNotEqual(a['nodeKey'],b['nodeKey'])
        self.assertEqual(b['edges'],[a['nodeKey']])
        self.assertEqual((b['status'],b['model'],b['thread'],b['requested']),('queued',None,None,'next'))
        self.assertEqual(a['model'],'actual')

    def test_owner_receipt_scope_and_file_role(self):
        d = data()
        source = '原对话 · 文件协作'
        d['events'] = [
            event(1,'dialogue.opened',dict(owner=NEXT,host={'model':'different'}),source=source),
            event(2,'dialogue.accepted',dict(owner=OWNER),source=source),
            event(3,'creation.start',dict(owner=OWNER,uid='a',host={'model':'current'}),source=source),
            event(4,'creation.start',dict(owner=OWNER,uid='b',host={'model':'foreign'}),pid='else',source=source)]
        r = operations.rows(d,[job(rid='create-a-test',thread_id=NEXT)],'p')[0]
        self.assertEqual((r['ownerModel'],r['collaboration']),('current','文件协作'))
        self.assertEqual(r['agents'][0]['roleLabel'],'测试')
        d['events'].append(event(5,'dialogue.accepted',dict(owner=LAST),source=source))
        self.assertIsNone(operations.rows(d,[],'p')[0]['ownerModel'])

    def test_session_labels_separate_from_model_receipts(self):
        import observer
        d = data()
        d['events'] = [event(1,'dialogue.native',dict(owner=OWNER,plan=native_team.decide(
            dict(profile='analysis',reason='指标核实'))))]
        row=operations.rows(d,[],'p')[0]
        self.assertEqual(row['profileLabel'],'数据分析')
        item=dict(id='p',ops=[row])
        observer._attach_session_models(item,{('other','root','',OWNER,A):'foreign'})
        self.assertIsNone(row['ownerSessionModel'])
        observer._attach_session_models(item,{('p','root','',OWNER,A):'hint'})
        self.assertEqual(row['ownerSessionModel'],'hint')
        self.assertIsNone(row['ownerModel'])
        self.assertIsNone(operations._model('not a model'))

    def test_reused_thread_does_not_misattribute_model(self):
        d = data()
        d['tasks'][0]['assignments'] = [dict(id=k,thread_id=NEXT,status='accepted') for k in ('a','b')]
        row = operations.rows(d,[job(thread_id=NEXT)],'p')[0]
        first,second,turn = row['agents']
        self.assertEqual([first['model'],second['model']],[None,None])
        self.assertEqual((turn['role'],turn['model']),('turn','actual'))

    def test_earlier_turn_is_not_a_receipt_for_a_later_assignment(self):
        d = data()
        d['tasks'][0]['assignments'] = [dict(id='a',thread_id=NEXT,status='accepted',
            created_at='2026-01-02T00:00:00Z',model='declared')]
        assignment,turn = operations.rows(d,[job(thread_id=NEXT)],'p')[0]['agents']
        self.assertEqual((assignment['model'],assignment['requested']),(None,'declared'))
        self.assertEqual((turn['thread'],turn['role'],turn['model']),(NEXT,'turn','actual'))

    def test_session_hints_ignore_conflicts(self):
        import json
        import observer
        entry = dict(project='p',task='t',assignment='a',thread=NEXT,created=A,model='first')
        items = [entry,dict(entry,model='second'),entry,dict(entry,assignment='b'),dict(entry,assignment='b')]
        path = observer.ws.DATA/'live/control.db'
        with patch.object(observer.ws,'directory',return_value=path.parent), \
             patch.object(observer.ws,'read',return_value=json.dumps(items)):
            self.assertEqual(observer._session_models(path),{('p','t','b',NEXT,A):'first'})

    def test_empty_and_project_isolation(self):
        d = data()
        d['tasks'].append(task('other', 'root'))
        d['events'] = [event(1, 'dialogue.native', {'owner': NEXT}, pid='other')]
        result = operations.rows(d, [job(pid='other')], 'p')
        self.assertEqual(len(result), 1)
        self.assertIsNone(result[0]['owner'])
        self.assertNotIn('usage', result[0])
        self.assertEqual(operations.rows(d, [], 'missing'), [])
        self.assertEqual(operations.rows(d, [], None), [])

    def test_flow_dependencies_without_usage(self):
        d = data()
        d['tasks'].extend([task('p', 'a'), task('p', 'b')])
        d['flows'] = [dict(project_id='p', task_id='root', nodes={
            'first': dict(task_id='a', title='制作', depends=[], jobs=['r'], model='requested'),
            'second': dict(task_id='b', title='测试', depends=['first'], jobs=[], model='requested')})]
        r = operations.rows(d, [job(tid='a')], 'p')
        self.assertEqual(len(r), 1)
        self.assertEqual(r[0]['agents'][1]['depends'], ['a'])
        self.assertNotIn('usage',r[0])
        self.assertEqual(r[0]['started'], '2026-01-01T00:00:00Z')

    def test_ambiguous_turn_and_superseded_review(self):
        d = data()
        d['tasks'].append(task('p', 'second'))
        r = operations.rows(d, [job(), job(rid='other', tid='second')], 'p')
        self.assertTrue(all('usage' not in t for t in r))
        d['events'] = [event(1, 'job.finding', dict(job='r', status='blocked')),
                       event(2, 'creation.superseded', dict(uid='a', next_uid='b'))]
        r = operations.rows(d, [job()], 'p')
        self.assertFalse(any(a['kind']=='review' for t in r for a in t['alerts']))

    def test_running_period_is_separate_from_task_age(self):
        d = data()
        d['events'] = [dict(event(1, 'task.transition', {}), status='running',
                            recorded_at='2026-01-03T00:00:00Z')]
        row = operations.rows(d, [], 'p')[0]
        self.assertEqual(row['status'], 'registered')
        self.assertIsNone(row['runningSince'])
        self.assertEqual(row['registeredSince'], '2026-01-03T00:00:00Z')
        self.assertNotEqual(row['registeredSince'], row['started'])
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
        self.assertEqual(row['profileLabel'],'功能开发')
        self.assertEqual(row['agents'][1]['roleLabel'],'独立测试')
        self.assertEqual(row['agents'][1]['collaboration'],'原生协作')
        self.assertEqual(row['agents'][1]['depends'], [])
        self.assertTrue(row['agents'][1]['inferred'])
        self.assertIsNone(row['agents'][0]['model'])
        self.assertEqual(row['agents'][0]['requested'], 'preferred')
        self.assertEqual({a['kind'] for a in row['alerts']}, {'execution', 'quota'})
        self.assertNotIn('private raw prompt', str(row))
        self.assertNotIn('secret', str(row))

    def test_conversation_tree_has_separate_delegation_dependency_and_retest(self):
        d = data()
        plan = native_team.decide(dict(required=[dict(role='结果核对',kind='check')], reason='独立检查'))
        d['events'] = [event(1,'dialogue.native',dict(owner=OWNER,origin=LAST,plan=plan))]
        def log(action, aid, payload, status):
            d['events'].append(dict(event(len(d['events'])+1,action,payload),
                                    assignment_id=aid,status=status))
        def start(aid, thread, role, kind, parent=None, depends=None, retry_of=None):
            d['tasks'][0]['assignments'].append(dict(id=aid,title=aid,thread_id=thread,model=None,
                status='accepted',version=4,write_paths=[],created_at=A,updated_at=B))
            log('assignment.create',aid,dict(role=role,kind=kind,owner=OWNER,parent=parent,
                depends=depends or [],retry_of=retry_of),'issued')
            log('assignment.transition',aid,'private notes','active')
        def finish(aid, outcome='accepted'):
            log('assignment.transition',aid,dict(basis='private basis',report='private report'),'returned')
            log('assignment.transition',aid,'private decision',outcome)
            next(a for a in d['tasks'][0]['assignments'] if a['id']==aid)['status']=outcome
        start('a','/root/a','协调','work')
        start('b','/root/a/b','资料整理','work','a')
        start('c','/root/a/b/c','复算','work','b')
        finish('c')
        finish('b')
        finish('a')
        start('d',NEXT,'结果核对','check',depends=['a','b'])
        finish('d','rejected')
        start('e',NEXT,'结果核对','check',depends=['a'],retry_of='d')
        finish('e')
        row, = operations.rows(d,[],'p')
        self.assertTrue(row['acceptance']['ready'])
        self.assertEqual(row['acceptance']['labels'],['结果核对'])
        self.assertEqual(row['profileLabel'],'自主分工')
        nodes={n['thread']:n for n in row['relations']['nodes']}
        self.assertEqual(len(nodes),6)
        for src, dst, kind in ((LAST,OWNER,'origin'), (OWNER,'/root/a','delegate'),
                               ('/root/a','/root/a/b','delegate'),('/root/a/b','/root/a/b/c','delegate'),
                               (OWNER,NEXT,'delegate')):
            self.assertEqual(nodes[dst]['parents'],[dict(id=nodes[src]['id'],kind=kind)])
        a,b,c,initial,retest=row['agents']
        self.assertEqual(b['parentKey'],a['nodeKey'])
        self.assertEqual(b['edges'],[])
        self.assertEqual(initial['edges'],[a['nodeKey'],b['nodeKey']])
        self.assertEqual(retest['retryOf'],initial['nodeKey'])
        self.assertEqual(nodes[NEXT]['rounds'],[initial['nodeKey'],retest['nodeKey']])
        self.assertEqual(nodes[NEXT]['id'],retest['dialogueKey'])
        events=row['relations']['events']
        self.assertEqual([e['kind'] for e in events[-6:]],['交回结果','退回','重新派发','开始执行','交回结果','验收通过'])
        self.assertNotIn('private',str(row))

    def test_missing_and_stale_relation_evidence_stays_unknown(self):
        d=data()
        plan=native_team.decide(dict(profile='development',reason='开发'))
        d['tasks'][0]['assignments']=[dict(id=k,thread_id=path,status='accepted',write_paths=[],version=4)
            for k,path in [('a','/root/a'),('b','/root/a/b'),('c','/root/a/b/c')]]
        d['events']=[event(1,'dialogue.native',dict(owner=OWNER,plan=plan)),
            dict(event(2,'assignment.create',dict(role='work')),assignment_id='a'),
            dict(event(3,'assignment.create',dict(role='work',owner=OWNER,parent='a',depends=['c'])),assignment_id='b'),
            dict(event(4,'assignment.create',dict(role='test',owner=NEXT,parent=None,retry_of='b')),assignment_id='c')]
        row,=operations.rows(d,[],'p')
        self.assertTrue(all(not n['parents'] for n in row['relations']['nodes']))
        self.assertTrue(all(n['inferred'] and not n['edges'] and not n['retryOf'] for n in row['agents']))
        self.assertNotIn('relations',operations.rows(data(),[],'p')[0])

    def test_path_reuse_after_handoff_and_frozen_controller(self):
        d=data()
        plan=native_team.decide(dict(profile='development',reason='开发'))
        d['tasks'][0]['assignments']=[dict(id=k,thread_id='/root/test',status='accepted',
                    write_paths=[],version=4) for k in ('a','b')]
        def register(num,aid,owner):
            return dict(event(num,'assignment.create',dict(role='test',owner=owner,parent=None)),
                        assignment_id=aid)
        d['events']=[event(1,'dialogue.native',dict(owner=OWNER,plan=plan)),
            register(2,'a',OWNER),event(3,'native.frozen',dict(owner=OWNER))]
        row,=operations.rows(d,[],'p')
        self.assertFalse(any(n['kind']=='lead' for n in row['relations']['nodes']))
        d['events'].extend([event(4,'native.accepted',dict(owner=NEXT,source=OWNER)),register(5,'b',NEXT)])
        row,=operations.rows(d,[],'p')
        current,previous,*agents=row['relations']['nodes']
        self.assertEqual((current['thread'],current['kind']),(NEXT,'lead'))
        self.assertEqual(current['parents'],[dict(id=previous['id'],kind='handoff')])
        self.assertEqual(len(agents),2)
        self.assertEqual([n['parents'][0]['id'] for n in agents],[previous['id'],current['id']])
        self.assertNotEqual(*[a['dialogueKey'] for a in row['agents']])

    def test_approval_receipt_and_quota(self):
        d = data()
        d['events'] = [event(1, 'approval.open', dict(agent='x', reason='确认')),
                       event(2, 'approval.receipt', dict(ref=1, decision='confirmed', reason='ok')),
                       event(3, 'control.policy', dict(cap=30, model=None, parallel=None))]
        row = operations.rows(d, [job()], 'p')[0]
        self.assertEqual([a['kind'] for a in row['alerts']], ['quota'])
        self.assertEqual(row['status'], 'registered')

    def test_context_restrictions_and_resolution(self):
        for reason, kind in [('permission', 'permission'), ('limit', 'quota'),
                             ('approval', 'approval'), ('changed', 'transfer')]:
            with self.subTest(reason=reason):
                d = data()
                d['events'] = [event(1, 'dialogue.native', dict(owner=OWNER)),
                               event(2, 'dialogue.context', dict(owner=OWNER, reason=reason,
                                                                used=8, window=10, detail='private ticket'))]
                row = operations.rows(d, [], 'p')[0]
                self.assertEqual([a['kind'] for a in row['alerts']], [kind])
                self.assertNotIn('private ticket', str(row))
                d['events'].extend([event(3, 'native.frozen', dict(owner=OWNER)),
                                    event(4, 'native.accepted', dict(owner=NEXT, source=OWNER))])
                row = operations.rows(d, [], 'p')[0]
                self.assertEqual(row['alerts'], [])
                self.assertEqual([t['percent'] for t in row['transfers']], [80, 80])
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
        self.assertNotIn('usage',r)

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
        self.assertEqual(r['status'], 'registered')
        d['events'].append(event(6, 'creation.partial', dict(uid='b'), source=source))
        self.assertEqual(operations.rows(d, [], 'p')[0]['status'], 'blocked')
        d['events'].append(event(7, 'creation.continued', dict(uid='b'), source=source))
        self.assertEqual(operations.rows(d, [], 'p')[0]['status'], 'registered')

    def test_repair_record_validates_identity_order_and_acceptance(self):
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.execute('CREATE TABLE jobs(request_id TEXT, project_id TEXT, task_id TEXT, '
                   'status TEXT, turn_id TEXT, result TEXT, created_at TEXT, updated_at TEXT)')
        db.executemany('INSERT INTO jobs VALUES (?,?,?,?,?,?,?,?)', [
            ('old', 'p', 'root', 'failed', 't1', None, A, A),
            ('repair', 'p', 'root', 'completed', 't2', 'result', '2026-01-02T00:00:00Z', B),
            ('other', 'p', 'elsewhere', 'completed', 't3', 'result', '2026-01-02T00:00:00Z', B)])
        events = [event(1, 'job.review', dict(job='repair', verdict='accepted')),
                  event(2, 'job.review', dict(job='other', verdict='accepted'))]
        def apply(path, command, validate):
            validate(db)
            return command
        def record(old, repair):
            return oversight.record(None, dict(project_id='p', task_id='root', kind='job.resolved',
                request_id=str(uuid4()), revision=0, evidence=dict(job=old, repair=repair, reason='核对修复')))
        with patch.object(oversight.store, 'read_events', return_value=events), \
             patch.object(oversight.store, 'apply', side_effect=apply):
            self.assertEqual(record('old', 'repair')['evidence']['repair'], 'repair')
            for old, repair in [('old', 'other'), ('repair', 'old'), ('old', 'old')]:
                with self.assertRaises(store.StoreError):
                    record(old, repair)
            db.execute("UPDATE jobs SET created_at=? WHERE request_id='repair'", (A,))
            with self.assertRaises(store.StoreError):
                record('old', 'repair')
            db.execute("UPDATE jobs SET created_at=? WHERE request_id='repair'", ('2026-01-02T00:00:00Z',))
            events.clear()
            with self.assertRaises(store.StoreError):
                record('old', 'repair')
            events.extend([event(1, 'job.review', dict(job='repair', verdict='accepted')),
                           event(2, 'job.resolved', dict(job='old', repair='repair'))])
            with self.assertRaises(store.StoreError):
                record('old', 'repair')

    def test_unrelated_accepted_turn_does_not_resolve_failure(self):
        d = data()
        failed = job(status='failed')
        later = job(rid='later', turn_id='later-turn', updated_at='2026-01-04T00:00:00Z')
        d['events'] = [event(1, 'job.review', dict(job='later', verdict='accepted'))]
        row = operations.rows(d, [failed, later], 'p')[0]
        self.assertIn('execution', [a['kind'] for a in row['alerts']])
        d['events'].append(event(2, 'job.resolved', dict(job='r', reason='核实修复')))
        row = operations.rows(d, [failed, later], 'p')[0]
        self.assertNotIn('execution', [a['kind'] for a in row['alerts']])

    def test_blocked_review_requires_its_own_resolution(self):
        d = data()
        d['events'] = [event(1, 'job.review', dict(job='r', verdict='blocked')),
                       event(2, 'job.review', dict(job='later', verdict='accepted'))]
        work = [job(), job(rid='later', turn_id='other', updated_at='2026-01-04T00:00:00Z')]
        self.assertIn('review', [a['kind'] for a in operations.rows(d, work, 'p')[0]['alerts']])
        d['events'].append(event(3, 'job.resolved', dict(job='r', reason='核实修复')))
        self.assertNotIn('review', [a['kind'] for a in operations.rows(d, work, 'p')[0]['alerts']])

    def test_registered_and_host_execution_are_distinct(self):
        d = data()
        row = operations.rows(d, [], 'p')[0]
        self.assertEqual(row['status'], 'registered')
        self.assertEqual(operations.rows(d, [job(status='running')], 'p')[0]['status'], 'executing')
        self.assertEqual(operations.rows(d, [job(status='unknown')], 'p')[0]['status'], 'unknown')
        self.assertEqual(operations.rows(d, [job(status='queued')], 'p')[0]['status'], 'queued')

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
