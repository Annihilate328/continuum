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
import time
import unicodedata
import uuid

if sys.flags.isolated:
    sys.path.append(str(Path(__file__).resolve().parent))
import handoff
import feedback
import usage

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


def names(items):
    return isinstance(items, list) and all(map(text, items)) and len(set(items)) == len(items)


def policy(value):
    require(isinstance(value, dict) and value.keys() <= {"models", "prefer", "efforts", "tools"}
            and all(names(items) for items in value.values()), "invalid resource constraints")
    return value


def select_route(data, policies):
    """Host-checked candidates arrive in suitability order. Preferences cannot widen access."""
    choices = data.pop("candidates", None)
    rules = [p for p in policies if p]
    if choices is None and not any(p.keys() - {"prefer"} for p in rules):
        return None
    require(isinstance(choices, list) and choices, "supply available combinations")
    valid = []
    for choice in choices:
        require(isinstance(choice, dict) and choice.keys() == {"model", "effort", "tools", "basis"}
                and all(text(choice[k]) for k in ("model", "effort", "basis"))
                and names(choice["tools"]), "invalid combination")
        if all(("models" not in p or choice["model"] in p["models"]) and
               ("efforts" not in p or choice["effort"] in p["efforts"]) and
               ("tools" not in p or set(choice["tools"]) <= set(p["tools"])) for p in rules):
            valid.append(choice)
    require(valid, "no allowed model, effort and tool combination")
    for p in rules:
        for model in p.get("prefer", []):
            for choice in valid:
                if choice["model"] == model:
                    return choice
    return valid[0]


def verified_route(request, actual):
    return all(actual[k] == request[k] for k in ("model", "effort"))


def constrained(rule):
    return "models" in rule or "efforts" in rule


def check_lead(board, data):
    """Record the current host's report. Policy and model requests are not observations."""
    lead = board["lead"]
    if "candidates" in data:
        board["selection"] = select_route(data, [lead])
    fields(data, "model effort proof")
    require(board["selection"], "check available controller combinations")
    matches = verified_route(board["selection"], data)
    board.update(actual_lead=data, lead_verified=matches)
    return dict(action="saved", matches=matches)


def lead_blocked(board):
    return not board.get("lead_verified", not constrained(board.get("lead", {})))


def observe(jobs, key, data):
    job = jobs[key]
    run = job["run"]
    fields(data, "token worker model effort proof")
    require(job["state"] in {"sent", "running", "review"} and data["token"] == run["token"]
            and data["worker"] == run["worker"] and "requested" in run)
    matches = verified_route(run["requested"], data)
    run["observed"] = data
    if not matches:
        run.setdefault("drift", data)
        if job["state"] in LIVE:
            job.setdefault("stop_requested", "model or effort changed")
            pause_branch(jobs, key, "parent route changed")
    return dict(action="saved", matches=matches)


def ancestors(jobs, key):
    seen = set()
    while "parent" in jobs[key]:
        key = jobs[key]["parent"]
        require(key not in seen, "invalid task tree")
        seen.add(key)
        yield key


def descendants(jobs, key):
    return [k for k in jobs if key in ancestors(jobs, k)]


def check_dependencies(jobs, parent, needs):
    # A manager must wait for its own children as well as its explicit dependencies.
    pending, seen = list(needs), set()
    while pending:
        key = pending.pop()
        require(key != parent, "circular dependency")
        if key not in seen:
            seen.add(key)
            pending.extend(jobs[key]["needs"])
            pending.extend(k for k, j in jobs.items() if j.get("parent") == key)


def plan(jobs, key, data, record):
    options = {}
    if "delegations" in data:
        budget = data.pop("delegations")
        require(type(budget) is int and budget > 0, "invalid branch budget")
        options["delegations"] = budget
    if "policy" in data:
        options["policy"] = policy(data.pop("policy"))
    parent = data.pop("parent", None)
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
    if parent is not None:
        manager = jobs[parent]
        require(manager.get("delegations") and manager["state"] not in FINAL | {"review"},
                "no active delegation budget")
        require(all(any((scope(path) + "/").startswith(scope(p) + "/")
                        for p in manager["writes"]) for path in writes), "outside parent scope")
        check_dependencies(jobs, parent, needs)
        options["parent"] = parent
    jobs[key] = dict(data, state="planned", attempts=0, **options)


def global_hold(jobs):
    return any(j.get("hold") == "all" or j.get("draining") for j in jobs.values())


