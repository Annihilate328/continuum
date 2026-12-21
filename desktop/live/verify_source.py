"""Read-only verification for a Continuum source checkout. No user data or Git required."""
from __future__ import annotations

import argparse
import ast
from hashlib import sha256
import io
import json
import sys
from zipfile import ZipFile

import git_inventory
import portable
import source_manifest


def verify():
    helpers = {'skills/continuum/scripts/'+m+'.py' for m in portable.SKILL_MODULES}
    names = git_inventory.payload_names() | helpers
    files = {p: git_inventory.current(p, names) for p in sorted(names)}
    controls = {'.gitignore', 'desktop/live/verify_source.py'}
    if not controls < names or b'/records/live/' not in files['.gitignore'].splitlines():
        raise ValueError('缺少源码核对工具或本机数据保护规则。')
    data = source_manifest.index(files)
    # Recompute the expected archive from actual source bytes, independent of the packager.
    expected = {path: raw.replace(b'\r\n', b'\n') for path, raw in files.items() if path not in controls}
    expected['README.md'] = expected.pop('desktop/live/LOCAL.md')
    for source in helpers:
        expected['desktop/live/'+source.rsplit('/',1)[1]] = expected.pop(source)
    expected['start.cmd'] = b'@echo off\r\ncall "%~dp0desktop\\live\\start.cmd" %*\r\nexit /b %errorlevel%\r\n'
    modules = {p.rsplit('/',1)[-1][:-3] for p in expected if p.endswith('.py')}
    for name, raw in expected.items():
        if not name.endswith('.py'):
            continue
        tree = ast.parse(raw, filename=name)
        dependencies = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                dependencies.update(alias.name.split('.')[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                dependencies.add(node.module.split('.')[0])
        missing = dependencies - modules - sys.stdlib_module_names
        if missing:
            raise ValueError('程序清单缺少依赖 · '+name+' · '+', '.join(sorted(missing)))
    raw = portable.build()
    if raw != portable.build():
        raise ValueError('两次构建结果不同。')
    with ZipFile(io.BytesIO(raw)) as reader:
        if reader.testzip() or reader.namelist() != sorted(set(expected) | {portable.MANIFEST}):
            raise ValueError('程序包文件集不完整或包含额外条目。')
        manifest = json.loads(reader.read(portable.MANIFEST))
        if manifest != dict(format='continuum-runtime-1', files={k: sha256(v).hexdigest() for k,v in expected.items()}):
            raise ValueError('程序包清单与源码不符。')
        for name, content in expected.items():
            if reader.read(name) != content:
                raise ValueError('程序包内容与源码不符 · '+name)
    return dict(source_sha256=data['sha256'], source_files=len(data['files']), source_bytes=data['bytes'],
                program_sha256=sha256(raw).hexdigest(), program_bytes=len(raw), program_files=len(expected))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--expect', help='Compare with a separately recorded source SHA-256')
    args = parser.parse_args()
    result = verify()
    if args.expect is not None and args.expect != result['source_sha256']:
        raise SystemExit('源码清单与指定版本不同。')
    print(json.dumps(result, sort_keys=True))
