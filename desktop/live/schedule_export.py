"""导出主控选定批次的调度凭据。"""

import re
from datetime import datetime
from hashlib import sha256

from receipt_export import build_receipts


_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,119}")
_UTC = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{6})?Z")


def _object(value):
    if type(value) is not dict:
        raise ValueError("调度记录须为对象")
    return value


def _id(value):
    if type(value) is not str or not _ID.fullmatch(value):
        raise ValueError("项目或任务标识无效")
    return value


def _owner(row):
    return _id(row.get("project_id")), _id(row.get("task_id"))


def _integer(value, minimum, maximum=None):
    if type(value) is not int or value < minimum or (maximum is not None and value > maximum):
        raise ValueError("调度数值类型或范围无效")
    return value


def _time(value):
    if type(value) is str and _UTC.fullmatch(value):
        try:
            return datetime.fromisoformat(value[:-1])
        except ValueError:
            pass
    raise ValueError("调度时间须为有效的 UTC 秒或六位微秒时间")


def _execution_id(value):
    if type(value) is not str or not value:
        raise ValueError("执行标识缺失或格式无效")
    return value


def _digest(value):
    identifier = _execution_id(value)
    try:
        return sha256(identifier.encode("utf-8")).hexdigest()
    except UnicodeEncodeError:
        pass
    raise ValueError("执行标识无法编码为 UTF-8")


def _interrupted_row(job):
    _execution_id(job.get("thread_id"))
    receipts = _object(job.get("receipts"))
    started = _object(receipts.get("started"))
    finished = _object(receipts.get("finished"))
    if finished.get("reconciled") is not True or finished.get("outcome") != "interrupted":
        raise ValueError("失败执行须有已核实的中断回执")
    if "process_closed" in finished and type(finished["process_closed"]) is not bool:
        raise ValueError("进程关闭标记格式无效")

    host_start = _integer(started.get("host_start"), 0)
    host_end = _integer(finished.get("host_end"), 0)
    if _integer(finished.get("host_start"), 0) != host_start or host_end < host_start:
        raise ValueError("宿主时间不一致")

    input_tokens = _integer(job.get("input_tokens"), 0)
    output_tokens = _integer(job.get("output_tokens"), 0)
    used = _integer(job.get("used"), 0)
    if used != input_tokens + output_tokens:
        raise ValueError("用量须等于非缓存输入与输出之和")

    project, task = _owner(job)
    return {
        "project": project,
        "task": task,
        "request": _digest(job.get("request_id")),
        "turn": _digest(job.get("turn_id")),
        "status": "interrupted",
        "host_start": host_start,
        "host_end": host_end,
        "observed_start": started.get("at"),
        "observed_end": finished.get("at"),
        "input": input_tokens,
        "output": output_tokens,
        "used": used,
        "cached": _integer(job.get("cached"), 0),
    }


def _execution_receipts(jobs):
    if type(jobs) is not list or not jobs:
        raise ValueError("执行记录须为非空列表")

    completed_jobs, interrupted_jobs = [], []
    for job in jobs:
        status = _object(job).get("status")
        if type(status) is not str or status not in ("completed", "failed"):
            raise ValueError("执行状态无效")
        if status == "completed":
            completed_jobs.append(job)
        else:
            interrupted_jobs.append(job)

    # 执行凭据导出器要求非空输入。全中断批次的成功凭据行为空。
    receipts = build_receipts(completed_jobs) if completed_jobs else {"version": 1, "rows": []}
    interrupted = [_interrupted_row(job) for job in interrupted_jobs]
    by_request, requests, turns = {}, set(), set()
    for batch, rows in ((completed_jobs, receipts["rows"]), (interrupted_jobs, interrupted)):
        for job, row in zip(batch, rows, strict=True):
            if row["request"] in requests or row["turn"] in turns:
                raise ValueError("请求或回合标识重复")
            requests.add(row["request"])
            turns.add(row["turn"])
            by_request[job["request_id"]] = row
    return receipts, interrupted, by_request


def _by_request(rows, receipts):
    indexed = {}
    for row in rows:
        request_id = _object(row).get("request_id")
        if type(request_id) is not str or request_id not in receipts or request_id in indexed:
            raise ValueError("调度请求缺失、重复或不属于本批次")
        indexed[request_id] = row
    if indexed.keys() != receipts.keys():
        raise ValueError("调度请求与执行凭据须一一对应")
    return indexed


