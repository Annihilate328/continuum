"""Transactional dependency checks for registered plans. Never send work here."""
import json

import store


def entries(db, project, task, kind):
    return [(row["id"], json.loads(row["evidence"])) for row in db.execute(
        "SELECT id,evidence FROM events WHERE project_id=? AND task_id=? AND kind=? ORDER BY id",
        (project, task, kind))]


def guard(db, project, task, status):
    steps = entries(db, project, task, "roadmap.step")
    if not steps or status not in ("running", "completed"):
        return
    step = steps[-1][1]
    if not isinstance(step, dict) or step.get("type") != "roadmap.step.v1":
        raise store.StoreError("blocked", "计划登记不完整，请先核对")
    for prior in step["depends"]:
        previous = entries(db, project, prior, "roadmap.step")
        linked = previous and previous[-1][1].get("series") == step["series"]
        if not linked or store._require(db, "tasks", project_id=project, id=prior)["status"] != "completed":
            raise store.StoreError("blocked", "等待前置任务验收完成 · " + prior)
    if status != "completed" or step.get("mode") == "manual":
        return
    links = entries(db, project, task, "roadmap.link")
    if not links:
        raise store.StoreError("blocked", "尚未登记实际执行任务")
    verified = entries(db, project, task, "roadmap.verified")
    for event, item in links:
        target = store._require(db, "tasks", project_id=project, id=item["task"])
        if target["status"] != "completed":
            raise store.StoreError("blocked", "执行任务未完成 · " + target["id"])
        delivered = {i: row["sha256"] for i, row in entries(db, project, item["task"], "goal.delivered")
                     if row["workflow"] == item["workflow"]}
        approval = next(((i, result) for i, result in reversed(verified) if i > event
                         and result.get("workflow") == item["workflow"] and result.get("tests")
                         and result.get("receipt") in delivered
                         and result.get("sha256") == delivered[result["receipt"]]), None)
        if not approval:
            raise store.StoreError("blocked", "等待主控核实交付和实测结果")
        import release_checks
        release_checks.require_release(db, project, task, item, approval)
