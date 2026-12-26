"""Transactional project and assignment records for the local management service."""

import hashlib
import json
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path


class StoreError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


SCHEMA = (
    """
    CREATE TABLE projects (
        id TEXT PRIMARY KEY, name TEXT NOT NULL, root TEXT NOT NULL,
        root_key TEXT NOT NULL UNIQUE, status TEXT NOT NULL, version INTEGER NOT NULL,
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE tasks (
        project_id TEXT NOT NULL REFERENCES projects(id), id TEXT NOT NULL,
        title TEXT NOT NULL, status TEXT NOT NULL, version INTEGER NOT NULL,
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
        PRIMARY KEY (project_id, id)
    )
    """,
    """
    CREATE TABLE assignments (
        project_id TEXT NOT NULL, task_id TEXT NOT NULL, id TEXT NOT NULL,
        title TEXT NOT NULL, status TEXT NOT NULL, version INTEGER NOT NULL,
        write_paths TEXT NOT NULL, path_keys TEXT NOT NULL,
        thread_id TEXT, model TEXT, reasoning TEXT,
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
        PRIMARY KEY (project_id, task_id, id),
        FOREIGN KEY (project_id, task_id) REFERENCES tasks(project_id, id)
    )
    """,
    """
    CREATE UNIQUE INDEX assignment_thread_lock ON assignments(thread_id)
    WHERE status IN ('issued', 'active') AND thread_id IS NOT NULL
    """,
    """
    CREATE TABLE events (
        id INTEGER PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
        task_id TEXT, assignment_id TEXT, kind TEXT NOT NULL,
        source TEXT NOT NULL, evidence TEXT, status TEXT, version INTEGER,
        observed_at TEXT NOT NULL, recorded_at TEXT NOT NULL,
        request_id TEXT UNIQUE, request_hash TEXT, entity TEXT,
        FOREIGN KEY (project_id, task_id) REFERENCES tasks(project_id, id),
        FOREIGN KEY (project_id, task_id, assignment_id)
            REFERENCES assignments(project_id, task_id, id)
    )
    """,
)

PROJECT_TRANSITIONS = {"active": {"paused"}, "paused": {"active"}}
TASK_TRANSITIONS = {
    "open": {"running", "paused", "cancelled"},
    "running": {"paused", "completed", "cancelled"},
    "paused": {"open", "running", "completed", "cancelled"},
    "blocked": {"running", "completed", "cancelled"},
}
ASSIGNMENT_TRANSITIONS = {
    "issued": {"active", "cancelled"},
    "active": {"returned"},
    "returned": {"accepted", "rejected"},
}


def _json(value):
    try:
        return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True)
    except (TypeError, ValueError, RecursionError) as exc:
        raise StoreError("invalid", "记录须为有效 JSON") from exc


def _text(command, key, *, optional=False):
    value = command.get(key)
    if optional and value is None:
        return None
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise StoreError("invalid", f"{key} 须为非空文本")
    return value.strip()


def _evidence(command, *, required=False):
    evidence = command.get("evidence")
    if evidence is None and not required:
        return None
    if isinstance(evidence, dict) and evidence:
        return evidence
    return _text(command, "evidence")


def _observed_at(command, recorded_at):
    value = _text(command, "observed_at", optional=True)
    if value is None:
        return recorded_at
    try:
        at = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if at.utcoffset() is None:
            raise ValueError("missing offset")
        return at.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    except (ValueError, OverflowError) as exc:
        raise StoreError("invalid", "observed_at 须为带时区的 ISO 8601 时间") from exc


def _connect(path, *, readonly=False):
    target = Path(path).absolute()
    database = target.as_uri() + "?mode=ro" if readonly else str(target)
    db = sqlite3.connect(database, uri=readonly, isolation_level=None, timeout=5)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    return db


