"""Check discovery in disposable directories. Only execute the real host runtime."""
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from verify_live import LIVE
import creation_check
import creation_contract as contract
import maintenance
import node_runtime as node
import preset_checks
import project_tests
import store


class Discovery(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.pair = base/'node/bin'
        self.other = base/'其他 安装'
        self.exe = 'node.exe' if os.name == 'nt' else 'node'
        self.enterContext(patch.object(sys, 'executable', str(base/'python/python')))
        self.enterContext(patch.dict(os.environ, PATH=str(self.other)))

    def candidate(self, folder):
        folder.mkdir(parents=True, exist_ok=True)
        path = folder/self.exe
        path.touch(mode=0o755)
        return path

    def test_order(self):
        path = self.candidate(self.other)
        paired = self.candidate(self.pair)
        with patch.object(node, '_run') as run:
            self.assertEqual(node.locate(), (paired, '配套环境'))
            self.assertEqual(project_tests.suite(['lib/test.js'])[2][0], str(paired))
            os.environ['PATH'] = ''
            self.assertTrue(preset_checks.options(dict(targets={'a':['lib/test.js']})))
            paired.unlink()
            self.assertRaises(node.Unavailable, node.locate)
            os.environ['PATH'] = os.pathsep.join(('.', 'relative', str(LIVE), f'"{self.other}"'))
            self.assertEqual(node.locate(), (path, 'PATH'))
            self.assertRaises(node.Unavailable, node.locate, self.other)
            self.assertRaises(node.Unavailable, project_tests.suite, ['test.js'], root=self.other)
            self.assertTrue(next(row[2] for row in maintenance.tools() if row[0]=='node'))
            run.assert_not_called()

    def test_unsafe_and_missing(self):
        self.candidate(self.other)
        # The protected installation root is the parent of records, also for managed installs.
        with patch.object(node.ws, 'DATA', self.other/'records'):
            self.assertRaises(node.Unavailable, node.locate)
        os.environ['PATH'] = str(self.other/'node_modules/.bin')
        self.candidate(Path(os.environ['PATH']))
        self.assertFalse(node.diagnose(probe=True)[0])
        self.assertEqual(project_tests.suite(['test_ok.py'])[0], 'unittest')
        self.assertRaises(node.Unavailable, preset_checks.options, dict(targets={'a':['a.js']}))
        group = dict(contract=contract.CURRENT, requested=['test.js'], run_tests=True)
        checker = creation_check.Check(group, contract.EDIT, None)
        with patch.object(checker, 'test') as run:
            r = checker.check('1', dict(files=[dict(name='test.js', text='const value=1;')]))
            self.assertEqual((r['stage'], r['remaining']), ('environment', 0))
            self.assertRaises(store.StoreError, checker.check, '2', {})
            self.assertNotIn('sha256', checker.proof)
            run.assert_not_called()

    def test_environment_errors(self):
        self.candidate(self.other)
        for error in (OSError(), subprocess.TimeoutExpired('node', 1)):
            with patch.object(subprocess, 'run', side_effect=error):
                self.assertFalse(node.diagnose(probe=True)[0])
                self.assertRaises(node.Unavailable, creation_check.syntax, 'a.js', 'let x')
        with patch.object(node, '_run', return_value=subprocess.CompletedProcess([], 9, b'', b'bad option')):
            self.assertRaises(node.Unavailable, preset_checks.check, 'a.js', b'let x')


class Installed(unittest.TestCase):
    def test_syntax(self):
        path, source = node.locate()
        with patch.dict(os.environ, NODE_OPTIONS='--invalid-option'):
            ok, info = node.diagnose(probe=True)
            self.assertTrue(ok, info)
            self.assertIn(source, info)
            self.assertNotIn(str(path), info)
            for name in ('a.js','a.cjs'):
                preset_checks.check(name, b'throw Error("must not run")')
                with self.assertRaisesRegex(store.StoreError, 'SyntaxError'):
                    preset_checks.check(name, b'const = ;')
            creation_check.syntax('a.mjs', 'export const x=1')
            with self.assertRaisesRegex(store.StoreError, 'a.html:3'):
                creation_check.syntax('a.html', '<html>\n<script>\nconst = ;\n</script></html>')


if __name__ == '__main__':
    unittest.main(verbosity=2)
