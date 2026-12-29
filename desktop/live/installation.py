"""Offline installation transaction. Only verified package files enter the program slot."""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import tempfile
from uuid import uuid4

import dispatch_queue
import jobs
import maintenance
import store
import workspaces as ws

APP = 'Continuum.app'
INDEX = 'INSTALL.json'
SKILL = 'skills/continuum/SKILL.md'
VERSION = '1.4'


def local(value):
    path = Path(value)
    if (not path.is_absolute() or not path.name or str(path).startswith(("//", "\\"))
            or any(x.casefold() == '.private' or x == '..' or ':' in x or x.endswith((' ', '.'))
                   for x in path.parts[1:])):
        raise ValueError('请选择明确的本机绝对路径。')
    for parent in reversed(path.parents):
        ws.safe(parent, directory=True)
    if path.resolve() != path:
        raise ValueError('请使用真实本机目录，不能使用链接。')
    return path


def read(root, name):
    if not re.fullmatch(r'[\w-][\w.-]*(/[\w-][\w.-]*)*', name) or any(
            p.endswith('.') or (hasattr(os.path, 'isreserved') and os.path.isreserved(p))
            for p in name.split('/')):
        raise ValueError('程序清单包含无效文件名。')
    path = root / name
    for part in reversed(path.relative_to(root).parents):
        ws.safe(root / part, directory=True)
    ws.safe(path, limit=32*1024*1024)
    return path.read_bytes()


def package(root):
    raw = read(root, INDEX)
    index = json.loads(raw)
    files = index['files']
    required = {SKILL, 'Continuum.exe', 'start.cmd', 'desktop/live/launch.py',
                'WINDOWS-SHA256.json', 'CONTINUUM-MANIFEST.json', 'skills/continuum/scripts/workflow.py'}
    if (not isinstance(files, dict) or index['version'] != VERSION or not required <= files.keys()
            or len({n.casefold() for n in files}) != len(files)):
        raise ValueError('请使用同一版完整 Windows 一体包。')
    result = {INDEX: raw}
    for name, digest in files.items():
        if name.split('/')[0] not in ('skills', 'desktop', 'Continuum.exe', 'start.cmd',
                'README.md', '快速开始.txt', 'WINDOWS-SHA256.json', 'CONTINUUM-MANIFEST.json',
                'WebView2Loader.dll', 'Microsoft.Web.WebView2.Core.dll', 'Microsoft.Web.WebView2.WinForms.dll',
                'WebView2-LICENSE.txt', 'WebView2-NOTICE.txt'):
            raise ValueError('程序清单超出安装范围。')
        data = read(root, name)
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError('文件与一体包清单不同，请从可信原包重新解压。' + name)
        result[name] = data
    if ('# Continuum ' + VERSION) not in result[SKILL].decode('utf8').splitlines():
        raise ValueError('Skill 和控制台版本不一致，请恢复同版入口。')
    return result


def binding(slot, records):
    ws.safe(slot, directory=True)
    ws.safe(records, directory=True)
    for part in (slot, records):
        ws.safe(part / '.binding', limit=32)
    key = (records / '.binding').read_bytes()
    if not re.fullmatch(rb'[0-9a-f]{32}', key) or (slot / '.binding').read_bytes() != key:
        raise ValueError('该程序与记录不属于同一安装。')
    if os.path.lexists(slot / 'records'):
        raise ValueError('程序目录出现第二套记录，请先核对归属。')
    return key


def stage(folder, files, key):
    folder.mkdir()
    for name, data in files.items():
        target = folder / name
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open('xb') as out:
            out.write(data)
    (folder / '.binding').write_bytes(key)
    if package(folder) != files:
        raise ValueError('暂存版本回读不一致。')


def create(home, files, backup):
    with tempfile.TemporaryDirectory(dir=home.parent, prefix='continuum-new-') as tmp:
        base = Path(tmp) / 'home'
        records = base / 'records'
        live = records / 'live'
        live.mkdir(parents=True)
        key = uuid4().hex.encode()
        (records / '.binding').write_bytes(key)
        stage(base / APP, files, key)
        target = live / 'control.db'
        if backup:
            folder, digest = backup
            folder = local(folder)
            ws.safe(folder, directory=True)
            maintenance._verify(folder, digest)
            with (folder / 'control.db').open('rb') as source, target.open('xb') as dest:
                import shutil
                shutil.copyfileobj(source, dest)
            if maintenance._hash(target) != digest:
                raise ValueError('备份在复制期间变化。')
        else:
            with closing(store._connect(target)) as db, db:
                store._schema(db, initialize=True)
        with closing(maintenance._read(target, frozen=True)) as db:
            maintenance._check(db, thorough=True)
        base.rename(home)