def allocations(board):
    """Share ancestor accounting across every planned job in one snapshot."""
    jobs = board["jobs"]
    used, occupied = {}, {}
    for key, job in jobs.items():
        if not job["attempts"] and "hold" not in job:
            continue
        parents = set(ancestors(jobs, key))
        for parent in parents:
            used[parent] = used.get(parent, 0) + job["attempts"]
        if job["state"] not in FINAL:
            occupied[key] = parents
    return global_hold(jobs), used, occupied, board.get("epoch", 0)


def obstacles(jobs, key, resources):
    job = jobs[key]
    stopped, used, occupied, epoch = resources
    if job["state"] != "planned" or "hold" in job or stopped:
        return ["held"]
    if job["attempts"] >= job["limit"]:
        return ["limit"]
    reasons = ["needs:" + n for n in job["needs"] if jobs[n]["state"] != "accepted"]
    parents = set(ancestors(jobs, key))
    for p in sorted(parents):
        manager = jobs[p]
        if (manager["state"] != "running" or "stop_requested" in manager or pending_wake(manager)
                or "unverified_turn" in manager["run"] or
                "hold" in manager or "query" in manager or needs_review(manager, epoch)):
            reasons.append("parent:" + p)
        if used.get(p, 0) >= manager["delegations"]:
            reasons.append("budget:" + p)
    for other, lineage in occupied.items():
        j = jobs[other]
        if key in lineage:
            if j["state"] in LIVE or "hold" in j:
                reasons.append("child:" + other)
            continue
        if other != key and other not in parents and conflicts(job, j):
            reasons.append("writes:" + other)
    return reasons


def launch(board, key, data, sid):
    jobs = board["jobs"]
    job = jobs[key]
    rules = [jobs[k].get("policy", {}) for k in [key, *ancestors(jobs, key)]] + [board.get("policy", {})]
    route = select_route(data, rules)
    channel = data.get("channel")
    require(channel in ("native", "desktop", "server", "self"), "unknown channel")
    server = {}
    if channel == "server":
        budget = data.pop("wakes")
        require(type(budget) is int and budget > 0 and route and not job["writes"]
                and data.get("route") != "continue",
                "check server route and wake allowance")
        server = dict(project=handoff.thread_id(data.pop("project")), wakes=budget)
    prior = job.get("run", {})
    fields(data, "channel" + (" authority" if channel in ("desktop", "server") else "")
           + (" route reason" if prior else "") + (" grant manager_token" if "parent" in job else ""))
    reasons = obstacles(jobs, key, allocations(board))
    require(not reasons, ", ".join(reasons))
    run = dict(data, token=uuid.uuid4().hex, sender=sid, issued=datetime.now(timezone.utc).isoformat(),
               **server)
    if route:
        run["requested"] = route
    if "parent" in job:
        require(run["manager_token"] == jobs[job["parent"]]["run"]["token"], "stale parent grant")
    if any(map(constrained, rules)):
        run["verify_route"] = True
    if prior:
        require(data["route"] in ("new", "continue"))
        if data["route"] == "continue":
            require(prior.get("worker") and prior["channel"] == channel
                    and (prior["sender"] == sid or channel == "desktop"),
                    "cannot assume access from another root")
            if channel == "native":
                previous = prior.get("requested")
                require(not route or (previous and verified_route(previous, route)),
                        "cannot switch a running native worker")
                if previous and not route:
                    run["requested"] = previous
            run["worker"] = prior["worker"]
        job["previous"] = prior
    if channel == "self":
        run["worker"] = sid
    job.update(run=run, attempts=job["attempts"] + 1,
               state="sent" if "worker" in run else "launching")
    return dict(action="dispatch_once", id=key, **run)


