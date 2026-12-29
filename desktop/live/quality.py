"""Versioned local source backups. No client-supplied paths, workspace writes or launches."""
import io
import json
import re
import os
import secrets
import stat as filetype
from pathlib import Path
from zipfile import ZipFile, BadZipFile, ZIP_DEFLATED

import jobs
import orchestrator
import oversight
import store
import workspaces as ws
from oversight import require

SOURCE = '本机质量核对 · 验收版本'
RESTORE = '本机管理台 · 恢复副本'
HERE = Path(__file__).resolve().parent
MAX_TOTAL = 32 * 1024 * 1024
MAX_ARCHIVE = 4 * 1024 * 1024
LIMIT = 800


def _directory(dbpath):
    folder = ws.DATA/'live'
    require(Path(dbpath) == folder / 'control.db', '仅可核对此工作区的本机备份')
    return ws.directory(folder)


def _valid(name):
    if name != 'start.cmd':
        ws.validate_name('desktop/live/' + name)
    require('/' not in name or name.startswith('tests/'), '只能处理明确的源码与测试文件')


def _read_archive(folder, name, expected=None):
    require(re.fullmatch(r'\d{3,8}-(?:source|build)\.zip', name, re.ASCII), '备份编号无效')
    file = folder / name
    # A version ZIP contains hundreds of files. Keep the individual workspace
    # limit on every member; only this fixed, local archive has its own cap.
    stat = file.lstat()
    require(filetype.S_ISREG(stat.st_mode) and stat.st_nlink == 1
            and not getattr(stat, 'st_file_attributes', 0) & filetype.FILE_ATTRIBUTE_REPARSE_POINT
            and 0 < stat.st_size <= MAX_ARCHIVE, '备份须为 4 MiB 内的非空普通文件，禁止链接')
    with file.open('rb') as stream:
        current = os.fstat(stream.fileno())
        require(os.path.samestat(stat, current) and current.st_size == stat.st_size
                and current.st_nlink == 1, '备份文件已更换。', 'conflict')
        raw = stream.read(MAX_ARCHIVE + 1)
    digest = ws.digest(raw)
    require(len(raw) == stat.st_size and (expected is None or expected == digest),
            '备份与登记摘要不符，已停止恢复。', 'conflict')
    result = {}
    with ZipFile(io.BytesIO(raw)) as bundle:
        members = bundle.infolist()
        require(0 < len(members) <= LIMIT and sum(v.file_size for v in members) <= MAX_TOTAL,
                '备份范围与本机上限不符')
        seen = set()
        for info in members:
            key = info.filename
            _valid(key)
            require(key == info.orig_filename and key.casefold() not in seen and not info.flag_bits & 1
                    and 0 < info.file_size <= ws.MAX_BYTES and not info.is_dir()
                    and info.compress_type in (0, ZIP_DEFLATED) and (info.external_attr >> 28) in (0,8),
                    '备份条目无效或存在路径冲突。')
            seen.add(key.casefold())
            data = bundle.read(info)
            require(len(data)==info.file_size and b'\0' not in data, '备份文件内容无效')
            data.decode('utf-8-sig')
            result[key] = data
    return result, dict(name=name, sha256=digest, count=len(result))


def _files(path):
    result = {}
    for sub in ('','tests'):
        root = ws.directory(path / sub)
        for p in root.iterdir():
            if p.name.startswith('.') or p.suffix not in ('.html','.js','.py','.cjs','.css','.md','.cmd'):
                continue
            name = p.relative_to(path).as_posix()
            _valid(name)
            result[name] = ws.read(p)
    return result


def _digests(files):
    return {name: ws.digest(body) for name,body in files.items()}


def _receipt(data, number):
    import project_memory
    row = next((s for s in project_memory.sources(data) if s['event'] == number), None)
    require(row, '原始交付或项目验收凭据缺失。')
    p = next(p for p in data['projects'] if p['id'] == row['project_id'])
    require(Path(p['root'])==ws.ROOT, '只能核对当前本机项目。')
    return row


