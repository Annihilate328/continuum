"""Local diagnostics, template previews and exclusive, read-back verified SQLite copies."""
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import sys
import tempfile

import dispatch_queue
import jobs
import store
import startup_status
import workspaces as ws
from oversight import require


HERE = Path(__file__).resolve().parent
DB = ws.ROOT / 'records/live/control.db'
SCHEMA = 'continuum-local-backup-1'
MAX_DB = 1024 * 1024 * 1024


def stamp():
    return datetime.now(timezone.utc).isoformat()


def identity():
    # No project paths, account information, database content, or action credentials.
    return dict(service='Continuum', workspace=ws.digest(os.path.normcase(str(ws.ROOT)).encode('utf-8')))


def _ordinary(path):
    info=path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_nlink==1
            and not getattr(info,'st_file_attributes',0)&stat.FILE_ATTRIBUTE_REPARSE_POINT
            and 0<info.st_size<=MAX_DB, '只支持普通本机数据库文件。')
    return info.st_size


def _hash(path):
    _ordinary(path)
    with path.open('rb') as fp:
        return hashlib.file_digest(fp,'sha256').hexdigest()


def _read(path, *, frozen=False):
    _ordinary(path)
    suffix='?mode=ro&immutable=1' if frozen else '?mode=ro'
    return sqlite3.connect(path.as_uri()+suffix, uri=True, timeout=4)


def _check(db, *, thorough=False):
    db.execute('PRAGMA query_only=ON')
    sql='PRAGMA integrity_check' if thorough else 'PRAGMA quick_check'
    require(db.execute('PRAGMA user_version').fetchone()[0]==1 and db.execute(sql).fetchall()==[('ok',)]
            and not db.execute('PRAGMA foreign_key_check').fetchone(),
            '管理库结构或完整性需要核对，未继续。')
    fields=('events','tasks','projects','workflows','jobs')
    tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    require(set(fields[:3])<=tables, '没有有效的本机管理记录。')
    return {k:db.execute('SELECT count(*) FROM '+k).fetchone()[0] if k in tables else 0 for k in fields}


def _validate_id(ident):
    require(type(ident) is str and re.fullmatch('[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}',ident),
            '请选择本机维护页登记的备份。','invalid')


def _lookup(root, ident, *, create=False):
    _validate_id(ident)
    return ws.directory(DB.parent/root/ident,create=create)


def _meta(path):
    v=json.loads(ws.read(path/'manifest.json'))
    require(type(v) is dict and set(v)=={'schema','id','sha256','at','size','counts'}
            and v['schema']==SCHEMA and v['id']==path.name and type(v['at']) is str
            and re.fullmatch(r'[0-9T:.\-+Z]{19,42}',v['at'])
            and type(v['sha256']) is str and re.fullmatch('[0-9a-f]{64}',v['sha256'])
            and type(v['counts']) is dict and set(v['counts'])=={'events','tasks','projects','workflows','jobs'}
            and all(type(n) is int and n>=0 for n in v['counts'].values())
            and v['size']==_ordinary(path/'control.db'), '备份清单与文件不符。')
    return v


def _verify(path, digest):
    v=_meta(path)
    raw=path/'control.db'
    require(v['sha256']==digest==_hash(raw),'内容与原始备份不符，停止恢复。','conflict')
    with closing(_read(raw,frozen=True)) as db:
        require(_check(db,thorough=True)==v['counts'], '备份条目数与原件不同。')
    return v


def _idle(dbpath):
    with jobs._transaction(dbpath) as db:
        require(not dispatch_queue.busy(db), '仍有未处理回合、权限或协作，结束后再备份。')


def backup(ident, *, fresh=False):
    """Publish a complete pair or reuse the latest verified snapshot, including WAL changes."""
    _validate_id(ident)
    require(type(fresh) is bool, '备份选项无效。', 'invalid')
    ws.directory(DB.parent)
    size=_ordinary(DB)
    # Serialize offline writers as well as the viewer. Copy via a separate read-only handle.
    with jobs._transaction(DB, write=True) as guard:
        require(not dispatch_queue.busy(guard), '仍有未处理回合、权限或协作，结束后再备份。')
        folder=ws.directory(DB.parent/'backups',create=True)
        target=folder/ident
        receipt=folder/'.receipts'/(ident+'.json')
        if os.path.lexists(receipt.parent):
            ws.directory(receipt.parent)
            if os.path.lexists(receipt):
                saved=json.loads(ws.read(receipt))
                previous=_verify(_lookup('backups',saved['id']),saved['sha256'])
                return dict(previous,reused=True,checked=saved['checked'])
        if os.path.lexists(target):
            path=_lookup('backups',ident)
            return dict(_verify(path,_meta(path)['sha256']),reused=True,checked=stamp())
        require(shutil.disk_usage(folder).free>size*2+4*1024*1024, '本机空间不足。')
        with tempfile.TemporaryDirectory(dir=folder,prefix='.snapshot-') as tmp:
            path=ws.directory(Path(tmp)/ident,create=True)
            file=path/'control.db'
            with closing(_read(DB)) as source, closing(sqlite3.connect(file)) as dest:
                source.backup(dest)
            digest=_hash(file)
            if not fresh:
                items,_=_list()
                if items and items[0]['sha256']==digest:
                    try:
                        previous=_verify(_lookup('backups',items[0]['id']),digest)
                    except (OSError, ValueError, sqlite3.Error):
                        pass  # Never discard the new copy on the strength of a manifest alone.
                    else:
                        # Replay the same request against the same snapshot even if the live DB changes.
                        saved=dict(id=previous['id'],sha256=digest,checked=stamp())
                        ws.publish_bytes(receipt,json.dumps(saved).encode())
                        return dict(previous,reused=True,checked=saved['checked'])
            with closing(_read(file,frozen=True)) as db:
                counts=_check(db,thorough=True)
            meta=dict(id=ident,schema=SCHEMA,at=stamp(),counts=counts,sha256=digest,size=_ordinary(file))
            with (path/'manifest.json').open('x',encoding='utf-8') as out:
                json.dump(meta,out,sort_keys=True)
            path.rename(target)
            return dict(_verify(_lookup('backups',ident),digest),reused=False,checked=stamp())


