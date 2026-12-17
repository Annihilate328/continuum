"""Coordinate delegated work in an existing task record. Never starts or stops an Agent."""
import argparse
from datetime import datetime, timezone
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import unicodedata
import uuid

if sys.flags.isolated:
    sys.path.append(str(Path(__file__).resolve().parent))
import handoff

LIVE = {"launching", "sent", "running"}
FINAL = {"accepted", "cancelled"}
MARK = "<!-- continuum-dispatch:"
END = "<!-- /continuum-dispatch -->"
FENCE = "```"
MAX_RECORD = 1048576


class Blocked(ValueError):
    pass


def require(ok, reason="invalid request or transition"):
    if not ok:
        raise Blocked(reason)


def unique(items):
    result = dict(items)
    require(len(items) == len(result), "duplicate field")
    return result


def text(value):
    return isinstance(value, str) and value.strip() == value and value and value.isprintable()


def fields(event, names):
    keys = names.split()
    require(event.keys() == set(keys), "check event fields")
    for key in keys:
        if key == "confirmed":
            require(type(event[key]) is bool, "explicit confirmation required")
        elif key not in ("needs", "writes", "limit"):
            require(text(event[key]), "use nonempty single-line text")


@lru_cache(maxsize=256)
def scope(name):
    require(text(name) and not re.search(r'[:*?"<>|]', name), "invalid relative path")
    parts = name.replace("\\", "/").split("/")
    for part in parts:
        require(part and part.rstrip(" .") == part and part.casefold() not in
                {".private", ".git", ".pw-handoff"} and not re.fullmatch(
                    r"CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9¹²³]",
                    part.split(".")[0].rstrip(), re.I),
                "unsafe path")
    return unicodedata.normalize("NFC", "/".join(parts)).casefold()


def overlap(a, b):
    return (a + "/").startswith(b + "/") or (b + "/").startswith(a + "/")


def conflicts(first, second):
    return any(overlap(scope(a), scope(b)) for a in first["writes"] for b in second["writes"])


def plan(jobs, key, data, record):
    fields(data, "goal inputs check limits needs writes limit")
    require(re.fullmatch(r"[\w.-]{1,80}", key) and key not in jobs, "invalid or used id")
    needs, writes = data["needs"], data["writes"]
    require(type(data["limit"]) is int and data["limit"] > 0, "invalid attempt limit")
    require(isinstance(needs, list) and len(set(needs)) == len(needs)
            and all(n in jobs and jobs[n]["state"] != "cancelled" for n in needs),
            "dependencies must already exist")
    require(isinstance(writes, list) and len(set(map(scope, writes))) == len(writes)
            and not any(overlap(scope(path), scope(record)) or
                        overlap(scope(path), scope(record + ".dispatching")) for path in writes),
            "check write scope and exclude the record")
    jobs[key] = dict(data, state="planned", attempts=0)


def global_hold(jobs):
    return any(j.get("hold") == "all" or j.get("draining") for j in jobs.values())


def obstacles(jobs, key):
    job = jobs[key]
    if job["state"] != "planned" or "hold" in job or global_hold(jobs):
        return ["held"]
    if job["attempts"] >= job["limit"]:
        return ["limit"]
    reasons = ["needs:" + n for n in job["needs"] if jobs[n]["state"] != "accepted"]
    for other, j in jobs.items():
        if (other != key and (j["attempts"] or "hold" in j)
                and j["state"] not in FINAL and conflicts(job, j)):
            reasons.append("writes:" + other)
    return reasons


def launch(jobs, key, data, sid):
    job = jobs[key]
    channel = data.get("channel")
    require(channel in ("native", "desktop", "self"), "unknown channel")
    prior = job.get("run", {})
    fields(data, "channel" + (" authority" if channel == "desktop" else "")
           + (" route reason" if prior else ""))
    reasons = obstacles(jobs, key)
    require(not reasons, ", ".join(reasons))
    run = dict(data, token=uuid.uuid4().hex, sender=sid, issued=datetime.now(timezone.utc).isoformat())
    if prior:
        require(data["route"] in ("new", "continue"))
        if data["route"] == "continue":
            require(prior.get("worker") and prior["channel"] == channel
                    and (prior["sender"] == sid or channel == "desktop"),
                    "cannot assume access from another root")
            run["worker"] = prior["worker"]
        job["previous"] = prior
    if channel == "self":
        run["worker"] = sid
    job.update(run=run, attempts=job["attempts"] + 1,
               state="sent" if "worker" in run else "launching")
    return dict(action="dispatch_once", id=key, **run)