def report(jobs, key, op, data, epoch):
    job = jobs[key]
    state, run = job["state"], job["run"]
    require(state in LIVE and data.get("token") == run["token"], "inactive or stale attempt")
    if op == "submit":
        if run["channel"] == "server":
            require(not pending_wake(job) and "stop_requested" not in job and "unverified_turn" not in run
                    and run.get("reply", {}).get("verified") and run["reply"]["proof"] == data["proof"]
                    and run["reply"]["cause"] == run.get("guidance", {}).get("reply_id"),
                    "verify the original worker response first")
        require("query" not in job and not needs_review(job, epoch), "await a decision")
        if "guidance" in run:
            reply = run["guidance"]
            require(data.get("reply_to") == reply["reply_id"] and epoch == reply["epoch"],
                    "check decision and controller generation")
        require(all(j["state"] in FINAL for j in jobs.values() if j.get("parent") == key),
                "collect children before submitting")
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
        if run["channel"] in ("desktop", "server"):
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
            require(state == "sent" and run["channel"] != "server")
            run["ack"] = data["proof"]
            job.update(state="running")
            return
        fields(data, "token worker confirmed stopped proof" + {
            "issue": " problem tried proposal", "submit": " result", "stopped": ""}[op]
            + (" reply_to" if op == "submit" and "guidance" in run else ""))
        if not data["confirmed"]:
            require(op == "issue", "stop confirmation missing")
            # A worker report proves receipt, even if the original ack was lost.
            job["state"] = "running"
            run["alert"] = data
            job.setdefault("stop_requested", data["problem"])
            pause_branch(jobs, key, data["problem"])
            return
        if op == "submit" and run.get("feedback_only") and "stop_requested" in job:
            # The queued result predates the stop request. Drain it so the
            # worker can acknowledge that request without losing its slot.
            run["withdrawn"] = data
            return
        run["report"] = data
        if op == "stopped" and "alert" in run:
            op = "issue"
        job.update(state={"issue": "blocked", "submit": "review", "stopped": "paused"}[op])
    job.pop("stop_requested", None)
    job.pop("draining", None)
    job.pop("query", None)
    if job["state"] in {"blocked", "paused"}:
        pause_branch(jobs, key, "parent stopped")


def pause_branch(jobs, key, reason):
    for k in descendants(jobs, key):
        if jobs[k]["state"] in LIVE:
            jobs[k].setdefault("stop_requested", reason)


def decision(jobs, key, op, data):
    job = jobs[key]
    state = job["state"]
    require(state not in FINAL)
    if op in ("pause", "lost"):
        fields(data, "reason")
        require(state in LIVE)
        if op == "lost":
            require("lost" not in job["run"])
            job["run"]["lost"] = data["reason"]
        else:
            require("stop_requested" not in job)
        job.setdefault("stop_requested", data["reason"])
        pause_branch(jobs, key, data["reason"])
        return
    elif op == "ask":
        fields(data, "scope question")
        require("hold" not in job and data["scope"] in ("local", "all"))
        job.update(hold=data["scope"], question=data["question"], question_id=uuid.uuid4().hex)
        branch = set(descendants(jobs, key))
        for k, j in jobs.items():
            if j["state"] in LIVE and (data["scope"] == "all" or j is job
                                      or k in branch or conflicts(job, j)):
                j.setdefault("stop_requested", data["question"])
                pause_branch(jobs, k, data["question"])
                if data["scope"] == "all":
                    j["draining"] = True
        return dict(action="saved", question_id=job["question_id"])
    elif op == "answer":
        fields(data, "question_id answer source outcome")
        require(data["question_id"] == job.get("question_id"), "wrong or stale question")
        require(data["outcome"] in ("return", "cancel"))
        require(state not in LIVE or data["outcome"] != "cancel", "confirm stop first")
        if data["outcome"] == "cancel":
            branch = [jobs[k] for k in descendants(jobs, key) if jobs[k]["state"] not in FINAL]
            require(all(j["state"] not in LIVE and "hold" not in j for j in branch),
                    "confirm stops and settle child questions first")
            for child in branch:
                child.update(state="cancelled", cancelled_by=data["question_id"])
        data.update(question=job.pop("question"), scope=job.pop("hold"))
        job.pop("question_id")
        if data["outcome"] == "cancel":
            job.update(state="cancelled")
    else:
        require("hold" not in job and not global_hold(jobs) and not any(
            "hold" in j and (p in ancestors(jobs, key) or conflicts(job, j))
            for p, j in jobs.items()), "human decision required")
        fields(data, "reason proof")
        transitions = {"decide": ("blocked", "planned"), "resume": ("paused", "planned"),
                       "rework": ("review", "planned"), "accept": ("review", "accepted")}
        if op == "cancel":
            require(state not in LIVE, "confirm stop first")
            require(all(jobs[k]["state"] in FINAL for k in descendants(jobs, key)), "close children first")
            job.update(state="cancelled")
        else:
            before, after = transitions[op]
            require(state == before)
            if op == "accept":
                run = job["run"]
                require("drift" not in run and "unverified_turn" not in run
                        and (not run.get("verify_route") or "observed" in run),
                        "verify the requested model and effort before acceptance")
            job.update(state=after)
    job.setdefault("decisions", []).append(dict(data, op=op, attempt=job["attempts"],
                                                at=datetime.now(timezone.utc).isoformat()))