def register(dbpath, tag, *, next_start=False):
    """Called by the local integrator after closing and sealing the main acceptance record."""
    folder = _directory(dbpath)
    require(re.fullmatch(r'[0-9]{3,8}', tag), '版本编号无效')
    record = ws.read(folder / (tag+'-acceptance.json'))
    accepted = json.loads(record)
    task = accepted['task']
    require(task.endswith('-'+tag), '项目验收编号不匹配')
    before, first = _read_archive(folder, tag+'-source.zip')
    expected = _digests(before)
    expected.update(accepted['changed'])
    basename = str(int(tag)+1).zfill(len(tag))+'-source.zip' if next_start else tag+'-build.zip'
    path = folder / basename
    with jobs._transaction(dbpath,write=True) as db:
        data = orchestrator.data_in(db)
        note = _receipt(data, accepted['verified'])
        pid = note['project_id']
        result = next(e['evidence'] for e in data['events'] if e['id']==note['event'])
        require(note['task']==task and note['workflow']==accepted['proof']['id']
                and result['sha256']==accepted['proof']['sha256']
                and note['delivery']==accepted['proof']['receipt']
                and set(accepted['tests'])==set(result['tests']) and result['tests']
                and all(type(t['exit']) is int and t['exit']==0 for t in accepted['tests'].values()),
                '主控验收与实际交付不一致。')
        if not next_start and not path.exists():
            current = _files(HERE)
            require(_digests(current)==expected, '本机代码已变化，不能将其登记为原交付。')
            raw = io.BytesIO()
            with ZipFile(raw,'w',compression=ZIP_DEFLATED) as bundle:
                for key in sorted(current):
                    bundle.writestr(key, current[key])
            require(raw.tell()<=MAX_ARCHIVE, '版本备份超过大小限制。')
            ws.publish_bytes(path,raw.getvalue())
        after, last = _read_archive(folder, basename)
        require(_digests(after)==expected and set(accepted['changed']) ==
                {name for name in after if before.get(name)!=after[name]},
                '相邻源码版本与验收文件清单不一致。')
        evidence = dict(type='quality.version.v1', receipt=note['event'], workflow=note['workflow'],
                        before=first, after=last, record=ws.digest(record),
                        tests=[dict(name=k, exit=v['exit']) for k,v in accepted['tests'].items()])
        if accepted.get('released'):
            import workspace_package
            release = next(e for e in data['events'] if e['id']==accepted['released'])
            require(release['kind']=='quality.released' and release['source']=='本机质量核对 · 整版功能'
                    and release['project_id']==pid and release['task_id']==task
                    and release['evidence']['accepted']==note['event']
                    and release['evidence']['sha256']==result['build_sha256'], '整版交付来源不一致。')
            isolation = ws.read(ws.ROOT / '.gitignore')
            external = folder / (tag+'-ignore.txt')
            if not external.exists():
                with external.open('xb') as stream:
                    stream.write(isolation)
            require(ws.read(external)==isolation, '运行数据隔离规则与存档不一致。')
            evidence.update(bootstrap=dict(name=external.name,sha256=ws.digest(isolation)),
                            release=dict(event=release['id'],sha256=result['build_sha256'],
                                         count=release['evidence']['count']))
            check = dict(project_id=pid,task_id=task,evidence=evidence,id=release['id'])
            workspace_package.material(folder, data, check, after)
        cmd = dict(action='event.record',kind='quality.version',project_id=pid,task_id=task,
                   source=SOURCE,request_id='quality-version-'+str(note['event']),evidence=evidence)
        return store.apply_in(db,cmd)['event']['id']


def _resolve(dbpath, data, number):
    require(type(number) is int and number>0, '请选择已登记的版本。')
    row = next((e for e in data['events'] if e['id']==number and e['kind']=='quality.version'
                and e['source']==SOURCE), None)
    require(row, '版本未登记。', 'not_found')
    require(any(p['id'] == row['project_id'] and p['status'] != 'trashed' for p in data['projects']),
            '请先从回收站恢复项目。')
    value = row['evidence']
    receipt = _receipt(data,value['receipt'])
    require(value['type']=='quality.version.v1' and (receipt['project_id'], receipt['task'], receipt['workflow'])
            == (row['project_id'], row['task_id'], value['workflow']), '项目或工作流不匹配。')
    folder = _directory(dbpath)
    def load(meta):
        files, info = _read_archive(folder,meta['name'],meta['sha256'])
        require(info==meta, '档案清单与原始版本不一致。')
        return files
    before, after = load(value['before']), load(value['after'])
    return row, before, after


def _destination(number,digest):
    return 'version-'+str(number)+'-'+digest[:12]


