"""Isolated local Git histories and in-memory archives, never an installed application."""
from io import BytesIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import release_audit as audit
sys.path.pop(0)


class Repositories(unittest.TestCase):
    def test_main_tag_and_source(self):
        files = {'README.md': b'one\n', 'docs/image.png': b'X\x00\xfe'}
        other = {**files, 'README.md': b'two\n'}
        with TemporaryDirectory() as tmp, TemporaryDirectory() as second:
            a, b = audit.simulate(Path(tmp), files, '1.4')
            c, _ = audit.simulate(Path(second), other, '1.4')

            def verify(pair=(a, b), snapshot=files):
                return audit.check_repos(pair, snapshot, '1.4')

            result = verify()
            self.assertEqual(result['files'], len(files))
            self.assertEqual(result['main'], result['tag'])
            with self.assertRaisesRegex(ValueError, '不同的本地仓库'):
                verify((a, a))
            with self.assertRaisesRegex(ValueError, '两个仓库'):
                verify((a, c))
            with self.assertRaisesRegex(ValueError, '开发树'):
                verify(snapshot=other)
            with self.assertRaisesRegex(ValueError, '开发树'):
                verify(snapshot={'README.md': files['README.md']})
            # Simulate a stale release tag, then a missing tag, in the disposable second repository.
            audit.git(b, 'fast-import', '--quiet', data=(
                b'commit refs/heads/main\ncommitter Audit <local@example.invalid> 2 +0000\n'
                b'data 3\nnew\nfrom ' + result['main'].encode() + b'\n\ndone\n'))
            with self.assertRaisesRegex(ValueError, '标签未指向'):
                verify()
            audit.git(b, 'update-ref', '-d', 'refs/tags/v1.4')
            with self.assertRaisesRegex(ValueError, '无法核实'):
                verify()


def archive(files):
    stream = BytesIO()
    with ZipFile(stream, 'w') as z:
        for name, raw in files.items():
            z.writestr(name, raw)
    return stream.getvalue()


def hashes(files):
    return {k: audit.digest(v) for k, v in files.items()}


class Packages(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.original = self.root / 'program.zip'
        self.runtime = {'desktop/live/main.py': b'code'}
        self.windows = {**self.runtime, **{k: k.encode() for k in audit.WINDOWS}}
        self.windows['Continuum.exe'] = (b'MZ' + b'\0'*58 + b'\x40\0\0\0PE\0\0\x64\x86' +
                                         'Continuum 1.4 · 工作台'.encode('utf-16-le'))
        self.skill = {'continuum/SKILL.md': b'# Continuum 1.4\n'}
        self.guide = b'Continuum 1.4  |  Windows x64'
        self.pack()

    def pack(self, *, windows=None, skill=None, installed=None, stale=False):
        program = {**self.windows, audit.MANIFEST: json.dumps(hashes(self.windows)).encode()}
        self.original.write_bytes(archive({**program, **(windows or {})}))
        files = {**program, **{'skills/' + k: v for k, v in self.skill.items()},
                 '快速开始.txt': self.guide, **(installed or {})}
        mapping = dict(version='1.4', files=hashes(files) if not stale else {})
        files['INSTALL.json'] = json.dumps(mapping).encode()
        entries = {'Continuum-Windows-x64-1.4.zip': archive(files),
                   'Continuum-Skill-1.4.zip': archive({**self.skill, **(skill or {})})}
        for name, raw in entries.items():
            (self.root / name).write_bytes(raw)
        (self.root / 'SHA256SUMS.txt').write_text(''.join(f'{audit.digest(v)}  {n}\n'
                                                          for n, v in entries.items()), encoding='ascii')

    def verify(self):
        return audit.check_packages(self.root, self.original, '1.4', self.runtime, self.skill, self.guide)

    def test_checksums(self):
        self.assertEqual(len(self.verify()['packages']), 2)
        (self.root / 'SHA256SUMS.txt').write_bytes(b'')
        with self.assertRaisesRegex(ValueError, 'SHA256SUMS'):
            self.verify()

    def test_resealed_archives(self):
        for options, reason in [
            ({'stale': True}, 'INSTALL.json'),
            ({'skill': {'continuum/SKILL.md': b'changed'}}, '独立 Skill 与源码'),
            ({'windows': {'Continuum.exe': b'changed'}}, '内部摘要'),
            ({'installed': {'Continuum.exe': b'changed'}}, '一体包与桌面'),
            ({'installed': {'skills/continuum/SKILL.md': b'changed'}}, '一体包与桌面'),
            ({'installed': {'unexpected': b'changed'}}, '文件清单'),
        ]:
            with self.subTest(options=options):
                self.pack(**options)
                with self.assertRaisesRegex(ValueError, reason):
                    self.verify()

    def test_wrong_executable(self):
        self.windows['Continuum.exe'] = self.windows['Continuum.exe'].replace(b'4', b'3')
        self.pack()
        with self.assertRaisesRegex(ValueError, '桌面入口版本'):
            self.verify()

    def test_resealed_original(self):
        self.windows['desktop/live/main.py'] = b'changed'
        self.pack()
        with self.assertRaisesRegex(ValueError, '桌面程序与源码'):
            self.verify()


if __name__ == '__main__':
    unittest.main()