def connected(jobs):
    return {k: j["run"] for k, j in jobs.items()
            if j["state"] == "running" and "thread" in j["run"]}


def held(board, key):
    jobs = board["jobs"]
    return ("target" in board or lead_blocked(board) or global_hold(jobs)
            or any("hold" in jobs[p] or "stop_requested" in jobs[p] or pending_wake(jobs[p])
                   or "unverified_turn" in jobs[p].get("run", {})
                   or (p != key and ("query" in jobs[p] or needs_review(jobs[p], board.get("epoch", 0))))
                   for p in (key, *ancestors(jobs, key))))


def link(board, key, data):
    jobs = board["jobs"]
    job = jobs[key]
    run = job["run"]
    if "feedback_only" in data:
        require(run["channel"] == "native" and type(data["feedback_only"]) is bool,
                "feedback_only requires a native worker and a boolean")
    feedback_only = data.pop("feedback_only", False)
    fields(data, "token worker thread proof")
    thread = handoff.thread_id(data["thread"])
    require(job["state"] == "running" and run["channel"] != "self" and "thread" not in run
            and not held(board, key) and thread not in (board["owner"], run["sender"])
            and (run["channel"] not in ("desktop", "server") or thread == run["worker"])
            and run["token"] == data["token"] and run["worker"] == data["worker"]
            and all(r["thread"] != thread for r in connected(jobs).values()),
            "verify worker, scope and feedback permissions")
    run.update(thread=thread, link_proof=data["proof"], link_epoch=board.get("epoch", 0), seq=0)
    if feedback_only:
        run.update(feedback_only=True, receipts=[])


def worker_view(board, sid, key):
    jobs = board["jobs"]
    run = connected(jobs)[key]
    require(run["thread"] == sid, "not the enrolled worker")
    epoch = board.get("epoch", 0)
    reply = run.get("guidance", {})
    paused = held(board, key) or "query" in jobs[key] or needs_review(jobs[key], epoch)
    reserved = [path for k in descendants(jobs, key) if jobs[k]["attempts"]
                and jobs[k]["state"] not in FINAL for path in jobs[k]["writes"]]
    return dict(action="worker", id=key, owner=board["owner"], epoch=epoch,
                seq=run["seq"] + 1, token=run["token"], paused=paused, reserved=reserved,
                stopping="stop_requested" in jobs[key], waiting="query" in jobs[key],
                guidance=reply if not paused and reply.get("epoch") == epoch else None)


def receive(board, event):
    data = event.copy()
    key, op = data.pop("id"), data.pop("op")
    job = board["jobs"][key]
    run = job["run"]
    seq, epoch = data.pop("seq"), data.pop("epoch")
    require(type(seq) is int and seq == run["seq"] + 1 and type(epoch) is int
            and 0 <= epoch <= board.get("epoch", 0) and data.pop("thread") == run["thread"]
            and data["token"] == run["token"], "wrong feedback identity or sequence")
    if run.get("feedback_only") and op in ("query", "submit"):
        # A message already in the inbox may predate a takeover. Attribute
        # it to the grant under which the worker actually sent it.
        require("worker" not in data and epoch == run.get("guidance", {}).get("epoch", run["link_epoch"]),
                "check the original feedback grant")
    if op == "query":
        guided = run.get("feedback_only") and "guidance" in run
        fields(data, "token problem tried proposal proof" + (" reply_to" if guided else ""))
        if guided:
            require(data["reply_to"] == run["guidance"]["reply_id"], "check the latest decision")
        require("query" not in job, "already waiting")
        if "stop_requested" in job:
            # A stop may have crossed an already queued question. Drain it before the stop ack.
            run["withdrawn"] = data
        else:
            job["query"] = dict(data, question_id=uuid.uuid4().hex)
    else:
        require(op in ("stopped", "issue", "submit"), "unsupported feedback")
        report(board["jobs"], key, op, dict(data, worker=run["worker"]), epoch)
    run.update(seq=seq, received_epoch=epoch)


