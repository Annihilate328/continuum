"""Native decisions and closure in fresh, offline ledgers."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from verify_live import LIVE as LIVE
import dialogue
import native_team
import observer
import store


class Team(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(TemporaryDirectory())
        self.project = Path(self.tmp).resolve()
        self.db = self.project / 'ledger/control.db'
        self.owner = str(uuid4())
        self.enterContext(patch.dict('os.environ', CODEX_THREAD_ID=self.owner))
        self.enterContext(patch.object(dialogue, 'DB', self.db))
        self.enterContext(patch.object(dialogue.ws, 'directory', self.directory))

    @staticmethod
    def directory(path, *, create=False):
        if create:
            path.mkdir(exist_ok=True)
        return path

    def create(self, profile=None, request_id=None):
        extra = dict(profile=profile, reason=profile) if profile else {}
        return dialogue.record_native(str(self.project), None, dict(action='task.create', goal=self.owner, **extra),
                                      request_id=request_id or str(uuid4()))

    def emit(self, action, **kw):
        return dialogue.record_native(str(self.project), self.tid, dict(action=action, **kw))

    def start(self, role, thread=None, **kw):
        part = dict(assignment_id=str(uuid4()), thread_id=thread or str(uuid4()))
        result = self.emit('agent.start', **part, role=role, title=role, **kw)
        self.assertEqual(result['status'], 'active')
        return dict(part, expected_version=result['version'])

    def finish(self, part, basis='v1', status='accepted'):
        return self.emit('agent.finish', **part, status=status, report=self.owner,
                         evidence=self.owner, basis=basis)['team']

    def close(self, basis='v1', version=2):
        return self.emit('task.transition', status='completed', expected_version=version,
                         evidence=self.owner, basis=basis)

    def test_elevate_simple_task_after_delegation(self):
        self.tid = self.create('simple')['task']
        self.assertTrue(self.finish(self.start('work','/root/w'))['needs_check'])
        self.assertRaises(store.StoreError, self.start, 'test')
        self.assertRaises(store.StoreError, self.close)
        self.emit('task.extend', expected_version=2, profile='development', reason=self.owner)
        self.finish(self.start('test','/root/test'))
        self.assertEqual(self.close()['status'], 'completed')

    def test_shared_controller_has_no_whole_task_measurement(self):
        import native_usage, operations
        record = self.create('simple')
        self.tid = record['task']
        self.close()
        self.create('simple')
        with patch.object(native_usage.watch, 'state_file', side_effect=AssertionError('shared controller')):
            result = native_usage.collect(self.db,record['project'],self.tid,confirmed_owner=self.owner)
        self.assertFalse(result['complete'])
        rows = operations.rows(store.snapshot(self.db),[],record['project'])
        self.assertTrue(all(r['analysis']['shared'] and r['analysis']['eligible'] for r in rows))

    def test_project_tab_excludes_cross_project_reuse(self):
        record = self.create('simple')
        pid = record['project']
        self.tid = record['task']
        self.close()
        other = self.project/'other'
        other.mkdir()
        dialogue.record_native(str(other), None, dict(action='task.create', goal='hidden', profile='simple',
                               reason='hidden'), request_id=str(uuid4()))
        tab = observer.read(self.db, pid, agents=True)
        full = observer.operations_view(self.db)
        for view in (tab, full):
            row, = next(p for p in view['projects'] if p['id']==pid)['ops']
            self.assertTrue(row['analysis']['shared'] and row['analysis']['eligible'])
            self.assertFalse(row['analysis']['complete'])
        self.assertNotIn('hidden', str(tab))

    def test_separation(self):
        self.tid = self.create('sensitive')['task']
        self.assertRaises(store.StoreError, self.start, 'test', self.owner.upper())
        self.assertRaises(store.StoreError, self.start, 'test', write_paths=['file'])
        self.assertRaises(store.StoreError, self.close)
        tester = self.start('test')
        self.assertRaises(store.StoreError, self.finish, dict(tester, thread_id=str(uuid4())))
        self.assertRaises(store.StoreError, self.finish, tester, '')
        self.assertEqual(self.finish(tester)['missing'], ['security'])
        self.assertRaises(store.StoreError, self.start, 'security', tester['thread_id'])
        self.assertRaises(store.StoreError, self.close)
        self.assertEqual(self.finish(self.start('security'), 'v2')['missing'], ['test'])
        self.assertRaises(store.StoreError, self.close, 'v2')
        self.finish(self.start('test'), 'v2')
        self.assertRaises(store.StoreError, self.close)
        self.assertEqual(self.close('v2')['status'], 'completed')

    def test_no_premature_or_cancelled_advice(self):
        receipt = self.create('research')
        self.assertIn('回收并固定版本', receipt['next'])
        self.tid = receipt['task']
        early = self.finish(self.start('review'))
        self.assertIn('缺失的上游', early['profile']['hint'])
        stopped = self.emit('task.transition', status='cancelled', expected_version=2, evidence=self.owner)
        self.assertEqual(stopped['team']['profile']['hint'], '')

    def test_provisional_check(self):
        self.tid = self.create('research')['task']
        upstream = self.start('research')
        early = self.start('review')
        waiting = self.finish(early)
        self.assertIn('先回收', waiting['profile']['hint'])
        self.assertEqual(waiting['profile']['registered_us']['measured'], 1)
        changed = self.finish(upstream)
        self.assertEqual(changed['profile']['before_cutoff'], [early['assignment_id']])
        self.assertIn('必要缺口', changed['profile']['hint'])
        self.assertRaises(store.StoreError, self.close)
        done = self.finish(self.start('review'))
        self.assertEqual(done['profile']['hint'], '')
        self.assertTrue(done['ready'])

    def test_brief_after_rejection(self):
        task = self.create('development')
        self.tid = task['task']
        work, check = self.start('work'), self.start('test')
        self.finish(check)
        self.emit('agent.plan', assignment_id='pending', capabilities=dict(
            models={}, parent=None, allow_model=False, allow_effort=False))
        self.emit('task.transition', expected_version=2, status='paused', evidence='待核')
        store.apply(self.db, dict(action='event.record', project_id=task['project'],
                                  kind='control.global', source='local', evidence=dict(paused=True)))
        request = dict(action='agent.finish', **work, status='rejected', basis='v2', report='差异', evidence='退回')
        with patch.object(native_team.work_profile, 'registrations', side_effect=AssertionError):
            self.assertRaises(store.StoreError, dialogue.record_native, str(self.project), self.tid,
                              dict(request, evidence=''), brief=True)
            reply = dialogue.record_native(str(self.project), self.tid, request, brief=True)
        team = reply['team']
        self.assertEqual((reply['task_version'], reply['version'], reply['status']), (3, 4, 'rejected'))
        self.assertTrue(team['paused'] and team['pending'] and not team['ready'])
        self.assertEqual(team['profile'], dict(before_cutoff=[check['assignment_id']]))
        self.assertEqual(team['unresolved'], [work['assignment_id']])
        self.assertEqual(team['awaiting'], ['pending'])
        full = dialogue.connection(str(self.project))['tasks'][0]['team']
        for key in ('missing','pending','basis','needs_check','restriction','rejections','unresolved','ready'):
            self.assertEqual(team[key], full[key])
        self.assertEqual(full['profile']['registered_us']['measured'], 2)

    def test_research(self):
        self.tid = self.create('research')['task']
        early = self.start('review')
        contributor = self.start('research')
        self.finish(contributor)
        self.assertEqual(self.finish(early)['missing'], ['review'])
        self.assertRaises(store.StoreError, self.start, 'review', contributor['thread_id'])
        self.finish(self.start('review'), status='rejected')
        self.assertRaises(store.StoreError, self.close)
        self.assertTrue(self.finish(self.start('review'))['ready'])
        self.finish(self.start('work'))
        self.assertRaises(store.StoreError, self.close)
        self.finish(self.start('review'), 'v2')
        self.assertEqual(self.close('v2')['status'], 'completed')

    def test_simple_and_expansion(self):
        self.tid = self.create('simple')['task']
        self.assertEqual(self.close()['status'], 'completed')
        self.tid = self.create('simple')['task']
        result = self.emit('task.extend', expected_version=2, profile='development', reason=self.owner)
        self.assertEqual(result['team']['missing'], ['test'])
        self.assertRaises(store.StoreError, self.emit, 'task.extend', expected_version=2,
                          profile='simple', reason=self.owner)
        self.assertRaises(store.StoreError, self.close)
        self.finish(self.start('test', '/root/tester'))
        self.assertEqual(self.close()['status'], 'completed')

    def test_pause_and_direct_closure(self):
        self.tid = self.create()['task']
        for status in ('completed', ' completed '):
            self.assertRaises(store.StoreError, store.apply, self.db, dict(
                action='task.transition', source='local', project_id=store.snapshot(self.db)['projects'][0]['id'],
                task_id=self.tid, expected_version=2, status=status, evidence=self.owner))
        team = self.emit('task.transition', expected_version=2, status='paused', evidence=self.owner)['team']
        self.assertEqual(team['restriction'], self.owner)
        self.assertRaises(store.StoreError, self.start, 'review')
        self.assertRaises(store.StoreError, self.close, 'v1', 3)
        self.emit('task.transition', expected_version=3, status='running', evidence=self.owner)
        self.finish(self.start('review'))
        self.assertEqual(self.close('v1', 4)['status'], 'completed')

    def test_normalized_ids_and_owner(self):
        row = self.create('development')
        self.tid = row['task']
        cmd = dict(action='task.transition', source=native_team.SOURCE, project_id=row['project'],
                   task_id=self.tid, expected_version=2, status='completed',
                   evidence=dict(report=self.owner, basis='v1'))
        for key in ('task_id','project_id'):
            self.assertRaises(store.StoreError, store.apply, self.db, dict(cmd, **{key:' '+cmd[key]}))
        child = uuid4()
        part = dict(assignment_id=str(uuid4()), thread_id=child.hex)
        self.emit('assignment.create', **part, title='work', write_paths=['file'], model=None, reasoning=None)
        for i, status in enumerate(('active','returned','accepted'), 1):
            self.emit('assignment.transition', **part, status=status, expected_version=i, evidence=self.owner)
        snapshot = observer.read(self.db, row['project'], self.tid)['detail']['team']
        self.assertEqual(snapshot['agents'][0]['report'], self.owner)
        self.assertEqual(snapshot['missing'], ['test'])
        self.assertRaises(store.StoreError, self.start, 'test', str(child))
        self.finish(self.start('test'))
        with patch.dict('os.environ', CODEX_THREAD_ID=str(uuid4())):
            self.assertRaises(store.StoreError, store.apply, self.db, cmd)
        self.assertEqual(self.close()['status'], 'completed')

    def test_global_pause(self):
        rid = str(uuid4())
        row = self.create('development', rid)
        self.tid = row['task']
        store.apply(self.db, dict(action='event.record', project_id=row['project'],
                                  kind='control.global', source='local', evidence=dict(paused=True)))
        self.assertRaises(store.StoreError, dialogue.record_native, str(self.project), None,
                          dict(action='task.create', goal=self.owner))
        self.assertRaises(store.StoreError, self.create, 'development')
        self.assertRaises(store.StoreError, self.start, 'test')
        self.assertTrue(self.create('development', rid)['reused'])

    def test_view(self):
        row = self.create('research')
        self.tid = row['task']
        def view():
            return observer.read(self.db, row['project'], self.tid)
        def team():
            return view()['detail']['team']
        self.assertEqual(team()['planned'], ['分项研究','独立验收'])
        self.assertEqual(team()['agents'], [])
        part = self.start('research')
        self.assertEqual(view()['tasks'][0]['running'], 0)
        self.assertIn('登记执行中', view()['tasks'][0]['working'])
        text = self.owner * 14
        self.emit('agent.finish', **part, status='accepted', basis='v1', report=text, evidence=text+'!')
        self.assertEqual(team()['agents'][0]['report'], text)
        self.assertEqual(team()['agents'][0]['decision'], text+'!')
        self.assertEqual(team()['gaps'], ['独立验收'])
        self.finish(self.start('review'),status='rejected')
        self.assertEqual(team()['rejections'], 1)
        self.emit('task.transition', expected_version=2, status='paused', evidence=text+'?')
        self.assertEqual(team()['restriction'], text+'?')
        self.assertFalse(view()['detail']['jobs'])

    def test_legacy(self):
        receipt = self.create()
        self.tid = receipt['task']
        from contextlib import closing
        import json
        with closing(store._connect(self.db)) as db:
            db.execute("UPDATE events SET evidence=? WHERE kind='dialogue.native'", (json.dumps(dict(owner=self.owner)),))
        self.assertEqual(self.emit('task.transition', expected_version=2, status='completed',
                                   evidence=self.owner)['status'], 'completed')

    def test_profiles(self):
        cases = dict(simple=[], research=['research','review'], analysis=['analysis','review'],
                     development=['test'], sensitive=['test','security'], decision=['analysis','review'],
                     diagnosis=['diagnosis','review'], complex=['review'])
        for key, expected in cases.items():
            receipt = self.create(key)
            self.assertEqual(receipt['plan']['required'], expected)
            self.assertTrue(receipt['next'])
        self.assertEqual(self.create()['plan']['required'], ['review'])
        self.assertFalse(any(t['assignments'] for t in store.snapshot(self.db)['tasks']))

    def test_retry(self):
        rid = str(uuid4())
        row = self.create('sensitive', rid)
        prior = self.create('sensitive', rid)
        self.assertNotEqual(row['next'], prior['next'])
        self.assertEqual(prior, dict(row, reused=True, next=prior['next']))
        self.assertRaises(store.StoreError, self.create, 'simple', rid)
        self.assertRaises(store.StoreError, self.create, 'invalid')
        self.assertEqual(len(store.snapshot(self.db)['tasks']), 1)


if __name__ == '__main__':
    unittest.main()