def recover(ident, digest, *, missing=False):
    folder=_lookup('backups',ident)
    meta=_verify(folder,digest)
    if missing:
        # Offline CLI only. Never replace a live database or attach old execution rights.
        require(not any(os.path.lexists(DB.parent/key) for key in
                    ('control.db','control.db-wal','control.db-shm','control.db-journal','access.json','usage.json')),
                '检测到原库、日志、授权或计量文件。只允许恢复到空白管理目录。')
        destination=DB
    else:
        parent=_lookup('restored',ident,create=True)
        destination=parent/'control.db'
        require(all(f.name=='control.db' for f in parent.iterdir()),'副本目录中有其他文件，保留现场。')
    if missing or not destination.exists():
        # Validate the complete copy before making it visible as control.db.
        with tempfile.TemporaryDirectory(dir=destination.parent,prefix='.restore-') as tmp:
            stage=Path(tmp)/'control.db'
            with (folder/'control.db').open('rb') as source,stage.open('xb') as out:
                shutil.copyfileobj(source,out)
                out.flush()
                os.fsync(out.fileno())
            require(_hash(stage)==digest, '备份在复制时发生变化，停止恢复。','conflict')
            with closing(_read(stage,frozen=True)) as db:
                require(_check(db,thorough=True)==meta['counts'],'暂存数据与备份不符。')
            ws.directory(destination.parent)
            if missing:
                require(not any(os.path.lexists(DB.parent/key) for key in
                          ('control.db-wal','control.db-shm','control.db-journal','access.json','usage.json')),
                        '管理目录状态变化，暂存副本未启用。')
            if os.name=='nt':
                stage.rename(destination)  # Windows rename refuses an existing destination.
            else:
                os.link(stage,destination)
    require(_hash(destination)==digest, '已有副本或文件发生变化。未覆盖已有文件。','conflict')
    with closing(_read(destination,frozen=True)) as db:
        require(_check(db,thorough=True)==meta['counts'], '恢复后的数据与备份不符。')
    return dict(**meta,target=destination.relative_to(ws.ROOT).as_posix(),checked=stamp())


def _list():
    folder=DB.parent/'backups'
    if not folder.exists():
        return [],0
    items=[]
    bad=0
    for path in ws.directory(folder).iterdir():
        if path.name.startswith('.'):
            continue
        try:
            item=_meta(_lookup('backups',path.name))
            items.append(item)
        except (ValueError,KeyError,TypeError,OSError,RecursionError):
            bad+=1
    return sorted(items,key=lambda x:x['at'],reverse=True),bad


def _template(server):
    import template_access
    if not template_access.trusted(server.db,server.access) or not DB.is_file():
        return None,None
    with jobs._transaction(DB) as db:
        data=dispatch_queue.data_in(db)
        pid=server.access.get('project_id')
        policy=template_access.policies(data).get(pid)
        if not policy:
            return None,None
        t=template_access.template(data,pid)
        if template_access.active(data).get(pid):
            return None,None
        return t,policy


def _in_path(executables):
    """Discover a local entry point, without running it or looking up an account."""
    for value in os.get_exec_path():
        folder=Path(value.strip('"'))
        if (not folder.is_absolute() or '.private' in str(folder).casefold()
                or folder.is_relative_to(ws.ROOT)
                or os.name=='nt' and not re.fullmatch('[a-zA-Z]:',folder.drive)):
            continue
        for name in executables:
            try:
                exe=folder/name
                if (exe.is_file() and not exe.is_symlink() and
                        not exe.resolve().is_relative_to(ws.ROOT) and os.access(exe,os.X_OK)):
                    return True
            except (OSError, ValueError):
                continue
    return False