def report(jobs, key, op, data):
    job = jobs[key]
    state, run = job["state"], job["run"]
    require(state in LIVE and data.get("token") == run["token"], "inactive or stale attempt")
    if op == "unsent":
        fields(data, "token proof confirmed")
        require(data["confirmed"], "unknown dispatch outcome")
        require(state == "launching" or (state == "sent" and
                (run.get("route") == "continue" or run["channel"] == "self")))
        run["unsent"] = data["proof"]
        job.update(state="paused")
    elif op == "bind":
        fields(data, "token worker")
        worker = data["worker"]
        require(state == "launching" and worker != run["sender"])
        if run["channel"] == "desktop":
            handoff.thread_id(worker)
        require(not any(j["state"] not in FINAL and j.get("run", {}).get("worker") == worker
                        for j in jobs.values()), "worker already assigned")
        run["worker"] = worker
        job.update(state="sent")
        return
    else:
        require(state in ("sent", "running") and data.get("worker") == run["worker"],
                "wrong worker or missing binding")
        if op == "ack":
            fields(data, "token worker proof")
            require(state == "sent")
            run["ack"] = data["proof"]
            job.update(state="running")
            return
        fields(data, "token worker confirmed stopped proof" + {
            "issue": " problem tried proposal", "submit": " result", "stopped": ""}[op])
        if not data["confirmed"]:
            require(op == "issue", "stop confirmation missing")
            # A worker report proves receipt, even if the original ack was lost.
            job["state"] = "running"
            run["alert"] = data
            job.setdefault("stop_requested", data["problem"])
            return
        run["report"] = data
        if op == "stopped" and "alert" in run:
            op = "issue"
        job.update(state={"issue": "blocked", "submit": "review", "stopped": "paused"}[op])
    job.pop("stop_requested", None)
    job.pop("draining", None)


def decision(jobs, key, op, data):
    job = jobs[key]
    state = job["state"]
    require(state not in FINAL)
    if op == "pause":
        fields(data, "reason")
        require(state in LIVE and "stop_requested" not in job)
        job["stop_requested"] = data["reason"]
    elif op == "ask":
        fields(data, "scope question")
        require("hold" not in job and data["scope"] in ("local", "all"))
        job.update(hold=data["scope"], question=data["question"], question_id=uuid.uuid4().hex)
        for j in jobs.values():
            if j["state"] in LIVE and (data["scope"] == "all" or j is job or conflicts(job, j)):
                j.setdefault("stop_requested", data["question"])
                if data["scope"] == "all":
                    j["draining"] = True
        return dict(action="saved", question_id=job["question_id"])
    elif op == "answer":
        fields(data, "question_id answer source outcome")
        require(data["question_id"] == job.get("question_id"), "wrong or stale question")
        require(data["outcome"] in ("return", "cancel"))
        require(state not in LIVE or data["outcome"] != "cancel", "confirm stop first")
        data.update(question=job.pop("question"), scope=job.pop("hold"))
        job.pop("question_id")
        if data["outcome"] == "cancel":
            job.update(state="cancelled")
    else:
        require("hold" not in job and not global_hold(jobs) and not any(
            "hold" in j and conflicts(job, j) for j in jobs.values()), "human decision required")
        fields(data, "reason proof")
        transitions = {"decide": ("blocked", "planned"), "resume": ("paused", "planned"),
                       "rework": ("review", "planned"), "accept": ("review", "accepted")}
        if op == "cancel":
            require(state not in LIVE, "confirm stop first")
            job.update(state="cancelled")
        else:
            before, after = transitions[op]
            require(state == before)
            job.update(state=after)
    if op != "pause":
        job.setdefault("decisions", []).append(dict(data, op=op, attempt=job["attempts"],
                                                    at=datetime.now(timezone.utc).isoformat()))


def ownership(board, sid, op, data, root, record, digest):
    owner, target = board["owner"], board.get("target")
    if op == "freeze":
        fields(data, "target proof")
        require(not target and sid == owner and data["target"] != sid)
        if data["target"] != "ticket":
            handoff.thread_id(data["target"])
        require(all(j["state"] not in LIVE or "stop_requested" in j
                    for j in board["jobs"].values()), "request stops before transfer")
        board.update(target=data["target"], transfer=data["proof"])
        return
    require(target, "no transfer")
    if op == "take":
        fields(data, "proof ticket" if target == "ticket" else "proof")
        require(sid != owner)
        if target == "ticket":
            receipt = handoff.update(root, sid, data["ticket"], "status")
            require(receipt["action"] == "accepted" and receipt["source"] == owner
                    and receipt["target"] == sid and receipt["checkpoint"] == record
                    and receipt["sha256"] == digest, "incorrect handoff receipt")
        else:
            require(target == sid, "wrong successor")
        board.update(owner=sid)
    else:
        fields(data, "authority proof")
        require(sid == owner and not handoff.checkpoint_locked(root, record, sid),
                "check outgoing ticket")
    board.pop("target")
    if "ticket" in data:
        data["ticket_prefix"] = data.pop("ticket")[:8]
    board["receipt"] = dict(data, source=owner, op=op, sha256=digest,
                            at=datetime.now(timezone.utc).isoformat(),
                            target=sid, transfer=board.pop("transfer"))


def change(board, sid, request, root, record, digest):
    handoff.thread_id(sid)
    data = request.copy()
    op = data.pop("op")
    jobs = board["jobs"]
    if op in ("freeze", "take", "thaw"):
        return ownership(board, sid, op, data, root, record, digest)
    require(board["owner"] == sid and "target" not in board, "not the active owner")
    key = data.pop("id")
    if op == "plan":
        require(not global_hold(jobs), "human decision required")
        return plan(jobs, key, data, record)
    require(key in jobs, "unknown task")
    if op == "launch":
        return launch(jobs, key, data, sid)
    if op in ("bind", "unsent", "ack", "issue", "submit", "stopped"):
        return report(jobs, key, op, data)
    return decision(jobs, key, op, data)


