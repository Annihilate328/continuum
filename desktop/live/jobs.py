"""Durable execution reservations in the local management database."""

import hashlib
import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path

from store import StoreError, _handle_busy, _json, _text
from oversight import MAX_PARALLEL


SCHEMA = (
    """
    CREATE TABLE IF NOT EXISTS jobs (
        request_id TEXT PRIMARY KEY, request_hash TEXT NOT NULL,
        project_id TEXT NOT NULL, task_id TEXT NOT NULL, expected_version INTEGER NOT NULL,
        model TEXT NOT NULL, status TEXT NOT NULL,
        thread_id TEXT, turn_id TEXT, progress TEXT, result TEXT,
        used INTEGER, cached INTEGER, input_tokens INTEGER, output_tokens INTEGER,
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
        FOREIGN KEY (project_id, task_id) REFERENCES tasks(project_id, id)
    )
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS jobs_task_inflight ON jobs (project_id,task_id)
    WHERE status IN ('queued', 'starting', 'running', 'unknown')
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS jobs_unique_turn ON jobs (thread_id, turn_id)
    WHERE turn_id IS NOT NULL
    """,
    """
    CREATE TABLE IF NOT EXISTS job_receipts (
        request_id TEXT NOT NULL REFERENCES jobs(request_id),
        kind TEXT NOT NULL CHECK(kind IN ('sandbox','thread','started','finished')),
        observed_at TEXT NOT NULL,
        detail TEXT NOT NULL,
        PRIMARY KEY(request_id,kind)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS job_delivery (
        request_id TEXT PRIMARY KEY REFERENCES jobs(request_id),
        reserved_at TEXT NOT NULL, sending_at TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS job_context (
        request_id TEXT PRIMARY KEY REFERENCES jobs(request_id),
        observed_at TEXT NOT NULL, last_tokens INTEGER NOT NULL, window INTEGER NOT NULL
    )
    """,
)

TRANSITIONS = {
    "queued": {"starting", "failed", "unknown"},
    "starting": {"running", "failed", "unknown"},
    "running": {"completed", "failed", "unknown"},
    "unknown": {"running", "completed", "failed"},
    "completed": set(),
    "failed": set(),
}
REQUEST_FIELDS = {"request_id", "project_id", "task_id", "expected_version", "instruction", "model"}
TOKEN_FIELDS = {"used", "cached", "input_tokens", "output_tokens"}
UPDATE_FIELDS = TOKEN_FIELDS | {"status", "thread_id", "turn_id", "progress", "result"}
PUBLIC_FIELDS = """
    request_id, project_id, task_id, expected_version, model, status, thread_id, turn_id,
    progress, result, used, cached, input_tokens, output_tokens, created_at, updated_at
"""


def _now():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


@contextmanager
def _transaction(path, *, write=False):
    target = Path(path).absolute()
    mode = "rw" if write else "ro"
    try:
        connection = sqlite3.connect(
            target.as_uri() + "?mode=" + mode, uri=True, isolation_level=None, timeout=5,
        )
        with closing(connection) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version != 1 and (write or version != 0):
                raise StoreError("invalid", "执行需要已初始化的管理数据库")
            yield db
    except sqlite3.IntegrityError as exc:
        if exc.sqlite_errorcode in {sqlite3.SQLITE_CONSTRAINT_PRIMARYKEY, sqlite3.SQLITE_CONSTRAINT_UNIQUE}:
            raise StoreError("conflict", "已有执行在途，或执行标识已被占用") from exc
        raise
    except sqlite3.OperationalError as exc:
        _handle_busy(exc)
        if exc.sqlite_errorcode == sqlite3.SQLITE_CANTOPEN and not target.is_file():
            raise StoreError("not_found", "管理数据库不存在") from exc
        raise


def _get_job(db, request_id):
    return db.execute(
        f"SELECT {PUBLIC_FIELDS} FROM jobs WHERE request_id = ?", (request_id,),
    ).fetchone()


def _public(row):
    job = dict(row)
    for key in ("progress", "result"):
        if job[key] is not None:
            job[key] = json.loads(job[key])
    return job


def _is_schedulable(db, project_id, task_id, expected_version):
    row = db.execute(
        """SELECT p.status AS project_status, t.status AS task_status, t.version
        FROM projects AS p JOIN tasks AS t ON t.project_id = p.id
        WHERE p.id = ? AND t.id = ?""",
        (project_id, task_id),
    ).fetchone()
    if row is None:
        raise StoreError("not_found", "指定项目或任务不存在")
    if row["version"] != expected_version:
        raise StoreError("conflict", "任务版本已变化，请重新读取")
    if row["project_status"] != "active" or row["task_status"] != "running":
        raise StoreError("blocked", "项目须启用且任务须处于运行阶段")


