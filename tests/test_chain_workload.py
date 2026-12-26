"""Isolated interruption during check-pointing and replay after a reply was lost."""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

with patch.object(sys, "path", [str(Path(__file__).resolve().parent), *sys.path]), patch.dict(sys.modules):
    import desktop_chain_workload as runner


class Recovery(unittest.TestCase):
    def test_resume_partial_freeze_keeps_results_and_refuses_changed_input(self):
        for fail_after_freeze in (True, False):
            with self.subTest(frozen=fail_after_freeze), TemporaryDirectory() as tmp, \
                 patch.object(runner,'SIZES',(64,64,64,64)), patch.dict(sys.modules, dispatch=runner.dispatch):
                root = Path(tmp).resolve()
                job = 'MC-00000001'
                owner = str(uuid4())
                spec = runner.init(root,job,str(uuid4()),99)
                runner.record(root,spec,owner)
                count,total = runner.score(runner.data(root,spec,0))
                args = SimpleNamespace(action='finish',epoch=0,value=str(uuid4()),count=count,total=total)
                write = runner.write_new
                def interrupt(path, data):
                    if 'frozen' in path.name:
                        raise OSError('before snapshot')
                    write(path,data)
                    if not fail_after_freeze:
                        raise OSError('before freeze')
                with patch.object(runner, 'write_new', interrupt), self.assertRaises(OSError):
                    runner.work(root,spec,owner,args)
                args.action='resume'
                with self.assertRaises(ValueError):
                    runner.work(root,spec,str(uuid4()),args)
                result=runner.work(root,spec,owner,args)
                self.assertEqual(result,runner.work(root,spec,owner,args))
                self.assertEqual(result['sha256'],runner.digest(runner.load(root,job+'.md')))
                self.assertEqual(runner.load(root,job+'-frozen-0.md'),runner.load(root,job+'.md'))
                (root / (job+'-0.txt')).write_bytes(b'123')
                with self.assertRaises(ValueError):
                    runner.work(root,spec,owner,args)
