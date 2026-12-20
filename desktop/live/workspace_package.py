"""Resolve a reproducible checkout strictly from an accepted version and its paired program."""
import io
import json
import re
from zipfile import ZipFile, BadZipFile

import build_identity
import quality
import source_manifest
import store
import version_alignment
import workspace_index
import workspaces as ws
from oversight import require

MANIFEST = 'CONTINUUM-MANIFEST.json'
ROOT_DEPS = ('.gitignore', 'desktop/icons.js')


def _proof(folder, row):
    tag = row['task_id'].rsplit('-', 1)[-1]
    require(re.fullmatch('[0-9]{3,8}', tag), '无法核对版本编号。')
    raw = ws.read(folder / (tag + '-acceptance.json'))
    require(ws.digest(raw) == row['evidence']['record'], '验收记录与版本指纹不符。')
    accepted = json.loads(raw)
    require(accepted['task'] == row['task_id'] and accepted['verified'] == row['evidence']['receipt']
            and accepted['proof']['id'] == row['evidence']['workflow'], '验收来源不符。')
    check = accepted['tests'].get('source')
    require(check and check['exit'] == 0, '历史版本未登记可复算的程序与源码指纹。')
    source = json.loads(check['text'])
    require(all(re.fullmatch('[a-f0-9]{64}', source[key]) for key in ('source_sha256','program_sha256')),
            '缺少已核验的程序与源码对应关系。')
    return tag, source, accepted['cleanup']['backup']


def _program(folder, source):
    name = 'Continuum-Windows-' + source['program_sha256'][:12] + '.zip'
    path = folder / name
    ws.safe(path)
    raw = path.read_bytes()
    require(ws.digest(raw) == source['program_sha256'] and len(raw) == source['program_bytes'],
            '原程序包缺失或已变化。')
    with ZipFile(io.BytesIO(raw)) as z:
        parts = z.infolist()
        require(len(parts) <= quality.LIMIT and sum(i.file_size for i in parts) <= quality.MAX_TOTAL
                and all(i.filename == i.orig_filename and 0 < i.file_size <= ws.MAX_BYTES
                        and not i.is_dir() and not i.flag_bits & 1 and i.compress_type in (0, 8)
                        and (i.external_attr >> 28) in (0, 8) for i in parts),
                '原程序包范围有误。')
        names = [i.filename for i in parts]
        require(sorted(set(names)) == names and {MANIFEST, 'desktop/icons.js', 'README.md', 'start.cmd'} <= set(names),
                '缺少原版图标或程序包清单。')
        code = [n for n in names if n not in (MANIFEST,'README.md','start.cmd')]
        require(all(n == 'desktop/icons.js' or n.startswith('desktop/live/') for n in code)
                and not workspace_index.classify(code)['tests'], '原程序包混入非程序文件。')
        manifest = json.loads(z.read(MANIFEST))
        runtime = {name:z.read(name) for name in names if name != MANIFEST}
        require(manifest == dict(format='continuum-runtime-1', files={k:ws.digest(v) for k,v in runtime.items()})
                and len(runtime) == source['program_files'], '程序清单与实际内容不一致。')
    runtime.pop('start.cmd')
    require('desktop/live/LOCAL.md' not in runtime, '重复使用说明。')
    runtime['desktop/live/LOCAL.md'] = runtime.pop('README.md')
    return name, runtime


def _git(data, row, index):
    # Compare to sealed per-file bytes of the last user-confirmed local commit.
    # This receipt describes a commit, not a query of a branch tip or a remote.
    ref = next((e for e in reversed(data['events']) if e['kind']=='git.committed'
                and e['project_id']==row['project_id'] and e['source']=='本机管理台 · Git 确认'
                and e['id'] < row['id']), None)
    if not ref:
        return None
    value = ref['evidence']
    tracked = {v['path']:v['blob'] for v in value['files']}
    hashes = {v['path']:v['sha256'] for v in index['files']}
    changed = sorted(p for p in hashes.keys() & tracked.keys() if hashes[p] != tracked[p])
    return dict(event=ref['id'], branch=value['branch'], commit=value['commit'],
                changed=changed, new=sorted(hashes.keys()-tracked.keys()),
                extra=len(tracked.keys()-hashes.keys()), same=hashes==tracked)


