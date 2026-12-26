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

    def test_project_pause_remains_independent(self):
        store.apply(self.path, dict(action='project.transition', project_id='one',
            status='paused', expected_version=1, source='test'))
        paused = run_control.change(self.path, self.command())
        run_control.change(self.path, self.command('resume', paused['revision']))
        self.assertEqual(self.gate(), '项目暂停新派发')
        self.assertEqual(store.snapshot(self.path)['projects'][0]['status'], 'paused')


if __name__ == '__main__':
    unittest.main()
