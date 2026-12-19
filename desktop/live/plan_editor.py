"""Persist user-confirmed, editable milestones. No grants or scheduling operations."""
from datetime import date
import hashlib
import json
import re
from uuid import UUID

import jobs
import store
import plan_bindings
from oversight import require

SOURCE = "本机管理台 · 项目计划"


def _label(value, length):
    require(isinstance(value, str) and 0 < len(value.strip()) <= length and
            all(c >= " " and not 0xD800 <= ord(c) <= 0xDFFF for c in value),
            "请核对计划名称、角色或任务标题", "invalid")
    return value.strip()


def validate(cmd):
    require(set(cmd) == {"project_id", "action", "request_id", "revision", "series", "name", "start", "steps"}
            and cmd["action"] == "save" and type(cmd["revision"]) is int and cmd["revision"] >= 0,
            "计划保存字段不符", "invalid")
    _label(cmd["project_id"], 80)
    _label(cmd["name"], 80)
    rid = cmd["request_id"]
    require(isinstance(rid, str) and len(rid) == 36 and str(UUID(rid)) == rid,
            "请刷新后重新核对计划", "invalid")
    series = cmd["series"]
    require(series == "" if not cmd["revision"] else isinstance(series, str) and
            re.fullmatch("PL-[a-f0-9]{16}", series), "无法编辑此计划", "invalid")
    start = cmd["start"]
    require(isinstance(start, str) and (not start or
            (date.fromisoformat(start).isoformat() == start and 1900 <= date.fromisoformat(start).year <= 9900)),
            "请核对计划开始日期", "invalid")
    require(type(cmd["steps"]) is list and 1 <= len(cmd["steps"]) <= 12, "计划须有 1 至 12 步", "invalid")
    known = set()
    for row in cmd["steps"]:
        require(type(row) is dict and set(row)-{'existing'} == {"key", "title", "role", "days", "priority", "depends"}
                and isinstance(row["key"], str) and re.fullmatch("s[1-9][0-9]?", row["key"])
                and row["key"] not in known and row["priority"] in ("P0", "P1", "P2")
                and type(row["days"]) is int and 1 <= row["days"] <= 90,
                "请核对步骤、优先级和参考工期", "invalid")
        _label(row["title"], 80)
        _label(row["role"], 30)
        links = row["depends"]
        require(isinstance(links, list) and all(isinstance(k, str) and k in known for k in links)
                and len(links) == len(set(links)), "前置任务必须在本步骤之前，且不能重复", "invalid")
        known.add(row["key"])
    return series or "PL-" + UUID(rid).hex[:16]


def save(server, cmd):
    series = validate(cmd)
    pid, rid = cmd["project_id"], cmd["request_id"]
    checksum = hashlib.sha256(store._json(cmd).encode()).hexdigest()
    with server.gate, jobs._transaction(server.db, write=True) as db:
        duplicate = store._find(db, "events", request_id=rid)
        if duplicate:
            require(duplicate["kind"] == "roadmap.saved" and duplicate["project_id"] == pid and
                    json.loads(duplicate["evidence"])["sha256"] == checksum,
                    "此请求已用于另一份计划", "conflict")
            return store._event(duplicate)
        store._require(db, "projects", id=pid)
        history = [store._event(r) for r in db.execute(
            "SELECT * FROM events WHERE project_id=? AND kind='roadmap.saved' ORDER BY id", (pid,))]
        last = next((e for e in reversed(history) if e["evidence"]["series"] == series), None)
        require((last["id"] if last else 0) == cmd["revision"], "计划已更新，请刷新后重新核对", "conflict")
        keys = {row["key"] for row in cmd["steps"]}
        if last:
            require(set(last["evidence"]["keys"]) == keys, "计划登记后不能增删里程碑", "invalid")
        previous=None
        if last:
            previous=last["evidence"].get("bindings") or {key:series+"-"+key[1:].zfill(2) for key in keys}
        # Link only a real, unreserved manual task in the same project, in this transaction.
        available={}
        for step in cmd["steps"]:
            identifier=step.get("existing")
            if last or not isinstance(identifier,str):
                continue
            candidate=db.execute("""SELECT title,status FROM tasks t
                WHERE project_id=? AND id=? AND status IN ('open','running')
                AND NOT EXISTS (SELECT 1 FROM assignments a WHERE a.project_id=t.project_id AND a.task_id=t.id)
                AND NOT EXISTS (SELECT 1 FROM jobs j WHERE j.project_id=t.project_id AND j.task_id=t.id)
                AND NOT EXISTS (SELECT 1 FROM events e WHERE e.project_id=t.project_id AND e.task_id=t.id
                    AND (e.kind LIKE 'flow.%' OR e.kind IN ('roadmap.step','roadmap.link','task.supervision')))""",
                (pid,identifier)).fetchone()
            if candidate:
                available[identifier]=dict(candidate)
        try:
            mapping=plan_bindings.resolve(series,cmd["steps"],available,previous)
        except ValueError as exc:
            raise store.StoreError("conflict","关联任务不可用或已被使用。请核对项目、原任务标题和前置步骤。") from exc
        def tid(key):
            return mapping[key]
        def record(action, request_id, **values):
            return store.apply_in(db, dict(action=action, source=SOURCE, request_id=request_id,
                                            project_id=pid, **values))["event"]
        for order, row in enumerate(cmd["steps"], 1):
            task_id = tid(row["key"])
            if last:
                t = store._require(db, "tasks", project_id=pid, id=task_id)
                require(t["status"] == "open" and t["version"] == 1 and t["title"] == row["title"].strip(),
                        "已有步骤启动或内容变化，请核对原计划", "conflict")
            elif "existing" not in row:
                require(not store._find(db,"tasks",project_id=pid,id=task_id),"任务编号已存在，请重新核对","conflict")
                record("task.create", rid + "-task-" + row["key"], task_id=task_id, title=row["title"])
            record("event.record", rid + "-step-" + row["key"], task_id=task_id, kind="roadmap.step",
                   evidence=dict(type="roadmap.step.v1", mode="manual", series=series, order=order, key=row["key"],
                                 goal=row["role"].strip() + " · 参考 " + str(row["days"]) + " 天",
                                 days=row["days"], role=row["role"].strip(), priority=row["priority"],
                                 depends=[tid(k) for k in row["depends"]]))
        return record("event.record", rid, kind="roadmap.saved",
                      evidence=dict(type="roadmap.saved.v1", series=series, name=cmd["name"].strip(),
                                    start=cmd["start"], keys=sorted(keys), bindings=mapping, sha256=checksum))