def needs_review(job, epoch):
    run = job.get("run", {})
    return (job["state"] == "running" and "thread" in run and "query" not in job
            and "stop_requested" not in job
            and run.get("guidance", {}).get("epoch", run.get("link_epoch", 0)) != epoch)


def reconnect(board, key, data):
    fields(data, "token worker proof")
    job = board["jobs"][key]
    run = job["run"]
    epoch = board.get("epoch", 0)
    require(needs_review(job, epoch) and "guidance" not in run and not held(board, key)
            and data["token"] == run["token"] and data["worker"] == run["worker"],
            "check worker identity, pending decision and current grant")
    run.update(link_epoch=epoch, reconnect_proof=data["proof"])


def guide(board, key, data):
    fields(data, "question_id reason proof")
    job = board["jobs"][key]
    require(job["state"] == "running" and not held(board, key), "stale or paused question")
    if needs_review(job, board.get("epoch", 0)):
        previous = job["run"]["guidance"]["reply_id"]
        require(previous == data["question_id"], "recheck last ruling")
        question = next(d["question"] for d in reversed(job["decisions"])
                        if d.get("reply_id") == previous)
    else:
        require(job["query"]["question_id"] == data["question_id"], "stale question")
        question = job.pop("query")["problem"]
    reply = dict(data, reply_id=uuid.uuid4().hex, epoch=board.get("epoch", 0))
    job["run"]["guidance"] = reply
    job.setdefault("decisions", []).append(dict(reply, op="guide", attempt=job["attempts"],
                                                question=question,
                                                at=datetime.now(timezone.utc).isoformat()))


def send_feedback(board, sid, request, root, record, digest):
    event = request.copy()
    require("thread" not in event, "identity supplied by host")
    event["thread"] = sid

    def validate(current):
        run = current["jobs"][event["id"]]["run"]
        require(run["channel"] != "server", "server replies use the host connection")
        view = worker_view(current, sid, event["id"])
        require(event["epoch"] == view["epoch"], "refresh controller identity")
        if run.get("feedback_only") and event["op"] in ("query", "submit"):
            require(not view["paused"], "await a current grant or confirm stop")
        require(event["op"] != "query" or not view["stopping"], "confirm stop first")
        receive(current, event)

    def recheck():
        _, raw = snapshot(root, record)
        if hashlib.sha256(raw).hexdigest() != digest:
            validate(decode(raw, root, record)[1])

    validate(board)  # This is a private, unsaved snapshot.
    posted = feedback.post(root, record, event, recheck)
    return dict(action="posted", seq=event["seq"], digest=posted)


def affected_runs(jobs, request):
    op = request["op"]
    if op not in ("plan", "launch", "guide", "reconnect", "wake", "question", "issue", "submit", "stopped"):
        return []
    key = request.get("parent") if op == "plan" else request["id"]
    if key is None:
        return []
    concerned = {key}
    if op in ("plan", "launch", "guide", "reconnect", "wake"):
        concerned.update(ancestors(jobs, key))
    return [run for k, run in connected(jobs).items() if k in concerned]


def check_successor(board, target):
    require(all(target not in (j["run"].get("thread"), j["run"].get("worker"))
                for j in board["jobs"].values() if j["state"] in LIVE),
            "active worker cannot take control")


def pending_wake(job):
    return job["state"] in LIVE and job["run"].get("wake", {}).get("status") == "pending"


def can_wake(board, key):
    job = board["jobs"][key]
    run = job.get("run", {})
    epoch = board.get("epoch", 0)
    reply = run.get("reply", {})
    return (job["state"] == "running" and run["channel"] == "server" and run["wakes"] > 0
            and reply.get("verified") and "query" not in job and not needs_review(job, epoch)
            and not held(board, key) and (reply["epoch"] != epoch
                or reply["cause"] != run.get("guidance", {}).get("reply_id")))


def server_question(board, key, data):
    fields(data, "token worker proof problem tried proposal")
    job = board["jobs"][key]
    run = job["run"]
    reply = run["reply"]
    require(job["state"] == "running" and run["channel"] == "server" and not held(board, key)
            and "query" not in job and not needs_review(job, board.get("epoch", 0))
            and reply["verified"] and reply["proof"] == data["proof"] and data["token"] == run["token"]
            and data.pop("worker") == run["worker"] and reply["cause"] == run.get("guidance", {}).get("reply_id"),
            "check original server question")
    job["query"] = dict(data, question_id=uuid.uuid4().hex)
    return dict(action="saved", question_id=job["query"]["question_id"])


