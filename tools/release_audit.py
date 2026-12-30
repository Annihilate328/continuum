"""Offline release check. Only --simulate creates Git refs, inside temporary repositories."""
import argparse
from hashlib import sha1, sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ('.gitattributes', '.gitignore', 'README.md', 'start.cmd', 'desktop', 'docs',
          'skills', 'tests', 'tools')
WINDOWS = {'Continuum.exe', 'Microsoft.Web.WebView2.Core.dll',
           'Microsoft.Web.WebView2.WinForms.dll', 'WebView2Loader.dll',
           'WebView2-LICENSE.txt', 'WebView2-NOTICE.txt'}
MANIFEST = 'WINDOWS-SHA256.json'


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(raw):
    return sha256(raw).hexdigest()


def local(path):
    path = Path(path).absolute()
    require('.private' not in str(path).casefold(), '拒绝读取受限目录')
    for entry in (*reversed(path.parents), path):
        info = entry.lstat()
        require(not stat.S_ISLNK(info.st_mode) and
                not getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
                '请提供无链接、无重解析点的普通路径')
    return path


def git(repo, *args, data=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    env.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull, GIT_OPTIONAL_LOCKS='0',
               GIT_ALLOW_PROTOCOL='', GIT_NO_LAZY_FETCH='1', GIT_NO_REPLACE_OBJECTS='1')
    call = subprocess.run(['git', '-c', 'core.fsmonitor=false', *args], input=data, env=env,
                          cwd=repo, capture_output=True, timeout=30)
    require(call.returncode == 0, f'无法核实 {repo.name} 的 Git 结果 ({args[0]})')
    return call.stdout


def source_files():
    # Include new development files before commit, never take a snapshot of the whole machine.
    names = git(ROOT, 'ls-files', '-z', '--cached', '--others', '--exclude-standard',
                '--', *SOURCE, ':(exclude,glob,icase)**/.private/**').decode().split('\0')[:-1]
    files = {}
    for name in sorted(names):
        require(name in SOURCE or re.fullmatch(r'(?:[A-Za-z0-9_-][A-Za-z0-9_.-]*/)+'
                r'[A-Za-z0-9_-][A-Za-z0-9_.-]*\.(?:py|md|yaml|cmd|js|cjs|html|css|txt|cs|png|svg|ico)', name),
                '请先核实源码清单中的非标准文件')
        raw = local(ROOT / name).read_bytes()
        files[name] = raw if name.endswith(('.png','.ico')) else raw.replace(b'\r\n', b'\n')
    require(files and len(files) == len({n.casefold() for n in names}), '源码清单为空或有重名')
    return files


def simulate(folder, files, version):
    """Import the same immutable synthetic commit into two independent, empty object stores."""
    commit = b'commit refs/heads/main\nmark :1\ncommitter Audit <local@example.invalid> 1 +0000\ndata 5\naudit\n'
    stream = bytearray(commit)
    for name, raw in sorted(files.items()):
        stream.extend(f'M 100644 inline {name}\ndata {len(raw)}\n'.encode() + raw + b'\n')
    stream.extend(f'\nreset refs/tags/v{version}\nfrom :1\n\ndone\n'.encode())
    repos = folder / 'A', folder / 'B'
    for repo in repos:
        repo.mkdir()
        git(repo, 'init', '--bare', '--template=', '--initial-branch=main')
        git(repo, 'fast-import', '--quiet', data=stream)
    return repos


def check_repos(repos, files, version):
    identities = []
    stores = []
    for repo in map(local, repos):
        common = git(repo, 'rev-parse', '--path-format=absolute', '--git-common-dir').decode().strip()
        stores.append(local(common))
        main = git(repo, 'rev-parse', '--verify', 'refs/heads/main^{commit}').strip()
        tag = f'refs/tags/v{version}'
        peeled = git(repo, 'rev-parse', '--verify', tag + '^{commit}').strip()
        require(main == peeled, f'{repo.name} 的标签未指向 main')
        identities.append((main, git(repo, 'rev-parse', '--verify', tag).strip()))
    require(not stores[0].samefile(stores[1]), '需要两个不同的本地仓库')
    require(identities[0] == identities[1], '两个仓库的 main 或标签对象不同')
    commit, tag = identities[0]
    # Git's object id covers both blob size and content. Compare all paths, including modes.
    algorithm = sha1 if len(commit) == 40 else sha256
    expected = {}
    for name, raw in files.items():
        oid = algorithm(b'blob %d\0' % len(raw) + raw).hexdigest()
        expected[name] = '100644 blob ' + oid
    for repo in repos:
        tree = git(repo, 'ls-tree', '-rz', commit.decode()).decode().split('\0')[:-1]
        actual = {}
        for entry in tree:
            meta, name = entry.split('\t', 1)
            actual[name] = meta
        require(actual == expected, f'{repo.name} 提交与开发树源码不符')
        objects = [meta.split()[-1] for meta in expected.values()]
        readback = git(repo, 'cat-file', '--batch', data=('\n'.join(objects) + '\n').encode())
        require(readback == b''.join(f'{oid} blob {len(raw)}\n'.encode() + raw + b'\n'
                                     for oid, raw in zip(objects, files.values())),
                f'{repo.name} 版本对象缺失或内容不符')
    return dict(main=commit.decode(), tag=tag.decode(), files=len(files),
                source_sha256=digest(json.dumps({n: digest(v) for n, v in files.items()},
                                                sort_keys=True).encode()))


