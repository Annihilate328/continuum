"""Read one local Codex context snapshot. No transcript text leaves this module."""

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import stat
from uuid import UUID


_LIMIT = 2 * 1024 * 1024
_CHUNK = 64 * 1024


def _checked(path):
    """Reject symlinks, Windows junctions and other reparse points."""
    meta = path.lstat()
    if (stat.S_ISLNK(meta.st_mode) or
            getattr(meta, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError
    return meta


def _check_dirs(path):
    for directory in (*reversed(path.parents), path):
        if not stat.S_ISDIR(_checked(directory).st_mode):
            raise ValueError


def _locate(session_id, transcript_path):
    uid = UUID(str(session_id))
    if str(uid) != str(session_id):
        raise ValueError
    home = os.environ.get("CODEX_HOME")
    root = (Path(home) if home else Path.home() / ".codex") / "sessions"
    if not root.is_absolute() or any(
        part == ".." or part.rstrip(" .").lower() == ".private" for part in root.parts
    ):
        raise ValueError
    # A relocated Codex store can have a junction at the sessions root.
    # Anchor to its physical location once. Never follow links below it.
    logical = root
    root = root.resolve(strict=True)
    if any(part.rstrip(" .").lower() == ".private" for part in root.parts):
        raise ValueError
    suffix = f"-{uid}.jsonl"
    if transcript_path is None:
        if uid.version != 7:
            raise ValueError
        utc = datetime.fromtimestamp((uid.int >> 80) // 1000, timezone.utc)
        days = {date + timedelta(days=delta)
                for date in (utc.date(), utc.astimezone().date())
                for delta in (-1, 0, 1)}
        matches = []
        for day in days:
            folder = root / day.strftime("%Y/%m/%d")
            try:
                _check_dirs(folder)
            except FileNotFoundError:
                continue
            matches.extend(folder.glob("rollout-*" + suffix))
        path, = matches
    else:
        path = Path(transcript_path)
        if path.is_relative_to(logical):
            path = root / path.relative_to(logical)
    year, month, day, name = path.relative_to(root).parts
    stamp = datetime.strptime(name, "rollout-%Y-%m-%dT%H-%M-%S" + suffix)
    if (year, month, day, name) != (*stamp.strftime("%Y/%m/%d").split("/"),
                                   stamp.strftime("rollout-%Y-%m-%dT%H-%M-%S") + suffix):
        raise ValueError
    _check_dirs(path.parent)
    meta = _checked(path)
    if not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1:
        raise ValueError
    return path, meta


def _tail(stream):
    end = stream.seek(0, os.SEEK_END)
    start = max(0, end - _LIMIT)
    remainder = b""
    while end > start:
        count = min(_CHUNK, end - start)
        end -= count
        stream.seek(end)
        block = stream.read(count)
        if len(block) != count:
            raise ValueError
        remainder, *lines = (block + remainder).split(b"\n")
        yield from reversed(lines)
    if not start:  # A truncated prefix is never a complete JSON record.
        yield remainder


def _snapshot(stream):
    for line in _tail(stream):
        if not line.strip():
            continue
        record = json.loads(line.decode("utf-8"))
        if record.get("type") == "compacted":
            raise ValueError
        if record.get("type") != "event_msg":
            continue
        payload = record["payload"]
        if payload.get("type") == "context_compacted":
            raise ValueError
        if payload.get("type") != "token_count":
            continue
        info = payload["info"]
        used = info["last_token_usage"]["total_tokens"]
        window = info["model_context_window"]
        stamp = record["timestamp"]
        if (type(used) is not int or used < 0 or type(window) is not int or window <= 0
                or not isinstance(stamp, str) or "T" not in stamp):
            raise ValueError
        datetime.fromisoformat(stamp[:-1] + "+00:00" if stamp.endswith("Z") else stamp)
        return dict(used=used, window=window, percent=100 * used / window, observed_at=stamp)
    raise ValueError


def sample(session_id, transcript_path=None):
    """Return used, window, percent and observed_at, or raise a redacted ValueError."""
    try:
        path, meta = _locate(session_id, transcript_path)
        with path.open("rb") as stream:
            if not os.path.samestat(meta, os.fstat(stream.fileno())):
                raise ValueError
            return _snapshot(stream)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError, RuntimeError):
        pass
    raise ValueError("context sample unavailable")