def server_change(board, key, op, data):
    """Persist the one-shot send intent before starting a new turn on an existing thread."""
    jobs = board["jobs"]
    job = jobs[key]
    run = job["run"]
    epoch = board.get("epoch", 0)
    require(run["channel"] == "server" and data["token"] == run["token"]
            and data["worker"] == run["worker"], "wrong server assignment")
    if op == "usage":
        require(job["state"] == "running" and not pending_wake(job) and data["turn"] == run["meter"]["turn"])
        sample = run["last_usage"]
        replaces = sample["comparison"]
        usage.settle(run["meter"], sample, data["billing"])
        sample["comparison"] = usage.compare(run["requested"], sample)
        record_usage(board, key, sample, replaces=replaces)
        return dict(action="measured", usage=sample)
    if op == "wake":
        fields(data, "token worker prior authority message_hash")
        cause = run.get("guidance", {}).get("reply_id")
        require(can_wake(board, key) and data["prior"] == run["meter"]["turn"],
                "check wake allowance, prior turn, authority and open questions")
        for parent in ancestors(jobs, key):
            manager = jobs[parent]
            require(manager["state"] == "running" and "query" not in manager
                    and not pending_wake(manager), "check parent before waking")
        run["wakes"] -= 1
        run["wake"] = dict(data, status="pending", owner=board["owner"], epoch=epoch,
                           cause=cause, nonce=uuid.uuid4().hex)
        return dict(action="wake_once", nonce=run["wake"]["nonce"])

    meter, sample = data["meter"], data["sample"]
    require(meter["thread"] == run["worker"] and meter["turn"] == sample["turn"]
            and usage.label(meter["turn"]) and usage.label(data["proof"])
            and usage.label(data["provider"]) and run.get("provider", data["provider"]) == data["provider"])
    if op == "park":
        require(job["state"] == "sent" and "meter" not in run and data["nonce"] == run["token"])
        run["ack"] = data["proof"]
        job["state"] = "running"
        link(board, key, dict(token=run["token"], worker=run["worker"],
                              thread=run["worker"], proof=data["proof"]))
    else:
        wake = run["wake"]
        require(job["state"] == "running" and pending_wake(job) and wake["epoch"] == epoch
                and wake["owner"] == board["owner"] and wake["nonce"] == data["nonce"]
                and meter["turn"] != wake["prior"], "unmatched return")
        wake.update(status="returned" if data["verified"] else "unverified",
                    turn=meter["turn"], proof=data["proof"])
    run.update(provider=data["provider"], meter=meter, last_usage=sample,
               reply=dict(proof=data["proof"], verified=data["verified"],
               epoch=epoch, cause=run.get("guidance", {}).get("reply_id")))
    record_usage(board, key, sample)


def record_usage(board, key, sample, *, replaces=None):
    jobs = board["jobs"]
    job = jobs[key]
    run = job["run"]
    usage.accumulate(job.setdefault("usage", {}), sample, replaces=replaces)
    usage.accumulate(board.setdefault("usage", {}), sample, replaces=replaces)
    actual, rerouted = sample["route"], sample["rerouted"]
    requested = run["requested"]
    run.pop("observed", None)
    if actual and actual.get("effort"):
        run["observed"] = dict(actual, turn=sample["turn"])
    changed = usage.compare(requested, sample) == "different" or sample.get("config_changed")
    if changed:
        run.setdefault("drift", dict(turn=sample["turn"], route=actual, rerouted=rerouted,
                                     configured=sample.get("configured")))
    if run.get("verify_route") and (not actual or not actual.get("effort")):
        run["unverified_turn"] = sample["turn"]
    elif run.get("unverified_turn") == sample["turn"]:
        run.pop("unverified_turn")
    if not run["reply"]["verified"] or sample["status"] != "completed" or changed:
        job.setdefault("stop_requested", "check host response and actual model")
        pause_branch(jobs, key, "parent needs verification")


def ownership(board, sid, op, data, root, record, digest):
    owner, target = board["owner"], board.get("target")
    if op == "freeze":
        fields(data, "target proof")
        require(not target and sid == owner and data["target"] != sid)
        if data["target"] != "ticket":
            handoff.thread_id(data["target"])
            check_successor(board, data["target"])
        require(not any(pending_wake(j) for j in board["jobs"].values()),
                "resolve pending wake before transfer")
        linked = connected(board["jobs"])
        require(all(j["state"] not in LIVE or "stop_requested" in j or k in linked
                    for k, j in board["jobs"].items()), "request stops before transfer")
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
        check_successor(board, sid)
        board.update(owner=sid, epoch=board.get("epoch", 0) + 1)
        board.pop("actual_lead", None)
        board.pop("lead_verified", None)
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


