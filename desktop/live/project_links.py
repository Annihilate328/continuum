"""Read-only references in the local viewer, separate from executable projects."""
from contextlib import closing, contextmanager
from pathlib import Path
import json
import os
import secrets
import sqlite3
import stat

import jobs
import local_folder
from oversight import require
import store


def _exists(db, name):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()


def entries(db, pid=None):
    if not _exists(db, 'project_links'):
        return []
    rows = db.execute('SELECT * FROM project_links ORDER BY rowid' if pid is None else
                      'SELECT * FROM project_links WHERE id=?', () if pid is None else (pid,))
    return [dict(row, linked=True, status='linked', ledger=str(Path(row['runtime']) / 'records/live/control.db'))
            for row in rows]


@contextmanager
def source(path, root, runtime, expected=None):
    """Open exactly the selected ledger. Never follow reparse points or open it for writing."""
    root = local_folder.folder(root)
    base = Path(local_folder.folder(runtime))
    folder = Path(local_folder.folder(str(base / 'records/live')))
    ledger = folder / 'control.db'
    message = '请选择含有本项目记录的独立 Continuum 程序文件夹。'
    require(ledger != Path(path).absolute() and not os.path.lexists(str(ledger)+'-wal')
            and not os.path.lexists(str(ledger)+'-shm') and not os.path.lexists(str(ledger)+'-journal'),
            '记录库与本机相同或正在写入，请核对后重试。')
    try:
        info = ledger.lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1
                and not getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                and ledger.resolve(strict=True) == ledger, message)
        with ledger.open('rb') as stream:
            header = stream.read(20)
            require(header[:16] == b'SQLite format 3\0' and header[18:20] == b'\x01\x01', message)
        db = store._connect(ledger, readonly=True)
    except (OSError, sqlite3.Error) as exc:
        raise store.StoreError('invalid', message) from exc
    with closing(db):
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        require(store._schema(db) and _exists(db, 'projects'), message)
        p = db.execute('SELECT * FROM projects WHERE root_key=?', (store._path_key(root),)).fetchone()
        require(p and p['status'] in ('active','paused') and Path(p['root']) == Path(root)
                and (not expected or (p['id'], p['created_at']) == (expected['origin'], expected['since'])),
                '记录库中的项目身份不符，或项目已移入回收站。请核对所选目录。')
        yield db, store._project(p)


def change(path, cmd):
    action = cmd.get('action')
    add = action == 'link'
    fields = {'root', 'runtime', 'name'} if add else {'project_id', 'created_at'}
    if action == 'rename-link':
        fields.update(('previous','name'))
    require(action in ('link','rename-link','unlink') and set(cmd) == fields | {'action'}
            and all(type(v) is str for v in cmd.values()), '请核对项目和记录库。')
    if add:
        root = local_folder.folder(cmd['root'].strip())
        runtime = local_folder.folder(cmd['runtime'].strip())
        with source(path, root, runtime) as (_, foreign):
            origin, since = foreign['id'], foreign['created_at']
    if action != 'unlink':
        name = cmd['name'].strip() or (Path(root).name if add else '')
        require(0 < len(name) <= 100 and name.isprintable(), '显示名称需为 1 到 100 个可见字符。')
    with closing(store._connect(path)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        store._schema(db, initialize=add)
        if add:
            db.execute("""CREATE TABLE IF NOT EXISTS project_links(
                id TEXT PRIMARY KEY, name TEXT NOT NULL, root TEXT NOT NULL, runtime TEXT NOT NULL,
                origin TEXT NOT NULL, since TEXT NOT NULL, created_at TEXT NOT NULL)""")
            for entry in entries(db):
                if Path(entry['runtime']) == Path(runtime) and Path(entry['root']) == Path(root):
                    require((origin, since) == (entry['origin'], entry['since']), '关联身份已变化，请先取消原关联。')
                    return dict(project=entry['id'], existing=True)
            pid = 'LINK-' + secrets.token_hex(8)
            db.execute('INSERT INTO project_links VALUES (?,?,?,?,?,?,?)',
                       (pid, name, root, runtime, origin, since, jobs._now()))
        else:
            pid = cmd['project_id']
            link = next(iter(entries(db, pid)), None)
            require(link and cmd['created_at'] == link['created_at'] and
                    cmd.get('previous', link['name']) == link['name'], '关联已变化，请刷新后再试。', 'conflict')
            if action == 'unlink':
                db.execute('DELETE FROM project_links WHERE id=?', (pid,))
            else:
                db.execute('UPDATE project_links SET name=? WHERE id=?', (name, pid))
    return dict(project=pid)


def records(db, project, *, results=False):
    """Scope foreign tasks, receipts and job bodies before decoding them."""
    pid = project['id']
    def rows(table, order='rowid'):
        if _exists(db, table):
            return db.execute(f'SELECT * FROM {table} WHERE project_id=? ORDER BY {order}', (pid,))
        return ()

    events = store.Events(store._event(row) for row in rows('events', 'id'))
    events.settings = store.console_settings(db)
    data = dict(projects=[project], tasks=[store._task(db,row) for row in rows('tasks')],
                events=events,
                flows=[json.loads(row['document']) for row in rows('workflows')],
                queue=[dict(row) for row in rows('dispatch_queue','seq')])
    return data, jobs.read(db, include_results=results, project_id=pid)
