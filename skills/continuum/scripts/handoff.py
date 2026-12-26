"""Measure one local thread and coordinate a same-directory Codex handoff.

The active desktop Agent owns the thread tools. This helper never sends prompts,
starts jobs or changes Codex settings. Keep the coordination database local.
"""
import argparse
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path
import sqlite3
import sys
import time
import uuid

# The desktop recipient can use the same isolated interpreter flags as both hooks.
if sys.flags.isolated:
    sys.path.append(str(Path(__file__).resolve().parent))
from context_meter import sample

ACCEPT_TTL = 30 * 60


def thread_id(value):
    if not value or value != str(uuid.UUID(value)):
        raise ValueError("invalid thread")
    return value


def timestamp(stamp):
    return datetime.fromisoformat(stamp.replace("Z", "+00:00"))


def fresh(stamp):
    return -30 <= (datetime.now(timezone.utc) - timestamp(stamp)).total_seconds() <= 600


def check(sid, threshold, transcript=None, *, audit=False, turn=None):
    try:
        data = sample(sid, transcript, turn=turn)
        if not fresh(data["observed_at"]) or not 0 <= data["used"] <= data["window"]:
            raise ValueError("stale sample")
    except (ValueError, TypeError, OSError, OverflowError) as exc:
        return ({"action": "unavailable", "detail": getattr(exc, "stage", "reading")}
                if audit else {"action": "unavailable"})
    action = "handoff" if data["used"] * 100 >= data["window"] * threshold else "monitor"
    return dict(data, action=action, threshold=threshold)


def read_checkpoint(root, name):
    """Read one stable, project-local progress record without following aliases."""
    if Path(name).anchor or ".." in Path(name).parts or any(
        part.rstrip(" .").lower() in {".private", ".git", ".pw-handoff"}
        for part in Path(name).parts
    ):
        raise ValueError("invalid checkpoint")
    path = (root / name).resolve(strict=True)
    if path != root / name or not path.is_relative_to(root) or not path.is_file():
        raise ValueError("invalid checkpoint")
    before = path.stat()
    if before.st_nlink != 1 or before.st_size > 1048576:
        raise ValueError("invalid checkpoint")
    with path.open("rb") as stream:
        if not os.path.samestat(before, os.fstat(stream.fileno())):
            raise ValueError("checkpoint replaced")
        data = stream.read(1048577)
    after = path.stat()
    if (not os.path.samestat(before, after) or before.st_mtime_ns != after.st_mtime_ns
            or not before.st_size == after.st_size == len(data) or after.st_nlink != 1):
        raise ValueError("checkpoint changed")
    if not data.strip():
        raise ValueError("empty checkpoint")
    return path.relative_to(root).as_posix(), data


def fingerprint(root, name):
    name, data = read_checkpoint(root, name)
    return name, hashlib.sha256(data).hexdigest()


def ledger_path(root, create=False):
    if (not root.is_dir() or root == Path(root.anchor)
            or any(part.rstrip(" .").lower() == ".private" for part in root.parts)):
        raise ValueError("invalid project root")
    path = root / ".pw-handoff"
    if create:
        path.mkdir(mode=0o700, exist_ok=True)
    db = path / "local.sqlite3"
    if (db.resolve() != db or path.is_symlink() or db.is_symlink()
            or (path.exists() and not path.is_dir())
            or (db.exists() and (not db.is_file() or db.stat().st_nlink != 1))):
        raise ValueError("unexpected ledger path")
    return db


def ledger(root, create=False, timeout=3, *, readonly=False):
    db = ledger_path(root, create)
    if not create and not db.is_file():
        raise ValueError("missing ledger")
    mode = "ro" if readonly else ("rwc" if create else "rw")
    return sqlite3.connect(db.as_uri() + "?mode=" + mode,
                           uri=True, isolation_level=None, timeout=timeout)


def outstanding(db):
    # Inspection must also work on old ledgers without modifying them.
    columns = {r[1] for r in db.execute("PRAGMA table_info(relay)")}
    return "accepted IS NULL" + (" AND closed IS NULL" if "closed" in columns else "")


