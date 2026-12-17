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


def fresh(stamp):
    observed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    return -30 <= (datetime.now(timezone.utc) - observed).total_seconds() <= 600


def check(sid, threshold, transcript=None):
    try:
        data = sample(sid) if transcript is None else sample(sid, transcript)
        if not fresh(data["observed_at"]):
            raise ValueError("stale sample")
    except (ValueError, TypeError, OSError, OverflowError):
        return {"action": "unavailable"}
    action = "handoff" if data["percent"] >= threshold else "monitor"
    return dict(data, action=action, threshold=threshold)


def fingerprint(root, name):
    if ".." in Path(name).parts or any(
        part.rstrip(" .").lower() in {".private", ".git", ".pw-handoff"}
        for part in Path(name).parts
    ):
        raise ValueError("invalid checkpoint")
    path = (root / name).resolve(strict=True)
    if (path != root / name or not path.is_relative_to(root)
            or not path.is_file() or path.stat().st_nlink != 1 or path.stat().st_size > 1048576):
        raise ValueError("invalid checkpoint")
    data = path.read_bytes()
    if not data.strip():
        raise ValueError("empty checkpoint")
    return path.relative_to(root).as_posix(), hashlib.sha256(data).hexdigest()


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


def ledger(root, create=False, timeout=3):
    db = ledger_path(root, create)
    if not create and not db.is_file():
        raise ValueError("missing ledger")
    return sqlite3.connect(db.as_uri() + ("?mode=rwc" if create else "?mode=rw"),
                           uri=True, isolation_level=None, timeout=timeout)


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
        rows = db.execute("""SELECT ticket, target, created FROM relay
                             WHERE accepted IS NULL LIMIT 2""").fetchall()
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


def record_hook(root, sid, threshold, data, audit=False):
    """Issue a short-lived correlation code. No tool arguments or chat text are stored."""
    action = data["action"]
    if not audit and action != "handoff" and not (root / ".pw-handoff/local.sqlite3").is_file():
        return
    with closing(ledger(root, create=True, timeout=0.5)) as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS hook_signal (
            source TEXT PRIMARY KEY, code_hash TEXT NOT NULL, threshold INTEGER NOT NULL,
            used INTEGER NOT NULL, window INTEGER NOT NULL, observed TEXT NOT NULL,
            issued INTEGER NOT NULL, ticket TEXT UNIQUE)""")
        now = int(time.time())
        code = None
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='relay'").fetchone():
            if db.execute("""SELECT 1 FROM relay WHERE source=? OR accepted IS NULL
                          OR (target=? AND remaining=0)""", (sid, sid)).fetchone():
                action = "ineligible"
        if action != "handoff":
            # Later low or missing readings invalidate a previously issued signal.
            db.execute("DELETE FROM hook_signal WHERE source=? AND ticket IS NULL", (sid,))
        else:
            previous = db.execute("SELECT threshold, observed, ticket FROM hook_signal WHERE source=?",
                                  (sid,)).fetchone()
            if previous and (previous[2] or (previous[0] == threshold and fresh(previous[1]))):
                action = "suppressed"
            else:
                code = uuid.uuid4().hex
                db.execute("INSERT OR REPLACE INTO hook_signal VALUES (?,?,?,?,?,?,?,NULL)",
                           (sid, hook_digest(root, sid, code), threshold,
                            data["used"], data["window"], data["observed_at"], now))
                action = "issued"
        if audit:
            db.execute("""CREATE TABLE IF NOT EXISTS hook_health (
                source TEXT PRIMARY KEY, events INTEGER NOT NULL, status TEXT NOT NULL,
                updated INTEGER NOT NULL)""")
            db.execute("""INSERT INTO hook_health VALUES (?,1,?,?) ON CONFLICT(source)
                       DO UPDATE SET events=events+1, status=excluded.status, updated=excluded.updated""",
                       (sid, action, now))
        db.commit()
        return code


def hook_measurement(db, root, sid, threshold, code):
    """Validate the event inside the reservation transaction. Never resample here."""
    if len(code) != 32 or uuid.UUID(hex=code).hex != code:
        raise ValueError("invalid hook code")
    row = db.execute("""SELECT code_hash, threshold, used, window, observed, issued FROM hook_signal
                     WHERE source=? AND ticket IS NULL""", (sid,)).fetchone()
    if not row or not hmac.compare_digest(row[0], hook_digest(root, sid, code)):
        raise ValueError("unmatched hook")
    _, at, used, window, observed, issued = row
    if (at != threshold or type(used) is not int or type(window) is not int or window <= 0
            or used * 100 < at * window or type(issued) is not int
            or not -30 <= time.time() - issued <= 600 or not fresh(observed)):
        raise ValueError("invalid hook reading")
    return dict(trigger="PostToolUse", used=used, window=window, percent=100 * used / window,
                observed_at=observed, threshold=at)


def reserve(root, sid, name, limit, measurement, hook_code=None):
    if hook_code is None and measurement["action"] != "handoff":
        return measurement
    name, digest = fingerprint(root, name)
    with closing(ledger(root, create=hook_code is None)) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS relay (
            ticket TEXT PRIMARY KEY, source TEXT UNIQUE NOT NULL, target TEXT UNIQUE,
            checkpoint TEXT NOT NULL, digest TEXT NOT NULL, remaining INTEGER NOT NULL,
            created INTEGER NOT NULL, accepted INTEGER)""")
        db.execute("BEGIN IMMEDIATE")
        previous = db.execute("SELECT ticket FROM relay WHERE source=?", (sid,)).fetchone()
        if previous:
            return {"action": "duplicate", "ticket": previous[0]}
        incoming = db.execute("SELECT remaining, accepted FROM relay WHERE target=?", (sid,)).fetchone()
        if incoming:
            if not incoming[1] or incoming[0] <= 0:
                return {"action": "limit"}
            limit = min(limit, incoming[0])
        if db.execute("SELECT 1 FROM relay WHERE accepted IS NULL").fetchone():
            return {"action": "pending"}
        if hook_code is not None:
            measurement = hook_measurement(db, root, sid, measurement["threshold"], hook_code)
        ticket = uuid.uuid4().hex
        db.execute("INSERT INTO relay VALUES (?,?,NULL,?,?,?,?,NULL)",
                   (ticket, sid, name, digest, limit - 1, int(time.time())))
        if hook_code is not None:
            db.execute("UPDATE hook_signal SET ticket=? WHERE source=?", (ticket, sid))
        db.commit()
        return dict(measurement, action="create_once", ticket=ticket, source=sid,
                    checkpoint=name, sha256=digest, remaining=limit - 1)