def update(home, previous=None):
    """Slot rename only. Preserve both slots on errors, including interrupted switches."""
    app, records = home / APP, home / 'records'
    ledger = records / 'live/control.db'
    ws.safe(records, directory=True)
    if previous:
        if not re.fullmatch('saved-[0-9a-f]{32}', previous):
            raise ValueError('请提供该安装的 saved- 回退编号。')
        candidate = home / previous
        binding(candidate, records)
        verified = package(candidate)
        # Only activate a retained program slot with an exact set of ordinary files.
        expected = {candidate / k for k in verified} | {candidate / '.binding'}
        parents = {p for file in expected for p in file.parents if p.is_relative_to(candidate)}
        for folder in parents:
            ws.safe(folder, directory=True)
            if any(item not in expected and item not in parents for item in folder.iterdir()):
                raise ValueError('旧程序目录有未登记内容。保留原件，暂不切换。')
    if not previous or os.path.lexists(app):
        key = binding(app, records)
        if not previous:
            package(app)
    ws.safe(ledger.parent, directory=True)
    maintenance._ordinary(ledger)
    for ext in ('-wal', '-shm', '-journal'):
        side = ledger.with_name(ledger.name+ext)
        if os.path.lexists(side):
            ws.safe(side, limit=maintenance.MAX_DB)
    with jobs._transaction(ledger, write=True) as db:
        maintenance._check(db, thorough=True)
        active = db.execute("SELECT 1 FROM assignments WHERE status IN ('issued','active','returned') LIMIT 1")
        if active.fetchone() or dispatch_queue.busy(db):
            raise ValueError('仍有待办或工作流，请先核对回执。')
        if previous and not os.path.lexists(app):
            candidate.rename(app)
            return None
        if not previous:
            candidate = home / ('stage-' + uuid4().hex)
            stage(candidate, package(ws.ROOT), key)
        old = home / ('saved-' + uuid4().hex)
        app.rename(old)
        try:
            candidate.rename(app)
        except OSError:
            old.rename(app)
            raise
        return old.name


def deploy(directory, *, backup=None, previous=None):
    home = local(directory)
    if home.is_relative_to(ws.ROOT) or ws.ROOT.is_relative_to(home):
        raise ValueError('请从独立解压的一体包操作，目标目录不能包含安装介质。')
    with socket.socket() as lock:
        if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
            lock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            lock.bind(('127.0.0.1', 18769))
        except OSError:
            raise ValueError('请先确认 18769 上的程序，在空闲时停止查看服务再升级。')
        saved = None
        if os.path.lexists(home):
            ws.safe(home, directory=True)
            if backup:
                raise ValueError('迁移只能使用不存在的新目录，原库保持不变。')
            saved = update(home, previous)
        elif previous:
            raise ValueError('回退目标不存在。')
        else:
            create(home, package(ws.ROOT), backup)
    return dict(program=str(home / APP / 'Continuum.exe'), data=str(home / 'records'), rollback=saved)


def diagnose(endpoint, skill=None, workspace=None):
    expected = ws.ROOT / SKILL
    problems = []
    if skill and Path(skill).resolve() != expected:
        problems.append('Skill 指向另一安装。请改用下列同源入口。')
    if workspace and Path(workspace).resolve() != ws.DATA.parent:
        problems.append('记录工作区不同。请先核对项目归属，不要重新建档。')
    if not expected.is_file():
        problems.append('没有同源 Skill。请核对是否仅安装了桌面组件。')
    elif expected.resolve() != expected or '# Continuum 1.4' not in expected.read_text('utf8').splitlines():
        problems.append('Skill 版本或位置不同，请恢复同版目录。')
    if endpoint in ('occupied', 'unknown'):
        problems.append('无法核对服务，请检查占用程序和工作区，勿直接结束进程。')
    return dict(version=VERSION, program=str(ws.ROOT), skill=str(expected), ledger=str(maintenance.DB),
                workspace=maintenance.identity()['workspace'], service=endpoint, port=18769,
                managed=ws.MANAGED, issues=problems)