def material(folder, data, row, after):
    tag, source, backup = _proof(folder, row)
    program, runtime = _program(folder, source)
    snapshot = row['evidence'].get('bootstrap')
    if snapshot:
        require(snapshot['name'] == tag+'-ignore.txt', '外部依赖清单无效。')
        ignore = ws.read(folder / snapshot['name'])
        require(ws.digest(ignore) == snapshot['sha256'], '隔离规则与原版不同。')
    else:
        # For an older catalog this file is acceptable only if the full historical
        # source manifest, including this exact normalized file, can be reproduced.
        ignore = ws.read(ws.ROOT / '.gitignore')
    require(b'/records/live/' in ignore.splitlines(), '缺少运行数据隔离规则。')
    files = {'desktop/live/'+p:raw for p,raw in after.items()}
    files.update({'.gitignore':ignore,'desktop/icons.js':runtime['desktop/icons.js']})
    parts = workspace_index.classify(list(files))
    require(not parts['missing'] and set(parts['external']) == set(ROOT_DEPS), '缺少启动依赖。')
    delta = version_alignment.compare(runtime, {p:files[p] for p in files if p in runtime})
    require(not any(delta[k] for k in ('changed','missing','extra')), '程序包未与本次源码逐项匹配。')
    inputs = {p:files[p] for p in [*runtime,'.gitignore','desktop/live/verify_source.py']}
    index = source_manifest.index(inputs)
    require(index['sha256']==source['source_sha256'] and len(index['files'])==source['source_files'],
            '外部依赖不符，不能重建同一版源码。')
    checked = build_identity.identify(files)
    release = row['evidence'].get('release')
    if release:
        version = build_identity.identify({p:b for p,b in files.items() if p!='.gitignore'})
        require(release['sha256']==version['sha256'] and release['count']==version['count'],
                '整版功能检查与交付工作区不一致。')
    return files, dict(ready=True, dependencies=parts['external'], sources=len(parts['code']),
        tests=len(parts['tests']), test_paths=parts['tests'], count=len(files), sha256=checked['sha256'],
        program=program, program_sha256=source['program_sha256'], source_sha256=index['sha256'],
        backup=dict(name=tag+'-closed.db',sha256=backup), git=_git(data,row,index))


def describe(folder, data, row, after):
    try:
        return material(folder, data, row, after)[1]
    except store.StoreError as exc:
        message = str(exc)
    except (OSError, BadZipFile, TypeError, KeyError, ValueError, RuntimeError):
        message = '缺少原版程序包、源码摘要或已核实的外部依赖。'
    return dict(ready=False, reason=message, dependencies=list(ROOT_DEPS))


def verify_copy(destination, files):
    expected = {destination:set()}
    for name in files:
        target = destination/name
        while target != destination:
            expected.setdefault(target.parent,set()).add(target.name)
            target = target.parent
    for parent, names in expected.items():
        ws.directory(parent)
        require({p.name for p in parent.iterdir()} == names, '副本存在额外内容或不完整，保留现场。','conflict')
    for name, raw in files.items():
        require(ws.read(destination/name) == raw, '副本与封存内容不一致，禁止覆盖。','conflict')


def install(base, target, files):
    import secrets
    parts = workspace_index.classify(list(files))
    require(not parts['missing'] and target.parent == ws.directory(base), '恢复范围不完整。')
    if not target.exists():
        temporary = base/('assembling-'+secrets.token_hex(12))
        temporary.mkdir()
        for name, raw in files.items():
            dest = temporary/name
            ws.directory(dest.parent,create=True)
            with dest.open('xb') as out:
                out.write(raw)
        verify_copy(temporary, files)
        require(not target.exists(), '目标目录已占用。', 'conflict')
        temporary.rename(target)
    verify_copy(target, files)
