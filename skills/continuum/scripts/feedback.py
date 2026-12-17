"""Local one-message slots for enrolled workers. No background process or host calls."""
from contextlib import closing, contextmanager
import hashlib
import json
import sqlite3

import handoff


def store(root, create=False):
    directory = handoff.ledger_path(root, create).parent
    path = directory / "feedback.sqlite3"
    if path.is_symlink() or path.resolve() != path:
        raise ValueError("invalid feedback location")
    try:
        info = path.stat()
    except FileNotFoundError:
        if not create:
            return None
    else:
        if not path.is_file() or info.st_nlink != 1:
            raise ValueError("invalid feedback file")
    return path.as_uri()


def address(root, record, token):
    return handoff.hook_digest(root, record, token)


@contextmanager
def transaction(root):
    with closing(sqlite3.connect(store(root, True) + "?mode=rwc", uri=True, timeout=2)) as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS inbox(slot TEXT PRIMARY KEY, seq INTEGER, body TEXT)")
        yield db
        db.commit()


def post(root, record, event, recheck):
    body = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
    if len(body.encode()) > 8192:
        raise ValueError("shorten feedback")
    slot = address(root, record, event["token"])
    with transaction(root) as db:
        recheck()
        # A committed checkpoint may have survived an interrupted queue cleanup.
        row = db.execute("""INSERT INTO inbox VALUES (?,?,?) ON CONFLICT(slot) DO UPDATE
                            SET seq=excluded.seq, body=excluded.body WHERE seq < excluded.seq""",
                         (slot, event["seq"], body))
        if row.rowcount != 1:
            raise ValueError("feedback already pending")
    return hashlib.sha256(body.encode()).hexdigest()


@contextmanager
def before_update(root, record, runs):
    """Prevent a new post between the final inbox check and an incompatible record update."""
    if not runs:
        yield
        return
    with transaction(root) as db:
        for run in runs:
            slot = address(root, record, run["token"])
            if db.execute("SELECT 1 FROM inbox WHERE slot=? AND seq=?",
                          (slot, run["seq"] + 1)).fetchone():
                raise ValueError("collect pending feedback first")
        yield


def waiting(root, record, runs):
    if not runs:
        return {}
    path = store(root)
    if path is None:
        return {}
    result = {}
    with closing(sqlite3.connect(path + "?mode=ro", uri=True, timeout=2)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='inbox'").fetchone():
            return {}
        for key, run in runs.items():
            slot = address(root, record, run["token"])
            row = db.execute("SELECT body FROM inbox WHERE slot=? AND seq=?",
                             (slot, run["seq"] + 1)).fetchone()
            if row:
                result[key] = (hashlib.sha256(row[0].encode()).hexdigest(), json.loads(row[0]))
    return result


def consumed(root, record, event):
    slot = address(root, record, event["token"])
    with closing(sqlite3.connect(store(root) + "?mode=rw", uri=True, timeout=2)) as db:
        db.execute("DELETE FROM inbox WHERE slot=? AND seq=?", (slot, event["seq"]))
        db.commit()
