"""Offline control checks using only fresh temporary ledgers."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import oversight
import run_control
import store


class Control(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(TemporaryDirectory())
        self.path = Path(self.temp) / 'control.db'
        for pid in ('one', 'two'):
            store.apply(self.path, dict(action='project.create', project_id=pid,
                name=pid, root=str(Path(self.temp) / pid), source='test'))
        store.apply(self.path, dict(action='task.create', project_id='one',
            task_id='task', title='test', source='test'))
        store.apply(self.path, dict(action='task.transition', project_id='one',
            task_id='task', status='running', expected_version=1, source='test'))

    def command(self, action='pause', revision=0, **extra):
        return dict(action=action, project_id='one', revision=revision, reason='人工核对', **extra)

    def state(self):
        return run_control.state(store.snapshot(self.path))

    def gate(self):
        data = store.snapshot(self.path)
        return oversight.gate(data, [], [], dict(fresh=True, unlimited=True), 'one', 'task',
                              'gpt-6.2-sol', dict(project_id='one'), enqueue=True)

    def test_pause_resume_and_history(self):
        self.assertFalse(self.state()['paused'])
        paused = run_control.change(self.path, self.command())
        self.assertTrue(self.state()['paused'])
        self.assertEqual(self.gate(), '全局暂停新派发')
        self.assertEqual(store.snapshot(self.path)['tasks'][0]['status'], 'running')
        with self.assertRaises(store.StoreError) as error:
            run_control.change(self.path, self.command())
        self.assertEqual(error.exception.code, 'conflict')
        resumed = run_control.change(self.path, self.command('resume', paused['revision']))
        self.assertFalse(self.state()['paused'])
        self.assertEqual([h['paused'] for h in self.state()['history']], [True, False])
        self.assertEqual(self.state()['revision'], resumed['revision'])
        self.assertNotEqual(self.gate(), '全局暂停新派发')

    def test_reject_invalid_and_nonlocal(self):
        for cmd in (self.command('stop'), self.command(revision=True),
                    dict(self.command(), project_id='linked'), dict(self.command(), extra=1),
                    dict(self.command(), reason=' '), dict(self.command(), project_id='two\0'),
                    self.command('resume')):
            with self.subTest(cmd=cmd), self.assertRaises(store.StoreError):
                run_control.change(self.path, cmd)
        self.assertEqual(self.state()['history'], [])
        missing = Path(self.temp) / 'missing.db'
        with self.assertRaises(store.StoreError):
            run_control.change(missing, self.command())
        self.assertFalse(missing.exists())

    def test_concurrent_revision(self):
        def attempt(_):
            try:
                run_control.change(self.path, self.command())
                return 'ok'
            except store.StoreError as exc:
                return exc.code
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(list(pool.map(attempt, range(2))), ['ok', 'conflict'])
        self.assertEqual(len(self.state()['history']), 1)

    def project_command(self, action='pause'):
        p = next(p for p in store.snapshot(self.path)['projects'] if p['id']=='one')
        return self.command(action, p['version'], created_at=p['created_at'], global_revision=self.state()['revision'])

    def test_project_gate_and_inflight(self):
        scope = dict(project_id='one',task_id='task',assignment_id='A',source='test')
        issue = dict(scope,action='assignment.create',title='worker',write_paths=[])
        store.apply(self.path, issue)
        move = dict(scope,action='assignment.transition',evidence='accepted',thread_id='registered')
        store.apply(self.path,dict(move,status='active',expected_version=1))
        paused = run_control.change_project(self.path, self.project_command())
        self.assertEqual(paused['revision'], 2)
        self.assertFalse(self.state()['paused'])
        self.assertEqual(self.gate(),'项目暂停新派发')
        with self.assertRaises(store.StoreError):
            store.apply(self.path,dict(issue,assignment_id='B'))
        store.apply(self.path,dict(move,status='returned',expected_version=2))
        store.apply(self.path,dict(move,status='accepted',expected_version=3))
        store.apply(self.path,dict(action='task.create',source='test',project_id='two',task_id='task',title='other'))
        store.apply(self.path,dict(issue,project_id='two'))
        before = self.project_command('resume')
        held = run_control.change(self.path, self.command())
        self.assertEqual(self.gate(),'全局暂停新派发')
        for cmd in (before,self.project_command('resume')):
            with self.assertRaises(store.StoreError):
                run_control.change_project(self.path,cmd)
        run_control.change(self.path,self.command('resume',held['revision']))
        self.assertEqual(self.gate(),'项目暂停新派发')
        with self.assertRaises(store.StoreError):
            run_control.change_project(self.path,before)
        run_control.change_project(self.path,self.project_command('resume'))
        self.assertFalse(self.gate())
        data = store.snapshot(self.path)
        self.assertEqual([p['version'] for p in data['projects']], [3,1])
        log = run_control.project_state(data['events'],data['projects'][0])['history']
        self.assertEqual([h['paused'] for h in log],[True,False])
        self.assertEqual(run_control.project_state(data['events'],data['projects'][1])['history'],[])

    def test_project_concurrency_and_old_identity(self):
        cmd = self.project_command()
        for change in (dict(created_at='old'),dict(revision=True),dict(global_revision=False),dict(reason=' '),
                       dict(project_id='absent'),dict(action='stop'),dict(reason='x'*1201),dict(global_revision=2)):
            with self.assertRaises(store.StoreError):
                run_control.change_project(self.path,dict(cmd,**change))
        def attempt(_):
            try:
                run_control.change_project(self.path,cmd)
                return 'ok'
            except store.StoreError as exc:
                return exc.code
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(list(pool.map(attempt,range(2))),['ok','conflict'])
        self.assertEqual(self.gate(),'项目暂停新派发')
        self.assertEqual(len([e for e in store.snapshot(self.path)['events'] if e['kind']=='project.transition']),1)

    def test_project_pause_remains_independent(self):
        store.apply(self.path, dict(action='project.transition', project_id='one',
            status='paused', expected_version=1, source='test'))
        paused = run_control.change(self.path, self.command())
        run_control.change(self.path, self.command('resume', paused['revision']))
        self.assertEqual(self.gate(), '项目暂停新派发')
        self.assertEqual(store.snapshot(self.path)['projects'][0]['status'], 'paused')


if __name__ == '__main__':
    unittest.main()
