"""Read one local Codex context snapshot. No transcript text leaves this module."""

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import stat
from uuid import UUID


_LIMIT = 2 * 1024 * 1024
_CHUNK = 64 * 1024


class SampleError(ValueError):
    """Expose the failed stage without retaining file names, records or parser messages."""
    def __init__(self, stage):
        super().__init__("context sample unavailable")
        self.stage = stage


def _local_path(value):
    path = Path(value)
    # App Server can return an extended-length local drive path on Windows.
    # Only strip the prefix for a normal drive. Never collapse traversal or device paths.
    if os.name == "nt" and path.drive.startswith("\\\\?\\"):
        drive = path.drive[4:]
        if (len(drive) != 2 or not drive[0].isascii() or not drive[0].isalpha()
                or drive[1] != ":" or not path.is_absolute()
                or any(p.endswith((" ", ".")) or ":" in p for p in path.parts[1:])):
            raise ValueError
        path = Path(str(path)[4:])
    return path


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
    root = (_local_path(home) if home else Path.home() / ".codex") / "sessions"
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
        path = _local_path(transcript_path)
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
    # A tool result can span many chunks. Split each block only once.
    fragments = []
    while end > start:
        count = min(_CHUNK, end - start)
        end -= count
        stream.seek(end)
        block = stream.read(count)
        if len(block) != count:
            raise ValueError
        lines = block.split(b"\n")
        if len(lines) == 1:
            fragments.append(block)
            continue
        fragments.append(lines.pop())
        yield b"".join(reversed(fragments))
        fragments = [lines.pop(0)]
        yield from reversed(lines)
    if not start:  # A truncated prefix is never a complete JSON record.
        yield b"".join(reversed(fragments))


def _observed(stamp):
    if not isinstance(stamp, str) or "T" not in stamp:
        raise ValueError
    observed = datetime.fromisoformat(stamp[:-1] + "+00:00" if stamp.endswith("Z") else stamp)
    if observed.tzinfo is None:
        raise ValueError
    return observed


def _count(usage):
    total = usage["total_tokens"]
    if type(total) is not int or total < 0:
        raise ValueError
    return total


def _events(stream):
    for line in _tail(stream):
        if not line.strip():
            continue
        record = json.loads(line.decode("utf-8"))
        kind = record.get("type")
        if kind == "compacted":
            yield "context_compacted", {}, record.get("timestamp")
        elif kind == "event_msg":
            yield record["payload"]["type"], record["payload"], record.get("timestamp")
        elif kind in ("turn_context", "token_usage_record"):
            yield kind, record.get("payload", {}), record.get("timestamp")


def _compaction_cost(boundary, session, turn, root):
    """Prove a response billed for compaction but absent from TokenCount."""
    if not boundary:
        return 0
    after, marker, response, before = boundary
    if [r[0] for r in boundary] != ["token_count", "context_compacted",
                                    "token_usage_record", "token_count"]:
        raise ValueError
    r = response[1]
    a, b = after[1]["info"], before[1]["info"]
    cost = _count(r["usage"])
    if (r["session_id"] != session or r["thread_id"] != session
            or r["turn_id"] != turn or r["root_turn_id"] != root
            or not isinstance(r["response_id"], str) or not r["response_id"].strip()
            or a["model_context_window"] != b["model_context_window"] or not cost
            or _count(a["total_token_usage"]) != _count(b["total_token_usage"])
            or _count(r["thread_token_usage"]) != _count(b["total_token_usage"]) + cost
            or not _observed(before[2]) <= _observed(response[2]) <= _observed(marker[2]) <= _observed(after[2])):
        raise ValueError
    return cost


def _linked_turn_proof(rows, session, turn, earlier, pending, boundary=()):
    """Corroborate two adjacent counts for a desktop turn with a distinct root."""
    if [r[0] for r in rows] != ["token_count", "token_usage_record"] * 2:
        return False
    try:
        pairs = []
        for index in (0, 2):
            _, count, counted = rows[index]
            _, record, responded = rows[index + 1]
            root = record["root_turn_id"]
            response = record["response_id"]
            if (record["turn_id"] != turn or root == turn or not isinstance(root, str)
                    or str(UUID(root)) != root or record["thread_id"] != session
                    or record["session_id"] != session or not isinstance(response, str)
                    or not response.strip() or _observed(responded) > _observed(counted)):
                return False
            info = count["info"]
            used, total = _count(record["usage"]), _count(record["thread_token_usage"])
            running = _count(record["turn_token_usage"])
            window = info["model_context_window"]
            if (type(window) is not int or not 0 < used <= window
                    or used != _count(info["last_token_usage"])
                    or not used <= running <= total):
                return False
            offset = total - _count(info["total_token_usage"])
            if offset and offset != _compaction_cost(boundary, session, turn, root):
                return False
            pairs.append((root, response, window, used, running, total, offset))
        current, prior = pairs
        if pending:
            # A tool may finish before its own TokenCount has been flushed.
            # This response must extend the same sequence, never set the reading.
            (item, stamp), = pending
            new_id = item["response_id"]
            extra = _count(item["usage"])
            if (not isinstance(new_id, str) or not new_id.strip() or new_id in (current[1], prior[1])
                    or item["root_turn_id"] != current[0] or item["turn_id"] != turn
                    or item["thread_id"] != session or item["session_id"] != session
                    or _observed(stamp) < _observed(rows[0][2]) or extra <= 0
                    or _count(item["thread_token_usage"]) != current[5] + extra
                    or _count(item["turn_token_usage"]) != current[4] + extra):
                return False
        # The file is read backwards. Earlier responses must precede both
        # observations in the cumulative counter and must not reuse either ID.
        if any(identifier in (current[1], prior[1]) or _count(usage) >= prior[5]
               for identifier, usage in earlier):
            return False
        return (current[0] == prior[0] and current[1] != prior[1] and current[2] == prior[2]
                and _observed(rows[2][2]) < _observed(rows[1][2])
                and current[6] == prior[6] and current[4] - prior[4] == current[5] - prior[5] == current[3])
    except (TypeError, KeyError, ValueError, OverflowError):
        return False