def update(root, sid, ticket, command, target=None):
    with closing(ledger(root)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM relay WHERE ticket=?", (ticket,)).fetchone()
        if not row:
            raise ValueError("unknown ticket")
        src, dst, accepted = row["source"], row["target"], row["accepted"]
        if command == "bind":
            thread_id(target)
            if sid != src or target == src or (dst and dst != target):
                raise ValueError("wrong source or target")
            if db.execute("SELECT 1 FROM relay WHERE source=?", (target,)).fetchone():
                raise ValueError("cycle")
            if not dst:
                db.execute("UPDATE relay SET target=? WHERE ticket=?", (target, ticket))
                dst = target
        elif command == "accept":
            if not dst:
                return {"action": "await_binding"}
            if sid != dst:
                raise ValueError("not the assigned recipient")
            if accepted:
                return {"action": "already_accepted", "ticket": ticket}
            if time.time() - row["created"] > ACCEPT_TTL:
                return {"action": "expired"}
            if fingerprint(root, row["checkpoint"])[1] != row["digest"]:
                return {"action": "changed"}
            accepted = int(time.time())
            db.execute("UPDATE relay SET accepted=? WHERE ticket=?", (accepted, ticket))
        elif sid not in (src, dst):
            raise ValueError("wrong session")
        db.commit()
        return {"action": "accepted" if accepted else ("bound" if dst else "reserved"),
                "source": src, "target": dst, "ticket": ticket, "checkpoint": row["checkpoint"],
                "sha256": row["digest"], "remaining": row["remaining"], "accepted_at": accepted}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("check", "reserve", "bind", "accept", "status", "pending"),
                        help="pending inspects unresolved reservations locally without a chat or token check")
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--at", type=int, default=80, metavar="PERCENT")
    parser.add_argument("--from-hook", metavar="CODE", help="reserve using a PostToolUse signal only")
    parser.add_argument("--checkpoint", default="PROJECT.md")
    parser.add_argument("--limit", type=int, default=1)
    parser.add_argument("--ticket")
    parser.add_argument("--target")
    parser.add_argument("--wait", type=int, default=0, help="seconds to wait for binding")
    args = parser.parse_args()
    if not (1 <= args.at <= 100 and 1 <= args.limit <= 3 and 0 <= args.wait <= 120):
        parser.error("expected --at 1..100, --limit 1..3 and --wait 0..120")
    root = args.root.resolve(strict=True)
    if args.command == "pending":
        if args.from_hook is not None or args.ticket is not None or args.target is not None:
            parser.error("pending only inspects the project, omit ticket, code and target")
        return pending(root)
    sid = thread_id(os.environ.get("CODEX_THREAD_ID"))
    if args.from_hook is not None:
        if args.command != "reserve" or root != Path.cwd().resolve():
            raise ValueError("run hook reservation from the approved project root")
        return reserve(root, sid, args.checkpoint, args.limit, {"threshold": args.at}, args.from_hook)
    if args.command in ("check", "reserve"):
        measurement = check(sid, args.at)
        if args.command == "check":
            return measurement
        return reserve(root, sid, args.checkpoint, args.limit, measurement)
    deadline = time.monotonic() + args.wait
    while True:
        result = update(root, sid, args.ticket, args.command, args.target)
        if result["action"] != "await_binding" or time.monotonic() >= deadline:
            return result
        time.sleep(0.5)


if __name__ == "__main__":
    try:
        print(json.dumps(main(), ensure_ascii=True))
    except (OSError, ValueError, sqlite3.Error, RuntimeError, TypeError, AttributeError, OverflowError):
        print(json.dumps({"action": "blocked", "reason": "check thread, path, ticket and ledger"}))
        sys.exit(2)