def change(board, sid, request, root, record, digest, *, host=False):
    handoff.thread_id(sid)
    data = request.copy()
    op = data.pop("op")
    jobs = board["jobs"]
    if op in ("freeze", "take", "thaw"):
        return ownership(board, sid, op, data, root, record, digest)
    require(board["owner"] == sid and "target" not in board, "not the active owner")
    if op == "configure":
        require(not global_hold(jobs) and not any(j["state"] in LIVE for j in jobs.values()),
                "settle live operations before changing resource constraints")
        rules = policy(data.pop("policy"))
        lead = policy(data.pop("lead"))
        request = select_route(data, [lead])
        fields(data, "proof")
        board.update(policy=rules, lead=lead, selection=request, policy_source=data["proof"])
        board.pop("actual_lead", None)
        board.pop("lead_verified", None)
        return
    if op == "check_lead":
        return check_lead(board, data)
    if op in ("launch", "guide", "reconnect", "wake", "accept", "resume", "decide", "rework"):
        require(not lead_blocked(board), "check current controller model and effort")
    key = data.pop("id")
    if op == "plan":
        require(not global_hold(jobs), "human decision required")
        return plan(jobs, key, data, record)
    require(key in jobs, "unknown task")
    if op in ("bind", "reconnect") and jobs[key]["run"]["channel"] == "server":
        require(host, "verify identity with the App Server adapter")
    if op in ("park", "wake", "woke", "usage"):
        require(host, "use the App Server adapter")
        return server_change(board, key, op, data)
    if op == "question":
        return server_question(board, key, data)
    if op == "launch":
        require(host or data.get("channel") != "server", "use the App Server adapter")
        result = launch(board, key, data, sid)
        if result["channel"] == "self" and "actual_lead" in board and "requested" in result:
            require(verified_route(result["requested"], board["actual_lead"]), "check controller")
        return result
    if op == "observe":
        require(jobs[key]["run"]["channel"] != "server", "use the original server evidence")
        return observe(jobs, key, data)
    if op == "link":
        return link(board, key, data)
    if op == "reconnect":
        return reconnect(board, key, data)
    if op == "guide":
        return guide(board, key, data)
    if op == "collect":
        fields(data, "digest")
        waiting = feedback.waiting(root, record, connected(jobs))
        require(key in waiting and waiting[key][0] == data["digest"], "check pending feedback")
        event = waiting[key][1]
        require(event["id"] == key)
        receive(board, event)
        run = jobs[key]["run"]
        if run.get("feedback_only"):
            run["receipts"].append(dict(op=event["op"], seq=event["seq"], epoch=event["epoch"],
                                        digest=data["digest"], thread=event["thread"]))
        return dict(action="saved", consumed=event)
    if op in ("bind", "unsent", "ack", "issue", "submit", "stopped"):
        require(op not in ("submit", "issue", "stopped") or not jobs[key]["run"].get("feedback_only"),
                "collect feedback from the enrolled worker")
        return report(jobs, key, op, data, board.get("epoch", 0))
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
    resources = allocations(board)
    blocked = {key: obstacles(jobs, key, resources) for key, j in jobs.items() if j["state"] == "planned"}
    server = {}
    if "usage" in board:
        server = dict(waking=[k for k, j in jobs.items() if pending_wake(j)],
                      wakeable=[k for k in jobs if can_wake(board, k)],
                      unverified=[k for k, j in jobs.items() if j["state"] in LIVE
                                  and "unverified_turn" in j["run"]])
    return dict(ready=[] if "target" in board or lead_blocked(board)
                else [k for k, v in blocked.items() if not v],
                check_lead=lead_blocked(board), **server,
                recheck=[k for k, j in jobs.items() if needs_review(j, board.get("epoch", 0))],
                questions=[k for k, j in jobs.items() if "query" in j],
                lost=[k for k, j in jobs.items() if j["state"] in LIVE and j["run"].get("lost")],
                frozen="target" in board, global_hold=resources[0],
                blocked={k: v for k, v in blocked.items() if v},
                unresolved={k: j["state"] for k, j in jobs.items()
                            if j["state"] in {"blocked", "paused", "review"}},
                waiting=[k for k, j in jobs.items() if "hold" in j],
                stopping=[k for k, j in jobs.items() if "stop_requested" in j],
                live=[k for k, j in jobs.items() if j["state"] in LIVE])