def _schema(db, *, initialize=False):
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if version == 1:
        return True
    if version != 0 or db.execute(
        "SELECT 1 FROM sqlite_master WHERE name NOT GLOB 'sqlite_*' LIMIT 1"
    ).fetchone():
        raise StoreError("invalid", "数据库结构版本不受支持")
    if not initialize:
        return False
    for statement in SCHEMA:
        db.execute(statement)
    db.execute("PRAGMA user_version = 1")
    return True


def _find(db, table, **keys):
    where = " AND ".join(f"{key} = ?" for key in keys)
    return db.execute(f"SELECT * FROM {table} WHERE {where}", tuple(keys.values())).fetchone()


def _require(db, table, **keys):
    row = _find(db, table, **keys)
    if row is None:
        raise StoreError("not_found", "指定项目、任务或分工不存在")
    return row


def _project(row):
    result = dict(row)
    del result["root_key"]
    return result


def _assignment(row):
    result = dict(row)
    del result["path_keys"]
    result["write_paths"] = json.loads(result["write_paths"])
    return result


def _event(row):
    result = dict(row)
    del result["entity"]
    del result["request_hash"]
    result["evidence"] = json.loads(result["evidence"]) if result["evidence"] else None
    return result


def _task(db, row):
    result = dict(row)
    result["assignments"] = [
        _assignment(assignment)
        for assignment in db.execute(
            "SELECT * FROM assignments WHERE project_id = ? AND task_id = ? ORDER BY rowid",
            (row["project_id"], row["id"]),
        )
    ]
    return result


class Events(list):
    """The current console switches can outlive the project that set them."""


def console_settings(db):
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='console_settings'").fetchone():
        return {k: (revision, value) for k, revision, value in db.execute(
            'SELECT key,revision,value FROM console_settings')}
    return {}


RECORD_KEYS = {'events': 'id', 'dispatch_queue': 'seq', 'publications': 'id'}


def next_record_id(db, table):
    """Existing databases use SQLite rowids. Never reuse an externally linked id after purge."""
    column = RECORD_KEYS[table]
    floor = console_settings(db).get(table, (0, 0))[0]
    if not floor:
        return None
    current = db.execute(f'SELECT COALESCE(MAX({column}),0) FROM {table}').fetchone()[0]
    return max(floor, current) + 1


def read_events(db):
    rows = Events(_event(row) for row in db.execute("SELECT * FROM events ORDER BY id"))
    rows.settings = console_settings(db)
    return rows


def read(db):
    return {
        "projects": [_project(row) for row in db.execute("SELECT * FROM projects ORDER BY rowid")],
        "tasks": [_task(db, row) for row in db.execute("SELECT * FROM tasks ORDER BY rowid")],
        "events": read_events(db),
    }


def snapshot(path):
    """Return a consistent snapshot without creating or writing the database."""
    empty = {"projects": [], "tasks": [], "events": []}
    if not Path(path).exists():
        return empty
    try:
        with closing(_connect(path, readonly=True)) as db:
            db.execute("BEGIN")
            if not _schema(db):
                return empty
            return read(db)
    except sqlite3.OperationalError as exc:
        _handle_busy(exc)
        raise


def _root(command):
    root = _text(command, "root")
    drive, tail = os.path.splitdrive(root)
    if not os.path.isabs(root) or (os.name == "nt" and (len(drive) != 2 or drive[1] != ":")):
        raise StoreError("invalid", "root 须为本机绝对路径")
    parts = tail.replace("\\", "/").split("/")
    if any(part == ".." or part.rstrip(" .").casefold() == ".private" for part in parts):
        raise StoreError("invalid", "root 含有受限路径")
    if os.name == "nt" and any(
        part != "." and (part.endswith((" ", ".")) or any(char in '<>:"|?*' or ord(char) < 32 for char in part))
        for part in parts
    ):
        raise StoreError("invalid", "root 含有无效的本机路径字符")
    return os.path.normpath(root)


def _path_key(path):
    return os.path.normcase(os.path.normpath(path))