def install(db):
    for statement in SCHEMA:
        db.execute(statement)
    # Install the narrower unique index before retiring the old global constraint.
    db.execute('DROP INDEX IF EXISTS jobs_single_inflight')


def migrate(path):
    if not Path(path).is_file():
        return
    with _transaction(path, write=True) as db:
        install(db)


def reserve(path, command, *, admit):
    """Reserve a running task once. Only a newly created reservation may launch."""
    if not isinstance(command, dict) or command.keys() != REQUEST_FIELDS:
        raise StoreError("invalid", "执行命令字段不完整或含未知字段")
    request_id = _text(command, "request_id")
    project_id = _text(command, "project_id")
    task_id = _text(command, "task_id")
    model = _text(command, "model")
    _text(command, "instruction")
    expected_version = command["expected_version"]
    if type(expected_version) is not int or expected_version < 1:
        raise StoreError("invalid", "expected_version 须为正整数")
    try:
        request_hash = hashlib.sha256(_json(command).encode("utf-8")).hexdigest()
    except UnicodeError as exc:
        raise StoreError("invalid", "执行命令含无效文本") from exc

    with _transaction(path, write=True) as db:
        install(db)
        prior = db.execute("SELECT request_hash FROM jobs WHERE request_id = ?", (request_id,)).fetchone()
        if prior is not None:
            if prior["request_hash"] != request_hash:
                raise StoreError("conflict", "请求标识已用于另一条执行命令")
            return _public(_get_job(db, request_id)), False

        _is_schedulable(db, project_id, task_id, expected_version)
        active=db.execute("SELECT status FROM jobs WHERE status IN ('queued','starting','running','unknown')").fetchall()
        if len(active)>=MAX_PARALLEL or any(r['status']=='unknown' for r in active):
            raise StoreError('blocked','并发已满或有未确认执行')
        admit(db)
        at = _now()
        db.execute(
            """INSERT INTO jobs (
                request_id, request_hash, project_id, task_id, expected_version, model,
                status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, 'queued', ?, ?)""",
            (request_id, request_hash, project_id, task_id, expected_version, model, at, at),
        )
        db.execute("INSERT INTO job_delivery(request_id,reserved_at) VALUES (?,?)",(request_id,at))
        return _public(_get_job(db, request_id)), True


# The sender, exclusive recovery and the read-only continuity report must
# agree. Missing legacy delivery rows and contradictory receipts fail closed.
UNSENT = """
    d.reserved_at=j.created_at AND d.sending_at IS NULL AND j.turn_id IS NULL
    AND j.result IS NULL AND j.used IS NULL AND j.cached IS NULL
    AND j.input_tokens IS NULL AND j.output_tokens IS NULL
    AND NOT EXISTS (SELECT 1 FROM job_receipts r WHERE r.request_id=j.request_id
                    AND r.kind IN ('started','finished'))
"""


def mark_sending(path, request_id, thread_id):
    """Claim the only send attempt. Persist this before touching the pipe."""
    with _transaction(path, write=True) as db:
        row = _get_job(db, request_id)
        if not row or not thread_id or row['status']!='starting' or row['thread_id']!=thread_id:
            raise StoreError('conflict','下达记录已变化，禁止发送')
        _is_schedulable(db,row['project_id'],row['task_id'],row['expected_version'])
        if not db.execute(f"""SELECT 1 FROM jobs j JOIN job_delivery d USING(request_id)
                              WHERE j.request_id=? AND {UNSENT}""", (request_id,)).fetchone():
            raise StoreError('conflict','发送记录不完整或已有回执，禁止重发')
        updated = db.execute("""UPDATE job_delivery SET sending_at=?
                                WHERE request_id=? AND sending_at IS NULL""",(_now(),request_id))
        if updated.rowcount!=1:
            raise StoreError('conflict','没有唯一的新预留，禁止重发')


def recover(path):
    """Called only at startup after binding the service's exclusive loopback port."""
    if not Path(path).is_file():
        return
    with _transaction(path, write=True) as db:
        install(db)
        entries=db.execute(f"""SELECT j.request_id,j.status,({UNSENT}) AS unsent
                              FROM jobs j LEFT JOIN job_delivery d USING(request_id)
                              WHERE j.status IN ('queued','starting','running')""").fetchall()
        for j in entries:
            # Legacy entries without a delivery record cannot prove non-delivery.
            unsent = j['unsent'] and j['status'] in ('queued', 'starting')
            message=('服务在发送前停止，未发送回合。' if unsent else
                     '服务中断，尚未确认回合状态。未自动重发。')
            db.execute("UPDATE jobs SET status=?,progress=?,updated_at=? WHERE request_id=?",
                       ('failed' if unsent else 'unknown',_json(message),_now(),j['request_id']))


