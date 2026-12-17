"""Measure one local thread and coordinate a same-directory Codex handoff.

The active desktop Agent owns the thread tools. This helper never sends prompts,
starts jobs or changes Codex settings. Keep the coordination database local.
"""
import argparse
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import time
import uuid

from context_meter import sample


def thread_id(value):
    if not value or value != str(uuid.UUID(value)):
        raise ValueError("invalid thread")
    return value


def check(sid, threshold):
    try:
        data = sample(sid)
        observed = datetime.fromisoformat(data["observed_at"].replace("Z", "+00:00"))
        age = (datetime.now(timezone.utc) - observed).total_seconds()
        if not -30 <= age <= 600:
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


def ledger(root, create=False):
    path = root / ".pw-handoff"
    if create:
        path.mkdir(mode=0o700, exist_ok=True)
    db = path / "local.sqlite3"
    if (db.resolve() != db or path.is_symlink() or db.is_symlink()
            or (db.exists() and (not db.is_file() or db.stat().st_nlink != 1))):
        raise ValueError("unexpected ledger path")
    if not create and not db.is_file():
        raise ValueError("missing ledger")
    return sqlite3.connect(db.as_uri() + ("?mode=rwc" if create else "?mode=rw"),
                           uri=True, isolation_level=None, timeout=3)


def reserve(root, sid, name, limit, measurement):
    if measurement["action"] != "handoff":
        return measurement
    name, digest = fingerprint(root, name)
    with closing(ledger(root, create=True)) as db:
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
        ticket = uuid.uuid4().hex
        db.execute("INSERT INTO relay VALUES (?,?,NULL,?,?,?,?,NULL)",
                   (ticket, sid, name, digest, limit - 1, int(time.time())))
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
            if time.time() - row["created"] > 1800:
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
    parser.add_argument("command", choices=("check", "reserve", "bind", "accept", "status"))
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--at", type=int, default=80, metavar="PERCENT")
    parser.add_argument("--checkpoint", default="PROJECT.md")
    parser.add_argument("--limit", type=int, default=1)
    parser.add_argument("--ticket")
    parser.add_argument("--target")
    parser.add_argument("--wait", type=int, default=0, help="seconds to wait for binding")
    args = parser.parse_args()
    if not (1 <= args.at <= 100 and 1 <= args.limit <= 3 and 0 <= args.wait <= 120):
        parser.error("expected --at 1..100, --limit 1..3 and --wait 0..120")
    sid = thread_id(os.environ.get("CODEX_THREAD_ID"))
    root = args.root.resolve(strict=True)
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
    except (OSError, ValueError, sqlite3.Error, RuntimeError):
        print(json.dumps({"action": "blocked", "reason": "check thread, path, ticket and ledger"}))
        sys.exit(2)
