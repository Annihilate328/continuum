"""Combine the two locally built and tested archives in a new release directory."""
import argparse
import json
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZIP_DEFLATED, ZipInfo

from verify_candidate import unpack
from workspaces import VERSION


def package(program, skill, output):
    if not __debug__:
        raise ValueError("请开启 Python 断言以核验候选包。")
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        unpack(program, skill, root)
        files = {p.relative_to(root).as_posix(): p.read_bytes()
                 for p in root.rglob('*') if p.is_file()}
    guide = Path(__file__).with_name('quickstart.txt').read_text(encoding='utf8')
    files['快速开始.txt'] = guide.replace('\n', '\r\n').encode('utf-8-sig')
    index = dict(version=VERSION, files={k:sha256(v).hexdigest() for k,v in files.items()})
    files['INSTALL.json'] = json.dumps(index, sort_keys=True, indent=2).encode()
    output.mkdir(exist_ok=False)
    combined = output / f'Continuum-Windows-x64-{VERSION}.zip'
    with ZipFile(combined, 'x') as archive:
        for name, raw in sorted(files.items()):
            info = ZipInfo(name)
            info.create_system = 0
            archive.writestr(info, raw, compress_type=ZIP_DEFLATED)
    with ZipFile(combined) as archive:
        if archive.namelist() != sorted(files) or any(
                archive.read(name) != raw for name, raw in files.items()):
            raise ValueError('一体包回读失败。')
    standalone = output / f'Continuum-Skill-{VERSION}.zip'
    standalone.write_bytes(skill.read_bytes())
    with ZipFile(standalone) as archive:
        expected = {k[7:]: content for k, content in files.items() if k.startswith('skills/')}
        if sorted(archive.namelist()) != sorted(expected) or any(
                archive.read(name) != raw for name, raw in expected.items()):
            raise ValueError('独立 Skill 与一体包不一致。')
    sums = ''.join(f'{sha256(p.read_bytes()).hexdigest()}  {p.name}\n'
                   for p in (combined, standalone))
    (output / 'SHA256SUMS.txt').write_text(sums, encoding='ascii', newline='\n')
    print(sums, end='')


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('program', type=Path)
    cli.add_argument('skill', type=Path)
    cli.add_argument('output', type=Path)
    args = cli.parse_args()
    package(args.program, args.skill, args.output)