def read_zip(raw, expected, label):
    with ZipFile(BytesIO(raw)) as archive:
        members = archive.infolist()
        require(len(members) == len(expected) and set(archive.namelist()) == set(expected),
                label + '文件清单不符或重复')
        require(sum(m.file_size for m in members) <= 64 * 1024 * 1024, label + '内容超限')
        for entry in members:
            require(entry.orig_filename == entry.filename and
                    stat.S_IFMT(entry.external_attr >> 16) in (0, stat.S_IFREG),
                    label + '文件类型不符')
        return {m.filename: archive.read(m) for m in members}


def unique(pairs):
    item = dict(pairs)
    require(len(pairs) == len(item), '摘要清单有重复项')
    return item


def check_packages(release, program, version, runtime, skill, guide):
    title = f'Continuum {version}'
    desktop_title = title + (' 试用版' if version == '1.5' else '')
    require(f'# {title}' in skill['continuum/SKILL.md'].decode().splitlines() and
            guide.decode('utf-8-sig').split('|')[0].strip() == desktop_title, '源码版本标识不符')
    names = [f'Continuum-{kind}-{version}.zip' for kind in ('Windows-x64', 'Skill')]
    bundles = {n: local(release / n).read_bytes() for n in names}
    checks = ''.join(f'{digest(raw)}  {name}\n' for name, raw in bundles.items())
    require(local(release / 'SHA256SUMS.txt').read_text(encoding='ascii') == checks,
            'SHA256SUMS.txt 与交付包不符')
    original = local(program).read_bytes()
    windows = read_zip(original, set(runtime) | WINDOWS | {MANIFEST}, '原桌面包')
    index = windows[MANIFEST]
    expected = {n: digest(v) for n, v in windows.items() if n != MANIFEST}
    require(json.loads(index, object_pairs_hook=unique) == expected,
            'Windows 内部摘要不符')
    require(all(windows[k] == v for k, v in runtime.items()), '桌面程序与源码不符')
    exe = windows['Continuum.exe']
    pe = int.from_bytes(exe[60:64], 'little')
    caption = [desktop_title + ' · ', '工作台', '演示工作台'] if version == '1.5' else [desktop_title + ' · 工作台']
    require(exe.startswith(b'MZ') and exe[pe:pe+6] == b'PE\0\0\x64\x86'
            and all(part.encode('utf-16-le') in exe for part in caption),
            '请核实桌面入口版本和 x64 架构')
    require('CONTINUUM_TEST_PORT'.encode('utf-16-le') not in exe,
            '桌面程序含测试入口')
    require(read_zip(bundles[names[1]], skill, '独立 Skill') == skill, '独立 Skill 与源码不符')
    combined = {**windows, **{'skills/' + n: v for n, v in skill.items()}, '快速开始.txt': guide}
    contents = read_zip(bundles[names[0]], set(combined) | {'INSTALL.json'}, '一体包')
    install = json.loads(contents.pop('INSTALL.json'), object_pairs_hook=unique)
    require(install == dict(version=version, files={n: digest(v) for n, v in contents.items()}),
            '一体包 INSTALL.json 清单不符')
    require(contents == combined,
            '一体包与桌面原包、Skill 或说明不符')
    return dict(program_sha256=digest(original), packages={n: digest(v) for n, v in bundles.items()})


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('release', type=Path, help='包含两个交付包和 SHA256SUMS.txt 的目录')
    cli.add_argument('--program', required=True, type=Path, help='本次已核验的 build.py 原桌面包')
    cli.add_argument('--version', default='1.5')
    group = cli.add_mutually_exclusive_group(required=True)
    group.add_argument('--simulate', action='store_true', help='根据当前源码创建两个临时仓库')
    group.add_argument('--repos', type=Path, nargs=2, help='两个已有的本地仓库，只读核对')
    args = cli.parse_args()
    require(re.fullmatch(r'\d+\.\d+(?:\.\d+)?', args.version), '版本格式无效')
    files = source_files()
    sys.path[:0] = [str(ROOT / 'tools'), str(ROOT / 'desktop/live')]
    import package
    import portable
    guide = (ROOT / 'desktop/windows/quickstart.txt').read_text(encoding='utf8')
    artifacts = check_packages(args.release, args.program, args.version, portable.payloads(),
                               package.read_inputs(), guide.replace('\n', '\r\n').encode('utf-8-sig'))
    with TemporaryDirectory(prefix='continuum-audit-') as tmp:
        repos = args.repos or simulate(Path(tmp), files, args.version)
        identity = check_repos(repos, files, args.version)
    require(files == source_files(), '核对期间源码发生变化')
    print(json.dumps(dict(simulated=args.simulate, version=args.version, **identity, **artifacts),
                     ensure_ascii=False, indent=2))


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, BadZipFile, RuntimeError, subprocess.SubprocessError) as error:
        raise SystemExit(f'交付核对失败，{error}') from error