def _locked(db, name, sid, columns):
    # Only the current recipient may start another transfer from a plain record.
    # Unscoped legacy acceptances have no continuing authority over a new task.
    active = " AND closed IS NULL" if "closed" in columns else ""
    if {"scope", "closed"} <= columns:
        rows = db.execute("""SELECT checkpoint FROM relay AS r WHERE closed IS NULL AND
            (accepted IS NULL OR source=? OR
             (scope IS NOT NULL AND target IS NOT ? AND NOT EXISTS
              (SELECT 1 FROM relay AS s WHERE s.source=r.target AND s.closed IS NULL)))""", (sid, sid))
    else:
        rows = db.execute("SELECT checkpoint FROM relay WHERE (accepted IS NULL OR source=?)"
                          + active, (sid,))
    return any(Path(row[0]) == Path(name) for row in rows)


def checkpoint_locked(root, name, sid):
    """A plain checkpoint can already be in transfer before its first delegation."""
    try:
        ledger_path(root).stat()
    except FileNotFoundError:
        return False
    with closing(ledger(root, readonly=True)) as db:
        columns = {r[1] for r in db.execute("PRAGMA table_info(relay)")}
        if not columns:
            return False
        return _locked(db, name, sid, columns)


def pending(root):
    """Inspect outstanding work without a session, sampling, or a write transaction."""
    path = ledger_path(root)
    try:
        path.stat()
    except FileNotFoundError:
        return {"action": "clear"}
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "relay" not in tables:
            # A monitored project may have received events but never reserved a ticket.
            if "hook_signal" in tables:
                return {"action": "clear"}
            raise ValueError("unrecognized ledger")
        rows = db.execute(f"SELECT ticket,target,created FROM relay WHERE {outstanding(db)} LIMIT 2").fetchall()
    if not rows:
        return {"action": "clear"}
    (ticket, target, created), = rows
    now = time.time()
    if (type(created) is not int or created <= 0 or created > now + 30
            or not isinstance(ticket, str) or uuid.UUID(hex=ticket).hex != ticket):
        raise ValueError("unexpected reservation")
    if target is not None:
        thread_id(target)
    return {"action": "pending", "stage": "reserved" if target is None else "bound",
            "ticket_prefix": ticket[:8], "expired": now - created > ACCEPT_TTL}


def hook_digest(root, sid, code):
    # A copied ledger must not enable the same signal in a different workspace.
    return hashlib.sha256(f"{root}\0{sid}\0{code}".encode()).hexdigest()


def turn_digest(root, sid, turn):
    if not isinstance(turn, str) or not turn.strip():
        raise ValueError("missing turn")
    return hook_digest(root, sid, "turn:" + turn)


def after_compaction(data, observed):
    since = data.get("since_compaction")
    return since is None or timestamp(observed) >= timestamp(since)


def _monitor_digest(root, sid, turn, threshold, used, window, observed):
    # A diagnostic match never creates a signal or a credential for reserve().
    key = json.dumps(["monitor", turn, threshold, used, window, observed], separators=(",", ":"))
    return hook_digest(root, sid, key)


def confirm_monitor(root, sid, threshold, turn, started_at, events, samples):
    """Compare only pushes already received for this turn with the last audited low reading."""
    if (not isinstance(turn, str) or not turn.strip() or type(events) is not int or events < 1
            or type(threshold) is not int or not 1 <= threshold <= 100):
        return False
    try:
        with closing(ledger(root, readonly=True)) as db:
            row = db.execute("""SELECT detail FROM hook_health
                              WHERE source=? AND events=? AND status='monitor'""", (sid, events)).fetchone()
        if not row or not isinstance(row[0], str):
            return False
        digest, stamp = row[0].split(" ", 1)
        if not fresh(stamp) or (started_at is not None and (
                type(started_at) is not int or timestamp(stamp).timestamp() < started_at)):
            return False
        return any(type(used) is int and type(window) is int and 0 <= used * 100 < threshold * window
                   and hmac.compare_digest(digest, _monitor_digest(root, sid, turn, threshold, used, window, stamp))
                   for used, window in samples)
    except (OSError, ValueError, TypeError, OverflowError, sqlite3.Error):
        return False