def tools(server=None):
    import git_workspace
    import preset_checks
    import template_access
    try:
        git_workspace._exe(ws.ROOT)
        git_ok=True
    except (OSError,ValueError):
        git_ok=False
    js=preset_checks.NODE.is_file()
    linked=bool(server and template_access.trusted(server.db,server.access)
                and Path(server.access.get('exe','')).is_file())
    found=linked or _in_path(('codex.exe','codex.cmd') if os.name=='nt' else ('codex',))
    return [
        ('git','Git',git_ok,'已找到本机 Git。没有连接远端。' if git_ok else '未定位到本机 Git，仍可登记项目。'),
        ('node','JavaScript 预设检查',js,'找到预设检查实际使用的 Node.js。' if js else '未找到配套的 Node.js。相关文件不能使用自动语法检查。'),
        ('codex','Codex 程序',found,'已找到程序入口。未启动或检查登录。' if found else '未在可检查的位置发现程序，仍可手工管理任务。'),
        ('host','Codex 执行入口',linked,'已配置本机入口。未检查登录，实际派发仍需逐任务授权。' if linked else
         '尚未接入本机执行入口。仍可登记项目与管理任务。' if server else '请在控制台的本机维护中核对项目执行入口。')
    ]


def summary(server, files):
    items=[]
    def item(key,label,status,text,required=True):
        items.append(dict(id=key,label=label,status=status,text=text,required=required))
    item('loopback','本机管理服务','ok','只监听 127.0.0.1 · '+str(server.server_port))
    item('python','Python','ok' if sys.version_info>=(3,11) else 'fail',
         sys.version.split()[0]+' · 建议 3.11 或更高')
    item('sqlite','SQLite 引擎','ok',sqlite3.sqlite_version)
    complete=0
    for name,_ in files.values():
        try:
            path=HERE/name if name!='../icons.js' else HERE.parent/'icons.js'
            ws.directory(path.parent)
            ws.safe(path)
            complete+=1
        except (OSError,ValueError):
            pass
    item('web','控制台资源','ok' if complete==len(files) else 'fail',
         f'{complete} / {len(files)} 个本机资源可读')
    local=Path(server.db)==DB
    ready=False
    counts={}
    if not Path(server.db).exists() or Path(server.db).stat().st_size==0:
        item('database','管理数据库','ok','首次使用，登记项目后建立本机记录。')
    else:
        try:
            with closing(_read(Path(server.db))) as db:
                counts=_check(db)
            item('database','管理数据库','ok','快速检查与外键检查通过 · '+str(counts['projects'])+' 个项目')
            ready=local
        except (sqlite3.Error,OSError,ValueError):
            item('database','管理数据库','fail','请保留原件，核对管理库与本机备份。')
    for key,label,available,text in tools(server):
        item(key,label,'ok' if available else 'unknown',text,False)
    profile=revision=None
    if ready:
        try:
            import template_migration
            t,policy=_template(server)
            if t:
                revision=t['revision']
                if t['value']:
                    profile=template_migration.export_profile(t['value'])
        except (ValueError, TypeError, OSError, sqlite3.Error):
            profile=None
    backups,bad=[],0
    if local:
        try:
            backups,bad=_list()
        except (OSError,ValueError):
            bad+=1
    coverage=None
    if ready:
        import backup_health
        coverage=backup_health.diagnose(server)
    return dict(at=stamp(),items=items,coverage=coverage,startup=startup_status.summarize(items),counts=counts,can_backup=ready,backups=backups,
                unavailable=bad,profile=profile,revision=revision)


def command(server,cmd):
    with server.gate:
        require(Path(server.db)==DB,'此操作仅允许在本机正式管理目录使用。')
        ws.directory(DB.parent)
        action=cmd.get('action')
        try:
            if action in ('release.check','release.create'):
                import local_release
                return local_release.command(server,cmd)
            if action=='protect':
                import backup_health
                return backup_health.protect(server,cmd)
            if action=='backup' and set(cmd)-{'fresh'}=={'action','id'}:
                return backup(cmd['id'],fresh=cmd.get('fresh',False))
            if action=='recover' and set(cmd)=={'action','id','sha256'}:
                _idle(DB)
                return recover(cmd['id'],cmd['sha256'])
            if action=='preview' and set(cmd)=={'action','profile','revision'}:
                import creation_files
                import template_access
                import template_migration
                t,policy=_template(server)
                require(t and type(cmd['revision']) is int and t['revision']==cmd['revision'],
                        '无可用项目授权、模板已有变化或任务尚未结束。','conflict')
                require(type(cmd['profile']) is str and 0<len(cmd['profile'])<=12000,
                        '请粘贴一个本机模板。','invalid')
                value=template_migration.import_profile(creation_files.parse(cmd['profile']))
                template_access.baselines(value,policy)
                return dict(project_id=server.access['project_id'],revision=t['revision'],value=value)
        except store.StoreError:
            raise
        except (KeyError,TypeError,ValueError,RecursionError) as exc:
            raise store.StoreError('invalid','模板或备份格式不符。只接收无重复键、无额外字段的对应版本。') from exc
        except (OSError,sqlite3.Error) as exc:
            raise store.StoreError('conflict','无法核对本机数据。请保留现场，检查空间、权限和文件状态。') from exc
        raise store.StoreError('invalid','未知维护请求')