def snapshot(root, name):
    for delay in (0.01, 0.03, 0.09, None):
        try:
            return handoff.read_checkpoint(root, name)
        except ValueError as exc:
            if not delay or str(exc) not in ("checkpoint replaced", "checkpoint changed"):
                raise
        except PermissionError:
            if not delay or os.name != "nt":
                raise
        time.sleep(delay)


def publish(root, record, digest, pending, path):
    # A Windows reader can briefly prevent replacement. Only retry the local rename.
    for delay in (0.01, 0.03, 0.09, None):
        require(handoff.fingerprint(root, record)[1] == digest, "record changed during update")
        try:
            pending.replace(path)
            return
        except PermissionError:
            if not delay or os.name != "nt" or not pending.exists():
                raise
            time.sleep(delay)


def process(root, name, sid=None, expect=None, request=None, *, worker=None, post=False, host=False):
    scope(name)
    require(name.endswith(".md") and not any(
        part.rstrip(" .").casefold() == ".private" for part in root.parts), "invalid record")
    record, raw = snapshot(root, name)
    digest = hashlib.sha256(raw).hexdigest()
    prefix, board, suffix = decode(raw, root, record)
    if post or worker is not None:
        handoff.thread_id(sid)
        require(board is not None and expect is None)
        if post:
            return send_feedback(board, sid, request, root, record, digest)
        # The owner may collect and remove an inbox message after our snapshot.
        # Never return a view from before that committed change.
        for _ in range(4):
            view = worker_view(board, sid, worker)
            inbox = feedback.waiting(root, record, {worker: board["jobs"][worker]["run"]})
            current_record, current_raw = snapshot(root, name)
            next_digest = hashlib.sha256(current_raw).hexdigest()
            if next_digest == digest:
                if inbox:
                    view.update(pending=inbox[worker][0], paused=True, guidance=None)
                return view
            record, digest = current_record, next_digest
            _, board, _ = decode(current_raw, root, record)
            require(board is not None, "check current worker record")
        raise Blocked("record changed during worker read")
    if expect is None:
        inbox = {}
        if board and board["owner"] == sid and "target" not in board:
            inbox = {k: v[0] for k, v in feedback.waiting(root, record, connected(board["jobs"])).items()}
        return dict(action="inspect", sha256=digest, board=board, inbox=inbox,
                    **(summary(board) if board else {}))
    require(expect == digest, "record changed")
    if board is None:
        require(request.get("op") in ("plan", "configure"), "start by planning a task")
        require(not handoff.checkpoint_locked(root, record, sid), "check existing handoff")
        board = dict(owner=sid, jobs={})
    runs = affected_runs(board["jobs"], request)
    result = change(board, sid, request, root, record, digest, host=host) or {"action": "saved"}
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
        with feedback.before_update(root, record, runs):
            publish(root, record, digest, pending, path)
    except BaseException:
        pending.unlink(missing_ok=True)
        raise
    saved = hashlib.sha256(payload).hexdigest()
    require(handoff.fingerprint(root, record)[1] == saved, "verify update before continuing")
    if "consumed" in result:
        feedback.consumed(root, record, result.pop("consumed"))
    return dict(result, sha256=saved, **summary(board))


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("record", help="project-relative Markdown task record")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--expect", help="current SHA-256, apply one JSON event from stdin")
    mode.add_argument("--brief", action="store_true", help="read just ownership and pending work")
    mode.add_argument("--job", help="read the selected task and overall status")
    mode.add_argument("--worker", help="read the enrolled worker's current return channel")
    mode.add_argument("--post", action="store_true", help="send one enrolled worker report via stdin")
    args = parser.parse_args()
    request = None
    if args.expect is not None or args.post:
        raw = sys.stdin.buffer.read(65537)
        require(len(raw) <= 65536, "event too large")
        request = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique)
        require(isinstance(request, dict))
    result = process(Path.cwd().resolve(), args.record, os.environ.get("CODEX_THREAD_ID"),
                     args.expect, request, worker=args.worker, post=args.post)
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