def _has_jobs(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'jobs'").fetchone()


def update(path, request_id, *, receipt=None, context=None, **fields):
    """Record control-side progress, measured token counts, or a host state transition."""
    request_id = _text({"request_id": request_id}, "request_id")
    if not fields or fields.keys() - UPDATE_FIELDS:
        raise StoreError("invalid", "执行更新字段缺失或含未知字段")
    with _transaction(path, write=True) as db:
        row = _get_job(db, request_id) if _has_jobs(db) else None
        if row is None:
            raise StoreError("not_found", "指定执行请求不存在")
        status = _text(fields, "status") if "status" in fields else row["status"]
        if status != row["status"] and status not in TRANSITIONS[row["status"]]:
            raise StoreError("blocked", "当前执行状态不允许此流转")
        if row["status"] == "queued" and status == "starting":
            _is_schedulable(db, row["project_id"], row["task_id"], row["expected_version"])
        if "status" in fields:
            fields["status"] = status

        for key in ("thread_id", "turn_id"):
            if key in fields:
                fields[key] = _text(fields, key, optional=True)
                if row[key] is not None and fields[key] != row[key]:
                    raise StoreError("conflict", "已绑定的宿主标识不能更换")
        thread_id = fields.get("thread_id", row["thread_id"])
        turn_id = fields.get("turn_id", row["turn_id"])
        if (turn_id and not thread_id) or (
            status in {"running", "completed"} and not (thread_id and turn_id)
        ):
            raise StoreError("invalid", "执行生效须绑定宿主线程和回合")

        for key in TOKEN_FIELDS & fields.keys():
            value = fields[key]
            if value is None:
                fields[key] = row[key]
                continue
            if type(value) is not int or not 0 <= value < 2**63:
                raise StoreError("invalid", f"{key} 须为非负整数或空值")
            if row[key] is not None and value < row[key]:
                raise StoreError("conflict", "执行计量不能倒退")
        for key in ("progress", "result"):
            if key in fields and fields[key] is not None:
                fields[key] = _json(fields[key])
        fields["updated_at"] = _now()
        setters = ", ".join(f"{key} = ?" for key in fields)
        db.execute(f"UPDATE jobs SET {setters} WHERE request_id = ?", (*fields.values(), request_id))
        if receipt is not None:
            kind, details = receipt
            db.execute("INSERT INTO job_receipts VALUES (?,?,?,?)",
                       (request_id,kind,fields['updated_at'],_json(details)))
        if context is not None:
            last, window = context
            if type(last) is int and type(window) is int and 0 <= last < 2**63 and 0 < window < 2**63:
                db.execute("""INSERT INTO job_context VALUES (?,?,?,?)
                              ON CONFLICT(request_id) DO UPDATE SET observed_at=excluded.observed_at,
                              last_tokens=excluded.last_tokens,window=excluded.window""",
                           (request_id,fields['updated_at'],last,window))
        return _public(_get_job(db, request_id))


def snapshot(path):
    """Read execution metadata. An unused database has no reservations."""
    if not Path(path).is_file():
        return []
    with _transaction(path) as db:
        if db.execute("PRAGMA user_version").fetchone()[0] == 0:
            return []
        if not _has_jobs(db):
            return []
        return read(db)


def read(db, *, include_results=True, project_id=None, task_id=None):
    if not _has_jobs(db):
        return []
    fields = PUBLIC_FIELDS if include_results else PUBLIC_FIELDS.replace(
        'result,', """CASE WHEN result IS NULL OR result IN ('null','""','') THEN NULL ELSE 'true' END AS result,""")
    args = (project_id,) if project_id is not None else ()
    scope = ' WHERE project_id=?' if args else ''
    if task_id is not None:
        if not project_id:
            raise ValueError('A task belongs to a specific project')
        args += (task_id,)
        scope += ' AND task_id=?'
    children = f' WHERE request_id IN (SELECT request_id FROM jobs{scope})' if args else ''
    entries = {row['request_id']:dict(_public(row),receipts={})
               for row in db.execute(f"SELECT {fields} FROM jobs{scope} ORDER BY rowid", args)}
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='job_receipts'").fetchone():
        for row in db.execute("SELECT * FROM job_receipts" + children + " ORDER BY rowid", args):
            entries[row['request_id']]['receipts'][row['kind']] = dict(
                at=row['observed_at'], **json.loads(row['detail']))
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='job_delivery'").fetchone():
        for row in db.execute("SELECT * FROM job_delivery" + children +
                              (" AND" if args else " WHERE") + " sending_at IS NOT NULL", args):
            entries[row['request_id']]['receipts']['sending'] = {'at':row['sending_at']}
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='job_context'").fetchone():
        for row in db.execute("SELECT * FROM job_context" + children, args):
            entries[row['request_id']]['context'] = dict(at=row['observed_at'],last=row['last_tokens'],
                                                         window=row['window'])
    return list(entries.values())