def _write_paths(command, project):
    paths = command.get("write_paths")
    if not isinstance(paths, list):
        raise StoreError("invalid", "write_paths 须为项目相对路径数组")
    normalized = []
    keys = []
    for path in paths:
        if not isinstance(path, str):
            raise StoreError("invalid", "写入范围须为项目相对路径")
        path = path.replace("\\", "/")
        parts = path.split("/")
        if path != "." and any(
            not part or part in {".", ".."} or part.casefold() == ".private"
            or part.endswith((" ", ".")) or any(char in '<>:"|?*' or ord(char) < 32 for char in part)
            for part in parts
        ):
            raise StoreError("invalid", "写入范围须为有效的项目相对路径")
        key = _path_key(os.path.join(project["root_key"], *parts))
        if key in keys:
            raise StoreError("invalid", "写入范围重复")
        keys.append(key)
        normalized.append(path)
    return normalized, keys


def _overlap(first, second):
    try:
        return os.path.commonpath((first, second)) in (first, second)
    except ValueError:
        return False


def _is_schedulable(project, task):
    if project["status"] != "active" or task["status"] not in {"open", "running"}:
        raise StoreError("blocked", "项目或任务当前不能开始分工")


def _version_and_status(command, row, transitions):
    expected = command.get("expected_version")
    if type(expected) is not int or expected < 1:
        raise StoreError("invalid", "expected_version 须为正整数")
    if row["version"] != expected:
        raise StoreError("conflict", "记录版本已变化，请重新读取")
    status = _text(command, "status")
    if status not in transitions.get(row["status"], ()):
        raise StoreError("blocked", "当前状态不允许此流转")
    return status


def _project_change(db, command, action, project_id, at):
    if action == "project.create":
        name = _text(command, "name")
        root = _root(command)
        if db.execute("SELECT 1 FROM projects WHERE status='trashed' AND (id=? OR root_key=?)",
                      (project_id, _path_key(root))).fetchone():
            raise StoreError("conflict", "项目编号或文件夹仍在回收站，请先在项目中心恢复或永久清除记录")
        db.execute(
            "INSERT INTO projects VALUES (?, ?, ?, ?, 'active', 1, ?, ?)",
            (project_id, name, root, _path_key(root), at, at),
        )
    else:
        project = _require(db, "projects", id=project_id)
        status = _version_and_status(command, project, PROJECT_TRANSITIONS)
        db.execute(
            "UPDATE projects SET status = ?, version = version + 1, updated_at = ? WHERE id = ?",
            (status, at, project_id),
        )
    return _project(_require(db, "projects", id=project_id))


def _amend(db, command, project_id, task_id, at):
    """An edit is a new, versioned statement of intent, never an instruction to a running agent."""
    task = _require(db, 'tasks', project_id=project_id, id=task_id)
    expected = command.get('expected_version')
    if type(expected) is not int or expected != task['version']:
        raise StoreError('conflict', '任务版本已变化，请重新打开任务核对。')
    title, goal = _text(command, 'title'), _text(command, 'evidence')
    if (len(title.encode('utf-16-le'))>160 or len(goal.encode('utf-16-le'))>2400
            or any(ord(c)<32 for c in title)):
        raise StoreError('invalid', '任务名最多 80 字且不能换行，目标最多 1,200 字。')
    scope = (project_id, task_id)
    records = db.execute('SELECT kind,evidence FROM events WHERE project_id=? AND task_id=? ORDER BY id',scope).fetchall()
    allowed = {'task.create','task.amend','task.transition','note','control.priority','control.policy','control.model'}
    if (task['status'] not in {'open','running','paused'} or not records
            or not any(row['kind']=='task.create' for row in records)
            or any(row['kind'] not in allowed for row in records)
            or db.execute('SELECT 1 FROM assignments WHERE project_id=? AND task_id=? LIMIT 1',scope).fetchone()
            or (db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='jobs'").fetchone()
                and db.execute('SELECT 1 FROM jobs WHERE project_id=? AND task_id=? LIMIT 1',scope).fetchone())):
        raise StoreError('blocked', '只允许调整尚未派发、未绑定计划或权限的独立任务。可另拟目标，原任务保持不变。')
    last=next((row['evidence'] for row in reversed(records) if row['kind'] in ('task.create','task.amend')),None)
    if task['title']==title and last and json.loads(last)==goal:
        raise StoreError('invalid', '任务名和目标均未变化。')
    db.execute('UPDATE tasks SET title=?, version=version+1, updated_at=? WHERE project_id=? AND id=?',
               (title,at,*scope))