def _snapshot(stream, session, turn):
    # TokenCount has no turn id. Verify the latest start and the first
    # occurrence of the current counts, in either order, within one tail.
    reading = None
    linked_rows, earlier, pending, boundary = [], [], [], []
    after = None
    started = compacted = distinct = corroborated = False
    for event, payload, stamp in _events(stream):
        if turn is not None and event in ("token_count", "context_compacted", "token_usage_record"):
            if not compacted and event == "token_count":
                after = (event, payload, stamp)
            if not compacted and event == "context_compacted" and after:
                boundary = [after, (event, payload, stamp)]
            elif boundary and len(boundary) < 4:
                boundary.append((event, payload, stamp))
        if turn is not None and reading is None and event == "token_usage_record":
            if len(pending) < 2:
                pending.append((payload, stamp))
        elif (turn is not None and len(linked_rows) < 4
              and event in ("token_count", "token_usage_record", "context_compacted")):
            linked_rows.append((event, payload, stamp))
        elif (len(linked_rows) == 4 and event == "token_usage_record"
              and payload.get("turn_id") == turn):
            earlier.append((payload.get("response_id"), payload.get("thread_token_usage")))
        if event == "token_count" and not started and not compacted and stamp:
            first_in_segment = stamp
        if event == "token_count" and not distinct:
            info = payload["info"]
            if reading is not None and info is None:
                continue  # A missing older update cannot prove that usage changed.
            used = _count(info["last_token_usage"])
            total = _count(info["total_token_usage"]) if "total_token_usage" in info else None
            if reading is None:
                window = info["model_context_window"]
                if type(window) is not int or window <= 0 or used > window:
                    raise ValueError
                observed = _observed(stamp)
                reading = dict(used=used, window=window, percent=100 * used / window, observed_at=stamp)
                if turn is None:
                    return reading
                cumulative = total
            elif used != reading["used"] or (None not in (total, cumulative) and total != cumulative):
                if started:
                    return reading
                distinct = True
            elif started or compacted or info["model_context_window"] != window:
                raise SampleError("replay")
            else:
                # Rate-limit notifications can repeat usage with a later timestamp.
                observed = _observed(stamp)
                reading["observed_at"] = stamp
                # A response between repeats cannot corroborate the original count.
                corroborated = False
            continue
        if started:
            continue  # Only compare counts across the turn boundary.
        if event in ("task_complete", "turn_complete", "turn_aborted", "thread_rolled_back"):
            raise SampleError("turn")
        if event == "context_compacted" and not compacted:
            if reading is None:
                raise SampleError("compaction")
            # A high reading immediately after compaction must not keep a
            # pre-compaction correlation code alive in the same turn.
            first = _observed(first_in_segment)
            if first > observed or (stamp and _observed(stamp) > first):
                raise SampleError("compaction")
            reading["since_compaction"] = first_in_segment
            compacted = True
        if event in ("task_started", "turn_started"):
            if payload.get("turn_id") != turn:
                raise SampleError("turn")
            if reading is None:
                # A batch of tools can finish before the host publishes its first
                # TokenCount. Response usage alone is not a context measurement.
                raise SampleError("awaiting_count")
            if stamp and _observed(stamp) > observed:
                raise SampleError("turn")
            if distinct:
                return reading
            started = True
        if event in ("turn_context", "token_usage_record") and turn is not None:
            if payload.get("turn_id") not in (None, turn):
                raise SampleError("turn")
            # In very long turns the start may have left the read budget.
            # A response record can corroborate, never replace, TokenCount.
            if (event == "token_usage_record" and reading and not compacted and not distinct
                    and payload.get("turn_id") == payload.get("root_turn_id") == turn
                    and payload.get("thread_id") == payload.get("session_id") == session
                    and _count(payload["usage"]) == reading["used"]
                    and _count(payload["thread_token_usage"]) == cumulative
                    and (stamp is None or _observed(stamp) <= observed)):
                corroborated = True
    truncated = stream.seek(0, os.SEEK_END) > _LIMIT
    if truncated and distinct and not corroborated:
        corroborated = _linked_turn_proof(linked_rows, session, turn, earlier, pending, boundary)
    if (started and not truncated) or (truncated and distinct and corroborated):
        return reading
    raise SampleError("turn" if turn is not None else "snapshot")


def sample(session_id, transcript_path=None, *, turn=None):
    """Return used, window, percent and observed_at, or raise a redacted ValueError."""
    stage = "path"
    try:
        path, meta = _locate(session_id, transcript_path)
        stage = "open"
        with path.open("rb") as stream:
            if not os.path.samestat(meta, os.fstat(stream.fileno())):
                raise ValueError
            stage = "snapshot"
            if turn is not None and (not isinstance(turn, str) or not turn.strip()):
                raise SampleError("turn")
            snapshot = _snapshot(stream, session_id, turn)
            if os.fstat(stream.fileno()).st_size != meta.st_size:
                raise SampleError("snapshot")
            return snapshot
    except SampleError as exc:
        stage = exc.stage
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError, RuntimeError):
        pass
    raise SampleError(stage)