def encode(board, root, record):
    body = json.dumps(board, ensure_ascii=False, separators=(",", ":")).replace("<", r"\u003c")
    checksum = handoff.hook_digest(root, record, body)
    return f"{MARK}v1:{checksum} -->\n{FENCE}json\n{body}\n{FENCE}\n{END}"


def decode(raw, root, record):
    content = raw.decode("utf-8")
    if MARK not in content and END not in content:
        return content + "\n\n", None, "\n"
    require(content.count(MARK) == content.count(END) == 1, "invalid coordination section")
    start, end = content.index(MARK), content.index(END) + len(END)
    block = content[start:end].replace("\r\n", "\n")
    lines = block.split("\n")
    require(len(lines) == 5, "incomplete coordination section")
    board = json.loads(lines[2], object_pairs_hook=unique)
    require(isinstance(board, dict) and encode(board, root, record) == block,
            "check coordination section and location")
    return content[:start], board, content[end:]


def summary(board):
    jobs = board["jobs"]
    blocked = {key: obstacles(jobs, key) for key, j in jobs.items() if j["state"] == "planned"}
    return dict(ready=[] if "target" in board else [k for k, v in blocked.items() if not v],
                frozen="target" in board, global_hold=global_hold(jobs),
                blocked={k: v for k, v in blocked.items() if v},
                unresolved={k: j["state"] for k, j in jobs.items()
                            if j["state"] in {"blocked", "paused", "review"}},
                waiting=[k for k, j in jobs.items() if "hold" in j],
                stopping=[k for k, j in jobs.items() if "stop_requested" in j],
                live=[k for k, j in jobs.items() if j["state"] in LIVE])


def process(root, name, sid=None, expect=None, request=None):
    scope(name)
    require(name.endswith(".md") and not any(
        part.rstrip(" .").casefold() == ".private" for part in root.parts), "invalid record")
    record, raw = handoff.read_checkpoint(root, name)
    digest = hashlib.sha256(raw).hexdigest()
    prefix, board, suffix = decode(raw, root, record)
    if expect is None:
        return dict(action="inspect", sha256=digest, board=board,
                    **(summary(board) if board else {}))
    require(expect == digest, "record changed")
    if board is None:
        require(request.get("op") == "plan", "start by planning a task")
        require(not handoff.checkpoint_locked(root, record, sid), "check existing handoff")
        board = dict(owner=sid, jobs={})
    result = change(board, sid, request, root, record, digest) or {"action": "saved"}
    board["updated"] = datetime.now(timezone.utc).isoformat()
    payload = (prefix + encode(board, root, record) + suffix).encode("utf-8")
    require(len(payload) <= MAX_RECORD, "record too large")
    path = root / record
    pending = path.with_name(path.name + ".dispatching")
    # The exclusive staging file serializes cooperating writers. A crash leaves a visible stop.
    try:
        fd = os.open(pending, os.O_EXCL | os.O_CREAT | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o600)
    except FileExistsError:
        raise Blocked("check pending record write") from None
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        if os.name != "nt":
            pending.chmod(path.stat().st_mode & 0o777)
        require(handoff.fingerprint(root, record)[1] == digest, "record changed during update")
        pending.replace(path)
    except BaseException:
        pending.unlink(missing_ok=True)
        raise
    saved = hashlib.sha256(payload).hexdigest()
    require(handoff.fingerprint(root, record)[1] == saved, "verify update before continuing")
    return dict(result, sha256=saved, **summary(board))


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("record", help="project-relative Markdown task record")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--expect", help="current SHA-256, apply one JSON event from stdin")
    mode.add_argument("--brief", action="store_true", help="read just ownership and pending work")
    mode.add_argument("--job", help="read the selected task and overall status")
    args = parser.parse_args()
    request = None
    if args.expect is not None:
        raw = sys.stdin.buffer.read(65537)
        require(len(raw) <= 65536, "event too large")
        request = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique)
        require(isinstance(request, dict))
    result = process(Path.cwd().resolve(), args.record, os.environ.get("CODEX_THREAD_ID"),
                     args.expect, request)
    if args.brief or args.job is not None:
        board = result["board"]
        jobs = board.pop("jobs") if board else {}
        if args.job is not None:
            require(args.job in jobs, "unknown task")
            board["jobs"] = {args.job: jobs[args.job]}
    return result


if __name__ == "__main__":
    try:
        print(json.dumps(main(), ensure_ascii=True))
    except (OSError, ValueError, sqlite3.Error, RuntimeError, TypeError, AttributeError,
            OverflowError, LookupError) as exc:
        reason = str(exc) if isinstance(exc, Blocked) else "check record, owner, receipt and event"
        print(json.dumps(dict(action="blocked", reason=reason)))
        sys.exit(2)