def _task_change(db, command, action, project_id, task_id, at):
    if action == "task.create":
        db.execute(
            "INSERT INTO tasks VALUES (?, ?, ?, 'open', 1, ?, ?)",
            (project_id, task_id, _text(command, "title"), at, at),
        )
    elif action == 'task.amend':
        _amend(db, command, project_id, task_id, at)
    else:
        task = _require(db, "tasks", id=task_id, project_id=project_id)
        if action == "task.correct":
            _evidence(command, required=True)
            status = _version_and_status(command, task, {"completed": {"blocked"}})
        else:
            status = _version_and_status(command, task, TASK_TRANSITIONS)
        from roadmap import guard
        guard(db, project_id, task_id, status)
        if status == "running" and _require(db, "projects", id=project_id)["status"] != "active":
            raise StoreError("blocked", "项目已暂停，不能启动任务")
        if status in {"completed", "cancelled"}:
            _evidence(command, required=True)
            from oversight import validate_closure
            validate_closure(db, dict(command, project_id=project_id, task_id=task_id, status=status))
            if db.execute(
                """SELECT 1 FROM assignments WHERE project_id = ? AND task_id = ?
                AND status IN ('issued', 'active', 'returned') LIMIT 1""",
                (project_id, task_id),
            ).fetchone():
                raise StoreError("blocked", "该任务仍有未处置分工")
        db.execute(
            """UPDATE tasks SET status = ?, version = version + 1, updated_at = ?
            WHERE project_id = ? AND id = ?""",
            (status, at, project_id, task_id),
        )
    return _task(db, _require(db, "tasks", id=task_id, project_id=project_id))


def _assignment_change(db, command, action, project, task, assignment_id, at):
    scope = {"project_id": project["id"], "task_id": task["id"], "id": assignment_id}
    if action == "assignment.create":
        _is_schedulable(project, task)
        paths, keys = _write_paths(command, project)
        if keys:
            for active in db.execute(
                "SELECT path_keys FROM assignments WHERE status IN ('issued', 'active')"
            ):
                if any(_overlap(key, other) for key in keys for other in json.loads(active["path_keys"])):
                    raise StoreError("conflict", "写入范围已由未停写的分工保留")
        db.execute(
            """INSERT INTO assignments VALUES (?, ?, ?, ?, 'issued', 1, ?, ?, ?, ?, ?, ?, ?)""",
            (
                *scope.values(), _text(command, "title"), _json(paths), _json(keys),
                _text(command, "thread_id", optional=True), _text(command, "model", optional=True),
                _text(command, "reasoning", optional=True), at, at,
            ),
        )
    else:
        assignment = _require(db, "assignments", **scope)
        status = _version_and_status(command, assignment, ASSIGNMENT_TRANSITIONS)
        _evidence(command, required=True)
        thread_id = assignment["thread_id"]
        observed_thread = _text(command, "thread_id", optional=True)
        if observed_thread and thread_id != observed_thread and (status != "active" or thread_id is not None):
            raise StoreError("conflict", "宿主线程标识与已登记分工不一致")
        if status == "active":
            _is_schedulable(project, task)
            thread_id = thread_id or observed_thread
            if thread_id is None:
                raise StoreError("invalid", "实际生效须提供宿主线程标识")
        db.execute(
            """UPDATE assignments SET status = ?, version = version + 1, updated_at = ?, thread_id = ?
            WHERE project_id = ? AND task_id = ? AND id = ?""",
            (status, at, thread_id, *scope.values()),
        )
    return _assignment(_require(db, "assignments", **scope))


def _handle_busy(exc):
    code = getattr(exc, "sqlite_errorcode", 0)
    if (code & 255) in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}:
        raise StoreError("conflict", "数据库正忙，请重新读取后重试") from exc