def inspect(dbpath, number, *, include_workspace=True):
    import version_delta
    from datetime import datetime,timezone
    with jobs._transaction(dbpath) as db:
        data = orchestrator.data_in(db)
        row, before, after = _resolve(dbpath,data,number)
        value = row['evidence']
        f = orchestrator.current(db,value['workflow'])
        review = f.get('review') or {}
        reviewed = bool(f['branches']) and all(review.get(k,{}).get('verdict')=='pass' for k in f['branches'])
        verified = bool(f.get('development',{}).get('integration',{}).get('verified'))
    delta = version_delta.compare(before,after)
    for file in delta:
        src = HERE / file['path']
        try:
            ws.directory(src.parent)
            current = ws.read(src,optional=True)
        except (store.StoreError, OSError, UnicodeError):
            current = None
        file['current'] = ws.digest(current)
    extra = {}
    if include_workspace:
        import workspace_package
        extra['workspace'] = workspace_package.describe(_directory(dbpath), data, row, after)
    return dict(event=number, reviewed=reviewed, verified=verified, files=delta, **extra,
                captured=datetime.now(timezone.utc).isoformat(), backup=True,
                target='records/live/recovered/'+_destination(number,value['after']['sha256'])+'/desktop/live')

def _match(destination, files):
    """A previous copy may be reused only if every name and byte still matches."""
    expected = {key.split('/')[0] for key in files}
    root = ws.directory(destination)
    desktop = ws.directory(root/'desktop')
    path = ws.directory(desktop/'live')
    for base,names in ((root,{'desktop'}), (desktop,{'live'}), (path,expected),
                       (ws.directory(path/'tests'),{v[6:] for v in files if v.startswith('tests/')})):
        require({v.name for v in base.iterdir()} == names, '已有恢复副本的范围有变化，保留原件并停止。','conflict')
    require(_files(path)==files, '恢复副本已变动，保留原件并停止。','conflict')


def restore(server, cmd):
    runnable = cmd.get('mode') == 'workspace'
    require(set(cmd)==({'event','sha256','mode'} if runnable else {'event','sha256'})
            and type(cmd['sha256']) is str,'只能选择登记的备份。','invalid')
    folder = _directory(server.db)
    number = cmd['event']
    with server.gate, jobs._transaction(server.db,write=True) as db:
        data = orchestrator.data_in(db)
        row, _, files = _resolve(server.db,data,number)
        digest = row['evidence']['after']['sha256']
        if runnable:
            import workspace_package
            files, metadata = workspace_package.material(folder, data, row, files)
            digest = metadata['sha256']
        require(digest==cmd['sha256'] and server.access.get('project_id')==row['project_id']
                and Path(server.access.get('root',''))==ws.ROOT, '本机授权或备份版本已变化。','conflict')
        require(not any(j['status'] in oversight.ACTIVE for j in jobs.read(db))
                and not any(f['phase'] not in orchestrator.END for f in data['flows'])
                and not any(q['state']=='waiting' for q in data['queue']),
                '有协作或占位尚未结束，请在空闲时恢复副本。')
        base = ws.directory(folder/'recovered',create=True)
        if runnable:
            target = base / ('workspace-'+str(number)+'-'+digest[:12])
            workspace_package.install(base, target, files)
            record = dict(version=number, sha256=digest, count=len(files), mode='workspace',
                          target=target.relative_to(ws.DATA.parent).as_posix(), program=metadata['program_sha256'],
                          source=metadata['source_sha256'])
            event = store.apply_in(db,dict(project_id=row['project_id'],task_id=row['task_id'],
                                      action='event.record',kind='quality.workspace',source=RESTORE,
                                      request_id='quality-workspace-'+str(number), evidence=record))['event']
            return dict(record, receipt=event['id'])
        target = base / _destination(number,digest)
        if not target.exists():
            temporary = base / ('building-'+secrets.token_hex(12))
            temporary.mkdir()
            path = ws.directory(temporary/'desktop/live/tests',create=True).parent
            for key,raw in files.items():
                out = path / key
                ws.directory(out.parent)
                with out.open('xb') as stream:
                    stream.write(raw)
            _match(temporary,files)
            # Never replace an edited copy. A concurrent creator must be inspected separately.
            require(not target.exists(), '目标副本已被创建，请重新核对。','conflict')
            temporary.rename(target)
        _match(target,files)
        relative = (target/'desktop/live').relative_to(ws.DATA.parent).as_posix()
        record = dict(version=number, sha256=digest, count=len(files), target=relative)
        event = store.apply_in(db,dict(project_id=row['project_id'],task_id=row['task_id'],
                                  action='event.record',kind='quality.restore',source=RESTORE,
                                  request_id='quality-restore-'+str(number), evidence=record))['event']
        return dict(record, receipt=event['id'])


def run(server, cmd, *, write):
    try:
        if write:
            return restore(server,cmd)
        return inspect(server.db, cmd)
    except store.StoreError:
        raise
    except (BadZipFile, OSError, KeyError, StopIteration, RuntimeError, UnicodeError, ValueError) as exc:
        raise store.StoreError('conflict','无法核对原始备份、回执或副本。请保留现场并检查本机文件。') from exc
