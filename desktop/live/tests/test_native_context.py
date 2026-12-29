"""Only synthetic context metadata, projects and temporary Codex homes."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import agent_models
import native_context as context
import store

STAMP = '2024-01-01T00:00:00Z'


def event(kind, **values):
    return dict(timestamp=STAMP, type='event_msg', payload=dict(type=kind, **values))


def count(used, window=1000):
    return event('token_count', info=dict(last_token_usage=dict(total_tokens=used),
                                          model_context_window=window,
                                          total_token_usage=dict(total_tokens=900000)))


class ContextTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, CODEX_HOME=str(self.home)))
        self.db = self.home / 'control.db'
        self.state = self.home / 'state_5.sqlite'
        self.owner = str(uuid4())
        self.file = (self.home / 'sessions/2024/01/01' /
                     f'rollout-2024-01-01T00-00-00-{self.owner}.jsonl')
        self.file.parent.mkdir(parents=True)
        for pid in ('one', 'two'):
            (self.home / pid).mkdir()
            store.apply(self.db, dict(action='project.create', project_id=pid, name=pid,
                                      root=str(self.home / pid), source='test'))
        with closing(sqlite3.connect(self.state)) as db, db:
            db.executescript('''CREATE TABLE threads(id TEXT PRIMARY KEY,cwd,agent_path,archived,rollout_path);
                                CREATE TABLE thread_spawn_edges(parent_thread_id,child_thread_id);''')
            db.execute('INSERT INTO threads VALUES (?,?,NULL,0,?)',
                       (self.owner, str(self.home / 'one'), str(self.file)))
        self.addCleanup(context._reading.cache_clear)

    def write(self, *rows, mode='wb'):
        with self.file.open(mode) as stream:
            for row in rows:
                stream.write(json.dumps(row).encode() + b'\r\n')

    def setting(self, mode, warn=70, at=90, project='one'):
        store.apply(self.db, dict(action='event.record', project_id=project, kind=agent_models.CONTEXT,
                                  source=agent_models.SOURCE, evidence={'context': dict(mode=mode, warn=warn, at=at)}))

    def read(self):
        return context.sample(self.db, 'one', self.owner)

    def test_ordinal_envelope_and_compaction(self):
        self.write(dict(timestamp=STAMP,ordinal=1200,**{k:v for k,v in count(835).items() if k!='timestamp'}))
        self.assertEqual(self.read()['stage'],'checkpoint')
        self.write(dict(timestamp=STAMP,ordinal=1201,type='compacted',payload={}),mode='ab')
        self.assertEqual(self.read()['action'],'unavailable')

    def test_default_advisory_only_and_threshold_boundaries(self):
        before = self.db.read_bytes(), self.state.read_bytes()
        for used, action in ((0,'ok'), (799,'ok'), (800,'ok'), (899,'ok'), (900,'warn'), (949,'warn'), (950,'critical'), (1000,'critical')):
            with self.subTest(used=used):
                self.write(count(used), mode='ab')
                raw = self.file.read_bytes()
                data = self.read()
                self.assertEqual(data['action'], action)
                self.assertEqual((data['used'], data['window'], data['percent'], data['at']),
                                 (used, 1000, used / 10, STAMP))
                self.assertEqual((data['threshold'], data['criticalThreshold']), (90, 95))
                self.assertEqual(raw, self.file.read_bytes())
                if action == 'critical':
                    self.assertIn('更换主控', data['message'])
        self.assertEqual(before, (self.db.read_bytes(), self.state.read_bytes()))

    def test_preferences_are_project_scoped_and_explicit_off_prevents_access(self):
        self.write(count(850))
        self.setting('off', project='two')
        self.assertEqual(self.read()['action'], 'ok')
        self.setting('auto')
        self.assertEqual(self.read()['action'], 'warn')
        self.setting('ask', 50, 60)
        self.assertEqual(self.read()['action'], 'critical')
        self.setting('off')
        with patch.object(context, '_locate', side_effect=AssertionError('disabled')):
            self.assertEqual(self.read()['action'], 'off')
        self.setting('notice', 88, 88)
        self.assertEqual(self.read()['action'], 'ok')
        self.setting('auto', 99, 50)
        with patch.object(context, '_locate', side_effect=AssertionError('invalid')):
            self.assertEqual(self.read()['action'], 'unavailable')

    def test_wrong_project_thread_and_path_rejected_before_open(self):
        self.write(count(600))
        with patch.object(Path, 'open', side_effect=AssertionError('unrelated thread opened')):
            self.assertEqual(context.sample(self.db, 'two', self.owner)['action'], 'unavailable')
            self.assertEqual(context.sample(self.db, 'one', str(uuid4()))['action'], 'unavailable')
            self.assertEqual(context.sample(self.db, 'one', '../other')['action'], 'unavailable')
            with closing(sqlite3.connect(self.state, isolation_level=None)) as db:
                db.execute('UPDATE threads SET archived=1')
                self.assertEqual(self.read()['action'], 'unavailable')
                db.execute('UPDATE threads SET archived=0,agent_path=?', ('/root/worker',))
                self.assertEqual(self.read()['action'], 'unavailable')
                db.execute('UPDATE threads SET agent_path=NULL')
                db.execute('INSERT INTO thread_spawn_edges VALUES (?,?)', (str(uuid4()), self.owner))
                self.assertEqual(self.read()['action'], 'unavailable')
                db.execute('DELETE FROM thread_spawn_edges')
                for name in (str(self.file).replace(self.owner,str(uuid4())), str(self.home/self.file.name),
                             str(self.file.parent/'..'/'01'/self.file.name)):
                    db.execute('UPDATE threads SET rollout_path=?', (name,))
                    self.assertEqual(self.read()['action'], 'unavailable')

    def test_new_turn_compaction_rollback_and_no_reading(self):
        self.assertEqual(self.read()['action'], 'unavailable')
        for boundary in (event('context_compacted'), event('thread_rolled_back'), event('task_started'),
                         event('turn_started'), dict(type='compacted'), dict(type='compacted', payload={'message':'DO_NOT_PARSE'})):
            self.write(count(999), boundary)
            self.assertIsNone(self.read()['used'])
            self.write(count(20), mode='ab')
            self.assertEqual(self.read()['used'], 20)

    def test_no_body_or_nested_spoof_is_decoded(self):
        self.write(dict(type='event_msg', timestamp=STAMP, payload=count(270)['payload']),
                   event('agent_message', text='SECRET-TEXT', nested=count(900)),
                   dict(type='response_item', payload=count(900)['payload']))
        with self.file.open('ab') as f:
            f.write(b'{"type":"response_item","payload":{"text":"\xff"}}\n')
        original = json.loads

        def guard(value, **kwargs):
            self.assertNotIn('SECRET-TEXT', value)
            return original(value, **kwargs)

        with patch.object(json, 'loads', side_effect=guard):
            data = self.read()
        self.assertEqual(data['used'], 270)
        self.assertNotIn('SECRET-TEXT', json.dumps(data))
        self.assertNotIn(str(self.home), str(data))

    def test_new_project_default_does_not_save_fixed_thresholds(self):
        import local_folder
        root = self.home/'new'
        root.mkdir()
        initial = dict(models=agent_models.contract.DEFAULTS,repair=None)
        request = dict(action='add',root=str(root),name='new',initial=initial)
        with patch.object(local_folder,'folder',return_value=str(root)):
            with self.assertRaises(ValueError):
                local_folder.register(self.db,dict(request,initial=dict(initial,context=None)))
            added = local_folder.register(self.db,request)
        self.assertFalse(added.get('existing'))
        self.assertIsNone(context._policy(self.db,added['project']))

    def test_growth_changes_advice_and_expires_without_persisting(self):
        now = context.datetime.now(context.timezone.utc).replace(microsecond=0)
        def point(sec,used,window=1000):
            return dict(count(used,window),timestamp=(now-context.timedelta(seconds=sec)).isoformat())
        def measured(*rows, since=1, nodes=()):
            self.write(*rows)
            return context.sample(self.db,'one',self.owner,since=since,nodes=nodes)
        slow = measured(point(60,859),point(0,860))
        self.assertEqual((slow['stage'],slow['growthPerMinute']),('checkpoint',1))
        fast = measured(point(60,800),point(0,860))
        self.assertEqual((fast['stage'],fast['growthPerMinute']),('prepare',60))
        self.assertEqual((fast['threshold'],fast['criticalThreshold']),(85,90))
        self.assertEqual(measured(point(60,840),point(0,920))['stage'],'switch')
        for older in (point(60,900),point(60,300,900),point(181,800),point(0,800),point(5,800)):
            self.assertIsNone(measured(older,point(0,860))['growthPerMinute'])
        for boundary in (event('context_compacted'),event('thread_rolled_back'),event('turn_started')):
            data = measured(point(60,680),boundary,point(0,860))
            self.assertEqual((data['growthPerMinute'],data['used']),(None,860))
        self.assertIsNone(measured(point(260,700),point(200,860))['growthPerMinute'])
        self.assertIsNone(measured(point(60,800),point(0,860),since=int(now.timestamp()*1000)-1000)['growthPerMinute'])
        self.assertNotIn('growthPerMinute',json.dumps(store.snapshot(self.db)))

    def test_dynamic_pressure_and_closure_boundaries(self):
        def advice(used,ready=0,remaining=0,pending=0,agents=0,rate=None,tasks=1):
            work = dict(tasks=tasks,ready=ready,remaining=remaining,pending=pending)
            return context._advice(used,1000,rate,work,agents)['stage']
        self.assertEqual(advice(799,remaining=3,agents=3,rate=100),'normal')
        self.assertEqual(advice(840,agents=3),'checkpoint')
        self.assertEqual(advice(850,remaining=1,pending=1,agents=1),'checkpoint')
        self.assertEqual(advice(850,remaining=2),'prepare')
        self.assertEqual(advice(850,tasks=2),'prepare')
        self.assertEqual(advice(850,pending=2),'prepare')
        self.assertEqual(advice(850,agents=2),'prepare')
        self.assertEqual(advice(900,agents=2),'switch')
        self.assertEqual(advice(900,ready=1,rate=100),'prepare')
        self.assertEqual(advice(870,ready=1,rate=100),'checkpoint')
        self.assertEqual(advice(950,ready=1),'urgent')
        self.write(count(860))
        def node(status,kind='agent'):
            return dict(kind=kind,status=status)
        nodes=[node('observed','lead'),node('finished'),node('observed'),node('executing')]
        result=context.sample(self.db,'one',self.owner,nodes=nodes)
        self.assertEqual((result['activeAgents'],result['action']),(2,'warn'))
        self.assertIsNone(result['workload'])
        self.setting('notice',warn=90,at=95)
        with patch.object(context.native_team,'workload',side_effect=AssertionError('fixed')):
            result=context.sample(self.db,'one',self.owner,nodes=nodes)
        self.assertEqual((result['action'],result['policy']),('ok','fixed'))

    def test_errors_never_report_stale_counts_or_estimates(self):
        for bad in (count(True), count(-1), count(1001), count(1,0), count(1,True), count(1,'400'),
                    count(1,10**18), event('token_count', info=None), dict(count(2), timestamp='bad'),
                    dict(count(2), timestamp='2099-01-01T00:00:00Z')):
            self.write(count(800), bad)
            self.assertEqual(self.read()['action'], 'unavailable')
        self.write(count(500))
        with self.file.open('ab') as stream:
            stream.write(b'{"timestamp":"2024-01-01T00:00:00Z"')
        self.assertIsNone(self.read()['percent'])
        self.write(count(500), event('agent_message', text='x' * context.meter._LIMIT))
        self.assertIsNone(self.read()['used'])

    def test_same_project_multiple_leads_keep_separate_readings(self):
        self.write(count(180))
        other = str(uuid4())
        path = self.file.with_name(self.file.name.replace(self.owner, other))
        path.write_bytes(json.dumps(count(920)).encode() + b'\n')
        with closing(sqlite3.connect(self.state)) as db, db:
            db.execute("INSERT INTO threads VALUES (?,?,'/root',0,?)",
                       (other, str(self.home / 'one'), str(path)))
        with ThreadPoolExecutor(max_workers=2) as pool:
            readings = list(pool.map(lambda lead: context.sample(self.db, 'one', lead),
                                     (self.owner, other, self.owner, other)))
        self.assertEqual([r['used'] for r in readings], [180, 920, 180, 920])

    def test_idle_cache_and_concurrent_reads_refresh_on_change(self):
        self.write(count(50))
        with patch.object(context.meter, '_tail', wraps=context.meter._tail) as tail:
            self.assertEqual(self.read()['used'], 50)
            with ThreadPoolExecutor(max_workers=3) as pool:
                self.assertEqual([r['used'] for r in pool.map(lambda _: self.read(), range(6))], [50] * 6)
            self.assertEqual(tail.call_count, 1)
            self.write(count(999), mode='ab')
            self.assertEqual(self.read()['used'], 999)
            self.assertEqual(tail.call_count, 2)


if __name__ == '__main__':
    unittest.main()