ACTIONS = {
    "task.correct", "task.amend",
    "project.create", "project.transition", "task.create", "task.transition",
    "assignment.create", "assignment.transition", "event.record",
}


def apply(path, command, *, validate=None):
    """Apply one command and append its event in a single SQLite transaction."""
    try:
        with closing(_connect(path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            _schema(db, initialize=True)
            return apply_in(db, command, validate=validate)
    except sqlite3.IntegrityError as exc:
        if exc.sqlite_errorcode in {sqlite3.SQLITE_CONSTRAINT_PRIMARYKEY, sqlite3.SQLITE_CONSTRAINT_UNIQUE}:
            raise StoreError("conflict", "标识、项目路径或在途线程已被占用") from exc
        raise
    except sqlite3.OperationalError as exc:
        _handle_busy(exc)
        raise


def apply_in(db, command, *, validate=None, relay=False):
    """Append within an existing BEGIN IMMEDIATE transaction for grouped changes."""
    if not db.in_transaction:
        raise StoreError("invalid","需要在事务中执行")
    if not isinstance(command, dict):
        raise StoreError("invalid", "命令须为 JSON 对象")
    action = _text(command, "action")
    if action not in ACTIONS:
        raise StoreError("invalid", "未知命令")
    project_id = _text(command, "project_id")
    source = _text(command, "source")
    if action != 'project.create' and db.execute(
            "SELECT 1 FROM projects WHERE id=? AND status='trashed'", (project_id,)).fetchone():
        raise StoreError('blocked', '项目在回收站，请先恢复项目')
    evidence = _evidence(command, required=action == "event.record")
    request_id = _text(command, "request_id", optional=True)
    request_hash = hashlib.sha256(_json(command).encode("utf-8")).hexdigest() if request_id else None
    if request_id:
        prior = _find(db, "events", request_id=request_id)
        if prior is not None:
            if prior["request_hash"] != request_hash:
                raise StoreError("conflict", "请求标识已用于另一条命令")
            return {"entity": json.loads(prior["entity"]), "event": _event(prior)}
    if validate is not None:
        validate(db)
    at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    observed_at = _observed_at(command, at)
    task_id = None
    assignment_id = None
    kind = action
    entity = None
    if action.startswith("project."):
        entity = _project_change(db, command, action, project_id, at)
    else:
        project = _require(db, "projects", id=project_id)
        task_id = _text(command, "task_id", optional=action == "event.record")
        event_kind = _text(command, "kind") if action == "event.record" else None
        if event_kind and event_kind.startswith("native."):
            if not relay or not task_id:
                raise StoreError("blocked", "接管只能使用专用入口。")
        elif task_id and action != "task.create":
            from native_team import guard_writer
            guard_writer(db, project_id, task_id)
        if action.startswith("task."):
            entity = _task_change(db, command, action, project_id, task_id, at)
        elif action.startswith("assignment."):
            task = _require(db, "tasks", id=task_id, project_id=project_id)
            assignment_id = _text(command, "assignment_id")
            entity = _assignment_change(db, command, action, project, task, assignment_id, at)
        else:
            if task_id is not None:
                _require(db, "tasks", id=task_id, project_id=project_id)
            kind = _text(command, "kind")
            if kind in ACTIONS:
                raise StoreError("invalid", "事件类型已由状态命令保留")
    status = entity["status"] if entity is not None else None
    version = entity["version"] if entity is not None else None
    next_id = next_record_id(db, 'events')
    event_id = db.execute(
        """INSERT INTO events (
            id, project_id, task_id, assignment_id, kind, source, evidence, status, version,
            observed_at, recorded_at, request_id, request_hash, entity
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            next_id, project_id, task_id, assignment_id, kind, source, _json(evidence), status, version,
            observed_at, at, request_id, request_hash, _json(entity),
        ),
    ).lastrowid
    return {"entity": entity, "event": _event(_require(db, "events", id=event_id))}
