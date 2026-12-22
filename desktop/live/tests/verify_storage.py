"""Isolated checks for backups, retained evidence and owned test copies."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from verify_live import TESTS
import creation_check
import creation_contract
import creation_files
import maintenance as local
import project_tests
import release_checks
import store
import workspaces as ws


def backup(**options):
    return local.backup(str(uuid4()), **options)


class Storage(unittest.TestCase):
    def setUp(self):
        # Exercise the real project boundary with only a per-test disposable subtree.
        temp = self.enterContext(TemporaryDirectory(dir=TESTS, prefix='.storage-'))
        self.root = Path(temp)
        self.db = self.root/'control.db'
        self.enterContext(patch.object(local, 'DB', self.db))
        store.apply(self.db, dict(action='project.create', source='verify', project_id='p',
                                  root=str(self.root), name='test'))

    def test_backup(self):
        with ThreadPoolExecutor(2) as pool:
            pair = list(pool.map(lambda _: backup(), range(2)))
        self.assertEqual(len({v['id'] for v in pair}), 1)
        self.assertEqual(sum(v['reused'] for v in pair), 1)
        old = pair[0]
        ident = str(uuid4())
        reused = local.backup(ident)
        self.assertEqual(reused['id'], old['id'])
        self.assertEqual(len(local._list()[0]), 1)
        with closing(sqlite3.connect(self.db)) as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute("UPDATE projects SET name='updated'")
            db.commit()
            new = backup()
        self.assertEqual(new['counts'], old['counts'])
        self.assertNotEqual(new['sha256'], old['sha256'])
        self.assertFalse(new['reused'])
        self.assertEqual(local.backup(ident), reused)
        fresh = backup(fresh=True)
        self.assertNotEqual(new['id'], fresh['id'])
        self.assertEqual(fresh['sha256'], new['sha256'])
        for item in (old, fresh):
            local.recover(item['id'], item['sha256'])
        source = self.root/'backups'/fresh['id']/'control.db'
        source.write_bytes(b'x' * source.stat().st_size)
        valid = backup()
        self.assertFalse(valid['reused'])
        self.assertNotEqual(valid['id'], fresh['id'])
        self.assertEqual(valid['sha256'], new['sha256'])

    def test_publish(self):
        path = self.root/'result.zip'
        before = set(self.root.iterdir())
        with patch.object(Path, 'write_bytes', side_effect=OSError):
            self.assertRaises(OSError, ws.publish_bytes, path, b'first')
        self.assertEqual(set(self.root.iterdir()), before)
        ws.publish_bytes(path, b'first')
        ws.publish_bytes(path, b'first')
        self.assertRaises(store.StoreError, ws.publish_bytes, path, b'other')
        self.assertEqual(path.read_bytes(), b'first')
        self.assertEqual(set(self.root.iterdir()), before | {path})

    def test_interrupt(self):
        with patch.object(local, '_check', side_effect=KeyboardInterrupt):
            self.assertRaises(KeyboardInterrupt, backup)
        self.assertFalse(list((self.root/'backups').iterdir()))
        first = backup()
        with patch.object(local.shutil, 'copyfileobj', side_effect=OSError):
            self.assertRaises(OSError, local.recover, first['id'], first['sha256'])
        self.assertFalse(list((self.root/'restored'/first['id']).iterdir()))
        with patch.object(local.dispatch_queue, 'busy', return_value=True):
            self.assertRaises(store.StoreError, backup)
        self.assertEqual(len(local._list()[0]), 1)

    def test_reports(self):
        row = dict(exit=0, at=local.stamp(), text='ok')
        reports = release_checks._reports(self.root, 1, dict(success=row))
        self.assertNotIn('files', reports['success'])
        self.assertFalse((self.root/'evidence').exists())
        png = (ws.ROOT/'docs/images/monitor-branches.png').read_bytes()
        bad = dict(row, exit=1, text='x'*4000+'failure', png=png)
        reports = release_checks._reports(self.root, 2, dict(a=bad,b=bad))
        self.assertEqual(reports['a'], reports['b'])
        folder = self.root/'evidence'/'2'
        self.assertEqual(len(list(folder.iterdir())), 2)
        for item in reports['a']['files']:
            self.assertEqual(ws.digest((self.root/item['path']).read_bytes()), item['sha256'])
        log = next(folder.glob('*.txt'))
        self.assertTrue(log.read_text().endswith('failure'))
        self.assertLess(log.stat().st_size, 4000)
        log.write_bytes(b'changed')
        self.assertRaises(store.StoreError, release_checks._reports, self.root, 2, dict(a=bad))
        self.assertEqual(log.read_bytes(), b'changed')

    def test_owned_copies(self):
        self.enterContext(patch.object(ws, 'SCRATCH', self.root))
        group = dict(uid='a'*20, contract=creation_contract.CURRENT, run_tests=True)
        base = ws.directory(ws.base(group['uid']),create=True)
        name = 'tests/test_a.py'
        rows = [dict(name=name, text='pass')]
        manifest = creation_files.candidates(rows,[name])
        for i in range(3):
            checker = creation_check.Check(group, creation_contract.EDIT, None)
            checker.proof['attempts'] = [dict(call=str(j)) for j in range(i+1)]
            with patch.object(project_tests, 'run', return_value=dict(passed=True)):
                checker.test(rows,manifest)
            folder = base/f'check-{i+1}'
            if not i:
                checker.release()
                self.assertFalse(folder.exists())
            else:
                other = folder/('extra.md' if i == 1 else name)
                other.write_bytes(b'keep')
                with self.assertLogs(level='WARNING'):
                    checker.release()
                self.assertEqual(other.read_bytes(), b'keep')


if __name__ == '__main__':
    unittest.main(verbosity=2)