def _after_acceptance(db, sid, stamp):
    """An event can arrive after a transfer but describe usage by a prior owner."""
    cursor = db.cursor()
    cursor.row_factory = sqlite3.Row
    row = cursor.execute("SELECT * FROM relay WHERE target=?", (sid,)).fetchone()
    if row is None:
        return True
    accepted = row["accepted"]
    if type(accepted) is not int or accepted <= 0:
        return False
    cutoff = row["accepted_us"] if "accepted_us" in row.keys() else None
    if cutoff is None:  # Previous versions only recorded whole seconds.
        cutoff = accepted * 1_000_000
    if type(cutoff) is not int or cutoff // 1_000_000 != accepted:
        return False
    try:
        observed = timestamp(stamp)
        return observed.tzinfo is not None and round(observed.timestamp() * 1_000_000) >= cutoff
    except (TypeError, ValueError, AttributeError, OSError, OverflowError):
        return False


def record_hook(root, sid, threshold, data, audit=False, *, turn=None):
    """Issue a short-lived correlation code. No tool arguments or chat text are stored."""
    action = data["action"]
    if not audit and action != "handoff" and not (root / ".pw-handoff/local.sqlite3").is_file():
        return
    with closing(ledger(root, create=True, timeout=0.5)) as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS hook_signal (
            source TEXT PRIMARY KEY, code_hash TEXT NOT NULL, threshold INTEGER NOT NULL,
            used INTEGER NOT NULL, window INTEGER NOT NULL, observed TEXT NOT NULL,
            issued INTEGER NOT NULL, ticket TEXT UNIQUE, turn_hash TEXT)""")
        now = int(time.time())
        code = None
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='relay'").fetchone():
            if db.execute(f"""SELECT 1 FROM relay WHERE source=? OR ({outstanding(db)})
                          OR (target=? AND (remaining=0 OR accepted IS NULL))""", (sid, sid)).fetchone():
                action = "ineligible"
            elif action == "handoff" and not _after_acceptance(db, sid, data.get("observed_at")):
                # An out-of-order event must not revoke a newer unspent signal.
                return None
        if action != "handoff":
            # Later low or missing readings invalidate a previously issued signal.
            db.execute("DELETE FROM hook_signal WHERE source=? AND ticket IS NULL", (sid,))
        else:
            if "turn_hash" not in {r[1] for r in db.execute("PRAGMA table_info(hook_signal)")}:
                db.execute("ALTER TABLE hook_signal ADD COLUMN turn_hash TEXT")
            scope = turn_digest(root, sid, turn) if turn is not None else None
            previous = db.execute("""SELECT threshold, observed, ticket, turn_hash, window
                                     FROM hook_signal WHERE source=?""", (sid,)).fetchone()
            if previous and (previous[2] or
                             (previous[0] == threshold and previous[3] == scope and fresh(previous[1])
                              and previous[4] == data["window"] and after_compaction(data, previous[1]))):
                action = "suppressed"
            else:
                code = uuid.uuid4().hex
                db.execute("INSERT OR REPLACE INTO hook_signal VALUES (?,?,?,?,?,?,?,NULL,?)",
                           (sid, hook_digest(root, sid, code), threshold,
                            data["used"], data["window"], data["observed_at"], now, scope))
                action = "issued"
        if audit:
            detail = data.get("detail")
            if action == "monitor" and turn:
                stamp = data["observed_at"]
                detail = _monitor_digest(root, sid, turn, threshold, data["used"], data["window"], stamp) + " " + stamp
            db.execute("""CREATE TABLE IF NOT EXISTS hook_health (
                source TEXT PRIMARY KEY, events INTEGER NOT NULL, status TEXT NOT NULL,
                updated INTEGER NOT NULL, detail TEXT)""")
            if "detail" not in {r[1] for r in db.execute("PRAGMA table_info(hook_health)")}:
                db.execute("ALTER TABLE hook_health ADD COLUMN detail TEXT")
            db.execute("""INSERT INTO hook_health VALUES (?,1,?,?,?) ON CONFLICT(source)
                       DO UPDATE SET events=events+1, status=excluded.status, updated=excluded.updated,
                       detail=excluded.detail""", (sid, action, now, detail))
        db.commit()
        return code


def health(root, sid):
    """Read optional diagnostics for this thread, without sampling or creating a ledger."""
    unknown = {"action": "unverified"}
    if not ledger_path(root).is_file():
        return unknown
    with closing(ledger(root, readonly=True)) as db:
        db.row_factory = sqlite3.Row
        if not db.execute("PRAGMA table_info(hook_health)").fetchone():
            return unknown
        row = db.execute("SELECT * FROM hook_health WHERE source=?", (sid,)).fetchone()
    if (not row or type(row["events"]) is not int or type(row["updated"]) is not int
            or row["status"] not in ("monitor", "unavailable", "issued", "suppressed", "ineligible")):
        return unknown
    result = dict(action=row["status"], events=row["events"], updated=row["updated"])
    if "detail" in row.keys() and row["detail"] in (
            "event", "path", "open", "snapshot", "reading", "turn", "awaiting_count", "compaction", "replay"):
        result["stage"] = row["detail"]
    return result


def hook_measurement(db, root, sid, threshold, code, turn=None, started_at=None):
    """Validate the event inside the reservation transaction. Never resample here."""
    if len(code) != 32 or uuid.UUID(hex=code).hex != code:
        raise ValueError("invalid hook code")
    row = db.execute("""SELECT code_hash, threshold, used, window, observed, issued FROM hook_signal
                     WHERE source=? AND ticket IS NULL""", (sid,)).fetchone()
    if not row or not hmac.compare_digest(row[0], hook_digest(root, sid, code)):
        raise ValueError("unmatched hook")
    if turn is not None:
        actual = db.execute("SELECT turn_hash FROM hook_signal WHERE source=?", (sid,)).fetchone()
        if not actual or actual[0] != turn_digest(root, sid, turn):
            raise ValueError("different hook turn")
    _, at, used, window, observed, issued = row
    if started_at is not None and (not turn or type(started_at) is not int
                                   or timestamp(observed).timestamp() < started_at):
        raise ValueError("check hook observation against turn start")
    if (at != threshold or type(used) is not int or type(window) is not int or window <= 0
            or used > window or used * 100 < at * window or type(issued) is not int
            or not -30 <= time.time() - issued <= 600 or not fresh(observed)):
        raise ValueError("invalid hook reading")
    return dict(trigger="PostToolUse", used=used, window=window, percent=100 * used / window,
                observed_at=observed, threshold=at)


def _lineage(root, sid, ticket, parent, name, digest, remaining, native):
    # Preserve the predecessor and immutable reservation terms across interrupted
    # binds. This is a consistency check, not authentication of a writable DB.
    data = ["relay", ticket, parent, name, digest, remaining, native]
    return hook_digest(root, sid, json.dumps(data, separators=(",", ":")))


def chain_depth(db, root, sid):
    """Check the current reservation and count accepted ancestors in this snapshot."""
    thread_id(sid)
    cur = db.cursor()
    cur.row_factory = sqlite3.Row
    if not cur.execute("PRAGMA table_info(relay)").fetchone():
        return 0
    marked = bool(cur.execute("PRAGMA table_info(native_ticket)").fetchone())
    row = cur.execute("SELECT * FROM relay WHERE source=?", (sid,)).fetchone()
    depth = 0
    downstream = None
    while True:
        parent = cur.execute("SELECT * FROM relay WHERE target=?", (sid,)).fetchone()
        if row is not None:
            ticket, left, name = row["ticket"], row["remaining"], row["checkpoint"]
            if ("scope" not in row.keys() or row["scope"] != hook_digest(root, sid, ticket)
                    or "closed" not in row.keys() or row["closed"] is not None
                    or type(left) is not int or not 0 <= left <= 2
                    or type(row["created"]) is not int or row["created"] <= 0
                    or not isinstance(name, str) or not name):
                raise ValueError("invalid relay")
            native = marked and bool(cur.execute(
                "SELECT 1 FROM native_ticket WHERE ticket=?", (ticket,)).fetchone())
            if "lineage" in row.keys() and row["lineage"] is not None and row["lineage"] != _lineage(
                    root, sid, ticket, parent["ticket"] if parent else None,
                    name, row["digest"], left, native):
                raise ValueError("changed relay terms")
            if depth or row["accepted"] is not None:
                if (not row["target"] or type(row["accepted"]) is not int
                        or row["accepted"] < row["created"] - 30):
                    raise ValueError("unaccepted predecessor")
            if downstream is not None:
                child, child_native = downstream
                if (name != child["checkpoint"] or native != child_native
                        or left <= child["remaining"] or row["accepted"] > child["created"] + 30):
                    raise ValueError("inconsistent relay chain")
            downstream = row, native
        if not parent:
            return depth
        depth += 1
        if depth > 3:
            raise ValueError("relay chain too long")
        sid, row = thread_id(parent["source"]), parent


def reserve(root, sid, name, limit, measurement, hook_code=None, *, hook_turn=None, started_at=None, freeze=None):
    if hook_code is None and measurement["action"] != "handoff":
        return measurement
    if type(limit) is not int or not 1 <= limit <= 3:
        raise ValueError("invalid relay limit")
    name, data = read_checkpoint(root, name)
    if b"<!-- continuum-dispatch:" in data or b"<!-- /continuum-dispatch" in data:
        # Only a record with a coordination section needs the optional protocol.
        from dispatch import decode
        _, board, _ = decode(data, root, name)
        if board is not None and (board.get("owner") != sid or board.get("target") != "ticket"):
            raise ValueError("freeze delegated work before reserving")
    digest = hashlib.sha256(data).hexdigest()
    with closing(ledger(root, create=hook_code is None)) as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS relay (
            ticket TEXT PRIMARY KEY, source TEXT UNIQUE NOT NULL, target TEXT UNIQUE,
            checkpoint TEXT NOT NULL, digest TEXT NOT NULL, remaining INTEGER NOT NULL,
            created INTEGER NOT NULL, accepted INTEGER, scope TEXT, closed INTEGER,
            lineage TEXT, accepted_us INTEGER)""")
        previous = db.execute("SELECT ticket FROM relay WHERE source=?", (sid,)).fetchone()
        if previous:
            return {"action": "duplicate", "ticket": previous[0]}
        incoming = db.execute("SELECT remaining, accepted, ticket FROM relay WHERE target=?", (sid,)).fetchone()
        if incoming:
            if not incoming[1] or type(incoming[0]) is not int or incoming[0] <= 0:
                return {"action": "limit"}
            limit = min(limit, incoming[0])
        if db.execute(f"SELECT 1 FROM relay WHERE {outstanding(db)}").fetchone():
            return {"action": "pending"}
        if hook_code is not None:
            measurement = hook_measurement(db, root, sid, measurement["threshold"], hook_code,
                                           hook_turn, started_at)
        if incoming and not _after_acceptance(db, sid, measurement.get("observed_at")):
            raise ValueError("measurement predates acceptance")
        columns = {r[1] for r in db.execute("PRAGMA table_info(relay)")}
        if "scope" not in columns:
            db.execute("ALTER TABLE relay ADD COLUMN scope TEXT")
        if "closed" not in columns:
            db.execute("ALTER TABLE relay ADD COLUMN closed INTEGER")
        if "lineage" not in columns:
            db.execute("ALTER TABLE relay ADD COLUMN lineage TEXT")
        if _locked(db, name, sid, columns):
            raise ValueError("different checkpoint owner")
        ticket = uuid.uuid4().hex
        lineage = _lineage(root, sid, ticket, incoming[2] if incoming else None,
                           name, digest, limit - 1, freeze is not None)
        db.execute("""INSERT INTO relay (ticket,source,checkpoint,digest,remaining,created,scope,lineage)
                      VALUES (?,?,?,?,?,?,?,?)""",
                   (ticket, sid, name, digest, limit - 1, int(time.time()), hook_digest(root, sid, ticket), lineage))
        if hook_code is not None:
            db.execute("UPDATE hook_signal SET ticket=? WHERE source=?", (ticket, sid))
        grant = dict(measurement, action="create_once", ticket=ticket, source=sid,
                     checkpoint=name, sha256=digest, remaining=limit - 1)
        # A companion ledger must stop its writer before a ticket can become visible.
        if freeze is not None:
            db.execute("CREATE TABLE IF NOT EXISTS native_ticket(ticket TEXT PRIMARY KEY)")
            db.execute("INSERT INTO native_ticket VALUES (?)", (ticket,))
        chain_depth(db, root, sid)
        if freeze is not None:
            parent_hash = hashlib.sha256(incoming[2].encode()).hexdigest() if incoming else None
            freeze(dict(grant, parent_hash=parent_hash))
        db.commit()
        return grant


