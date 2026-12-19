"""从管理台已选定的执行记录生成最小化凭据。"""

import re
from datetime import datetime
from hashlib import sha256
from itertools import combinations


_PROJECT_OR_TASK = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,119}")
_OBSERVED = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{6}Z")


def _object(value):
    if type(value) is not dict:
        raise ValueError("执行记录或凭据缺失或格式无效")
    return value


def _project_or_task_id(value):
    if type(value) is not str or not _PROJECT_OR_TASK.fullmatch(value):
        raise ValueError("项目或任务标识无效")
    return value


def _execution_id(value):
    if type(value) is not str or not value:
        raise ValueError("执行标识缺失或格式无效")
    return value


def _digest(value):
    try:
        return sha256(_execution_id(value).encode("utf-8")).hexdigest()
    except UnicodeEncodeError:
        pass
    raise ValueError("执行标识无法编码为 UTF-8")


def _nonnegative_int(value):
    if type(value) is not int or value < 0:
        raise ValueError("宿主时间和 token 用量须为非负整数")
    return value


def _observed_microseconds(value):
    if type(value) is str and _OBSERVED.fullmatch(value):
        try:
            observed = datetime.fromisoformat(value[:-1])
        except ValueError:
            pass
        else:
            seconds = ((observed.toordinal() * 24 + observed.hour) * 60 + observed.minute) * 60
            return (seconds + observed.second) * 1_000_000 + observed.microsecond
    raise ValueError("观测时间须为带六位微秒的有效 UTC 时间")


def _receipt_row(job):
    receipts = _object(job.get("receipts"))
    started = _object(receipts.get("started"))
    finished = _object(receipts.get("finished"))
    if (job.get("status") != "completed" or finished.get("outcome") != "completed"
            or finished.get("process_closed") is not True or finished.get("reconciled")):
        raise ValueError("执行须正常完成、进程已关闭且未经补记")

    host_start = _nonnegative_int(started.get("host_start"))
    host_end = _nonnegative_int(finished.get("host_end"))
    if _nonnegative_int(finished.get("host_start")) != host_start or host_end < host_start:
        raise ValueError("宿主时间不一致")
    observed_start = started.get("at")
    observed_end = finished.get("at")
    if _observed_microseconds(observed_end) < _observed_microseconds(observed_start):
        raise ValueError("结束观测时间早于启动观测时间")

    input_tokens = _nonnegative_int(job.get("input_tokens"))
    output_tokens = _nonnegative_int(job.get("output_tokens"))
    used = _nonnegative_int(job.get("used"))
    if used != input_tokens + output_tokens:
        raise ValueError("用量须等于非缓存输入与输出之和")

    return {
        "project": _project_or_task_id(job.get("project_id")),
        "task": _project_or_task_id(job.get("task_id")),
        "request": _digest(job.get("request_id")),
        "turn": _digest(job.get("turn_id")),
        "status": "completed",
        "host_start": host_start,
        "host_end": host_end,
        "observed_start": observed_start,
        "observed_end": observed_end,
        "input": input_tokens,
        "output": output_tokens,
        "used": used,
        "cached": _nonnegative_int(job.get("cached")),
    }


def build_receipts(jobs):
    """整批校验选定的 jobs.read 记录，按传入顺序导出。"""
    if type(jobs) is not list or not jobs:
        raise ValueError("执行记录须为非空列表")

    rows = []
    threads, requests, turns = set(), set(), set()
    for job in jobs:
        job = _object(job)
        thread = _execution_id(job.get("thread_id"))
        row = _receipt_row(job)
        if thread in threads or row["request"] in requests or row["turn"] in turns:
            raise ValueError("线程、请求或回合标识重复")
        threads.add(thread)
        requests.add(row["request"])
        turns.add(row["turn"])
        rows.append(row)
    return {"version": 1, "rows": rows}


def _cross_project_pairs(rows):
    intervals = [
        (row, _observed_microseconds(row["observed_start"]),
         _observed_microseconds(row["observed_end"]))
        for row in rows
    ]
    count = 0
    for (first, first_start, first_end), (second, second_start, second_end) in combinations(intervals, 2):
        if (first["project"] != second["project"]
                and max(first["host_start"], second["host_start"]) < min(first["host_end"], second["host_end"])
                and max(first_start, second_start) < min(first_end, second_end)):
            count += 1
    return count


def _summary_line(label, rows):
    used = sum(row["used"] for row in rows)
    cached = sum(row["cached"] for row in rows)
    return f"| {label} | {len(rows)} | {used} | {cached} |"


def render_summary(document):
    """汇总已导出凭据的回合数、用量及跨项目并行回合对数。"""
    rows = document["rows"]
    projects = {}
    for row in rows:
        projects.setdefault(row["project"], []).append(row)

    lines = [
        "# 执行凭据汇总",
        "",
        f"跨项目并行回合对数：{_cross_project_pairs(rows)}",
        "",
        "| 项目 | 回合数 | 非缓存用量（used） | 缓存输入（cached） |",
        "| --- | ---: | ---: | ---: |",
    ]
    lines.extend(_summary_line(f"`{project}`", entries) for project, entries in projects.items())
    lines.append(_summary_line("总计", rows))
    return "\n".join(lines) + "\n"