def _eligible(candidates, admitted_seq, owners, parents):
    if type(candidates) is not list or not candidates:
        raise ValueError("候选须为非空列表")

    eligible, seen = [], set()
    for candidate in candidates:
        seq = _integer(_object(candidate).get("seq"), 1)
        owner = _owner(candidate)
        if seq in seen or owners.get(seq) != owner:
            raise ValueError("候选队号重复或归属与本批队列不符")
        seen.add(seq)

        parent = _id(candidate.get("parent"))
        if parents.setdefault(owner, parent) != parent:
            raise ValueError("候选主任务归属不一致")
        eligible.append({
            "seq": seq,
            "level": _integer(candidate.get("level"), 0, 2),
            "effective": _integer(candidate.get("effective"), 0, 2),
        })

    if eligible[0]["seq"] != admitted_seq:
        raise ValueError("获准请求须为首位候选")
    return eligible


def _changes(events, main_tasks):
    changes = []
    previous_at = None
    for event in events:
        recorded_at = _object(event).get("recorded_at")
        at = _time(recorded_at)
        if previous_at is not None and at < previous_at:
            raise ValueError("控制事件时间须非递减")
        previous_at = at

        evidence = _object(event.get("evidence"))
        kind = event.get("kind")
        if type(kind) is not str or kind not in ("control.capacity", "control.priority"):
            raise ValueError("控制事件类型无效")
        if kind == "control.capacity":
            project, task = None, None
            minimum, value_key = 1, "limit"
        else:
            project, task = _owner(event)
            if (project, task) not in main_tasks:
                raise ValueError("优先级事件须属于本批主任务")
            minimum, value_key = 0, "level"

        before = _integer(evidence.get("before"), minimum, 2)
        value = _integer(evidence.get(value_key), minimum, 2)
        if before == value:
            raise ValueError("控制事件须记录实际变更")
        changes.append({
            "at": recorded_at,
            "kind": kind.removeprefix("control."),
            "project": project,
            "task": task,
            "before": before,
            "value": value,
            "occupied": _integer(evidence.get("occupied"), 0, 2),
        })
    return changes


def build_schedule(jobs, queue, decisions, events) -> dict:
    """校验并投影调度记录，保留原执行凭据。"""
    receipts, interrupted, receipts_by_request = _execution_receipts(jobs)
    if any(type(rows) is not list for rows in (queue, decisions, events)):
        raise ValueError("队列、决定和控制事件须为列表")

    queue_by_request = _by_request(queue, receipts_by_request)
    decisions_by_request = _by_request(decisions, receipts_by_request)

    owners = {}
    for request_id, entry in queue_by_request.items():
        receipt = receipts_by_request[request_id]
        owner = _owner(entry)
        seq = _integer(entry.get("seq"), 1)
        state = entry.get("state")
        if type(state) is not str or state != "admitted" or owner != (receipt["project"], receipt["task"]):
            raise ValueError("队列状态或归属与执行凭据不符")
        if seq in owners:
            raise ValueError("队号重复")
        owners[seq] = owner

    timed_seats, parents, main_tasks = [], {}, set()
    for request_id, decision in decisions_by_request.items():
        entry = queue_by_request[request_id]
        receipt = receipts_by_request[request_id]
        seq = _integer(decision.get("seq"), 1)
        if seq != entry["seq"]:
            raise ValueError("决定队号与队列不符")

        queued_at = entry.get("queued_at")
        decided_at = decision.get("at")
        admitted_at = entry.get("admitted_at")
        at = _time(decided_at)
        if not (_time(queued_at) <= at <= _time(admitted_at)
                <= _time(receipt["observed_start"]) <= _time(receipt["observed_end"])):
            raise ValueError("占位时间顺序无效")

        limit = _integer(decision.get("seat_limit"), 1, 2)
        occupied = _integer(decision.get("occupied"), 0, limit - 1)
        eligible = _eligible(decision.get("candidates"), seq, owners, parents)
        parent = parents[owners[seq]]
        main_tasks.add((receipt["project"], parent))
        timed_seats.append((at, {
            "seq": seq,
            "request": receipt["request"],
            "parent": parent,
            "queued_at": queued_at,
            "at": decided_at,
            "admitted_at": admitted_at,
            "limit": limit,
            "occupied": occupied,
            "eligible": eligible,
        }))

    timed_seats.sort(key=lambda item: item[0])
    document = {
        "version": 1,
        "receipts": receipts,
        "seats": [seat for _, seat in timed_seats],
        "changes": _changes(events, main_tasks),
    }
    if interrupted:
        document["version"] = 2
        document["interrupted"] = interrupted
    return document