def update(root, sid, ticket, command, target=None, *, confirmed_stopped=False):
    reading = command == "status"
    with closing(ledger(root, readonly=reading)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN" if reading else "BEGIN IMMEDIATE")
        if reading and ticket is None:
            row = db.execute("SELECT * FROM relay WHERE source=?", (sid,)).fetchone()
        else:
            row = db.execute("SELECT * FROM relay WHERE ticket=?", (ticket,)).fetchone()
        if not row:
            raise ValueError("unknown ticket")
        ticket = row["ticket"]
        src, dst, accepted = row["source"], row["target"], row["accepted"]
        if "scope" not in row.keys() or row["scope"] != hook_digest(root, src, ticket):
            raise ValueError("unverified project scope")
        if row["closed"] is not None:
            if sid not in (src, dst):
                raise ValueError("wrong session")
            return dict(action="closed", ticket=ticket, closed_at=row["closed"])
        if command == "close":
            if sid != src or accepted is not None or not confirmed_stopped:
                raise ValueError("cannot close")
            closed = int(time.time())
            db.execute("UPDATE relay SET closed=? WHERE ticket=?", (closed, ticket))
            db.commit()
            return dict(action="closed", ticket=ticket, closed_at=closed)
        chain_depth(db, root, src)
        expired = not accepted and not -30 <= time.time() - row["created"] <= ACCEPT_TTL
        if expired and not reading:
            return {"action": "expired"}
        if command == "bind":
            thread_id(target)
            if sid != src or target == src or (dst and dst != target):
                raise ValueError("wrong source or target")
            if not dst:
                if db.execute("SELECT 1 FROM relay WHERE source=?", (target,)).fetchone():
                    raise ValueError("cycle")
                db.execute("UPDATE relay SET target=? WHERE ticket=?", (target, ticket))
                dst = target
        elif command == "accept":
            if not dst:
                return {"action": "await_binding"}
            if sid != dst:
                raise ValueError("not the assigned recipient")
            if accepted:
                return {"action": "already_accepted", "ticket": ticket}
            if fingerprint(root, row["checkpoint"])[1] != row["digest"]:
                return {"action": "changed"}
            if "accepted_us" not in row.keys():
                db.execute("ALTER TABLE relay ADD COLUMN accepted_us INTEGER")
            accepted_us = round(time.time() * 1_000_000)
            accepted = accepted_us // 1_000_000
            db.execute("UPDATE relay SET accepted=?,accepted_us=? WHERE ticket=?",
                       (accepted, accepted_us, ticket))
            # Only signals generated after this transfer can authorize the next hop.
            if db.execute("PRAGMA table_info(hook_signal)").fetchone():
                db.execute("DELETE FROM hook_signal WHERE source=? AND ticket IS NULL", (sid,))
        elif not reading or sid not in (src, dst):
            raise ValueError("wrong session")
        db.commit()
        result = {"action": "accepted" if accepted else ("bound" if dst else "reserved"),
                  "source": src, "target": dst, "ticket": ticket, "checkpoint": row["checkpoint"],
                  "sha256": row["digest"], "remaining": row["remaining"], "accepted_at": accepted}
        if not accepted:
            result["expired"] = expired
        return result


def verify_pending(root, source, grant, target=None):
    """Check a reservation immediately before creating a thread or starting its turn."""
    status = update(root, target if target is not None else source, grant["ticket"], "status")
    if (status["action"] != ("reserved" if target is None else "bound") or status["expired"]
            or grant["action"] != "create_once" or status["target"] != target
            or status["source"] != source or grant["source"] != source
            or status["remaining"] != grant["remaining"]
            or status["checkpoint"] != grant["checkpoint"] or status["sha256"] != grant["sha256"]
            or fingerprint(root, status["checkpoint"]) != (status["checkpoint"], status["sha256"])):
        raise ValueError("verify pending handoff")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("command", choices=("check", "reserve", "bind", "accept", "status", "pending", "close", "health"),
                        help="pending inspects unresolved reservations locally without a chat or token check")
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--at", type=int, default=80, metavar="PERCENT")
    parser.add_argument("--from-hook", metavar="CODE", help="reserve using a PostToolUse signal only")
    parser.add_argument("--sample", action="store_true", help="reserve with an explicitly authorized active sample")
    parser.add_argument("--checkpoint", help="relative path of the authoritative record")
    parser.add_argument("--limit", type=int, default=1)
    parser.add_argument("--ticket")
    parser.add_argument("--target")
    parser.add_argument("--confirmed-stopped", action="store_true",
                        help="close only after explicit authorization and verification that no recipient can write")
    parser.add_argument("--wait", type=int, default=0, help="seconds to wait for binding")
    args = parser.parse_args()
    if args.command == "reserve":
        if not args.checkpoint or args.sample == (args.from_hook is not None):
            parser.error("reserve requires --checkpoint and exactly one of --from-hook or --sample")
    elif args.sample or args.from_hook is not None:
        parser.error("sampling options are only valid for reserve")
    if args.confirmed_stopped != (args.command == "close") or (args.command == "close" and not args.ticket):
        parser.error("close requires --ticket and --confirmed-stopped")
    if not (1 <= args.at <= 100 and 1 <= args.limit <= 3 and 0 <= args.wait <= 120):
        parser.error("expected --at 1..100, --limit 1..3 and --wait 0..120")
    root = args.root.resolve(strict=True)
    if args.command == "pending":
        if args.ticket is not None or args.target is not None:
            parser.error("pending only inspects the project, omit ticket, code and target")
        return pending(root)
    if args.command in ("reserve", "bind", "accept", "close") and root != Path.cwd().resolve():
        raise ValueError("run handoff writes from the approved project root")
    sid = thread_id(os.environ.get("CODEX_THREAD_ID"))
    if args.from_hook is not None:
        return reserve(root, sid, args.checkpoint, args.limit, {"threshold": args.at}, args.from_hook)
    if args.command == "health":
        return health(root, sid)
    if args.command in ("check", "reserve"):
        measurement = check(sid, args.at)
        if args.command == "check":
            return measurement
        return reserve(root, sid, args.checkpoint, args.limit, measurement)
    deadline = time.monotonic() + args.wait
    while True:
        result = update(root, sid, args.ticket, args.command, args.target,
                        confirmed_stopped=args.confirmed_stopped)
        if result["action"] != "await_binding" or time.monotonic() >= deadline:
            return result
        time.sleep(0.5)


if __name__ == "__main__":
    try:
        print(json.dumps(main(), ensure_ascii=True))
    except (OSError, ValueError, sqlite3.Error, RuntimeError, TypeError, AttributeError, OverflowError):
        print(json.dumps({"action": "blocked", "reason": "check thread, path, ticket and ledger"}))
        sys.exit(2)
