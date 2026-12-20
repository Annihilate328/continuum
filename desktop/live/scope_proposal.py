"""Read-only scope advice. This module creates neither an execution ticket nor a permission."""
import goal_match
import preset_checks
import project_inventory
import scope_history
import scope_names
import store
import template_access as access


def _prior(data, pid):
    events = {e["id"]: e for e in data["events"] if e["project_id"] == pid}
    verified = {v["workflow"]: (e, v) for e in events.values()
                if e["kind"] == "roadmap.verified" and isinstance(v := e["evidence"], dict)
                and v.get("type") == "roadmap.verified.v1" and isinstance(v.get("workflow"), str)}
    results = {}
    for flow in data["flows"]:
        if flow["project_id"] != pid or flow["phase"] != "accepted" or flow["id"] not in verified:
            continue
        record, proof = verified[flow["id"]]
        dev, auto = flow.get("development") or {}, flow.get("autonomy") or {}
        saved = events.get(dev.get("template_event"))
        sent = events.get(auto.get("delivery"))
        integrated = dev.get("integration") or {}
        if not (saved and saved["kind"] == "template.save" and sent and sent["kind"] == "goal.delivered"
                and sent["task_id"] == flow["task_id"] and isinstance(sent["evidence"], dict)
                and sent["evidence"].get("workflow") == flow["id"] and proof.get("receipt") == sent["id"]
                and proof.get("sha256") == integrated.get("sha256") == sent["evidence"].get("sha256")
                and integrated.get("verified") and auto.get("state") == "delivered"):
            continue
        template = saved["evidence"]
        actual = {item["path"] for item in integrated["files"]}
        # A narrow task may have used only a subset of the saved template.
        outputs = [name for name in access.output_names(template) if name in actual]
        if outputs and set(outputs) == actual:
            results[record["id"]] = (flow["goal"], template["inputs"], outputs, record["task_id"])
    return results


def describe(data, pid, policy, config, goal):
    """Use names and verified paths from this project only, even if another project looks similar."""
    if goal_match.rejected(goal):
        return None
    names, partial = project_inventory.visible_names(policy)
    allowed = set(names)
    current = config.get("value") or {}
    protected = set(current.get("inputs", ())) | {policy["probe"]}
    text = goal.strip().lower().replace("\\", "/")
    mentions = [m.group() for m in goal_match._file_mentions(text, {path.lower() for path in names})]
    matches = scope_names.resolve(mentions, names)
    gaps = []
    if partial:
        gaps.append("可见目录较大，名称尚未列全，请手动核对。")
    if matches["unknown"]:
        gaps.append("有文件或目录未在可见范围中找到，请核对相对路径或说明是否需要新建。")
    if matches["ambiguous"]:
        gaps.append("存在同名文件，请提供完整的项目相对路径。")
    prior = _prior(data, pid)
    ranked = scope_history.rank(goal, [dict(id=i, goal=v[0]) for i, v in prior.items()])
    ref, reason = None, ""
    inputs, outputs = [policy["probe"]], []
    found = matches["found"]
    if ranked and (ranked[0]["exact"] or not mentions):
        pick = ranked[0]
        _, reads, writes, task = prior[pick["id"]]
        if not set(reads + writes) <= allowed:
            gaps.append("历史范围含已变动或不可见文件，需重新选择。")
        elif len(ranked) > 1 and pick["score"] == ranked[1]["score"] and any(
                prior[r["id"]][1:3] != (reads, writes) for r in ranked if r["score"] == pick["score"]):
            gaps.append("相近任务的文件范围不一致，请明确要改的文件。")
        else:
            inputs, outputs = list(reads), list(writes)
            ref = dict(id=pick["id"], task=task, exact=pick["exact"])
            reason = ("目标与已验收记录一致" if pick["exact"] else "目标与已验收记录相似，需逐项核对") + " · " + task
    if not outputs and found:
        reason = "按目标中提到的本项目文件整理，需确认用途"
        for name in found:
            if name in protected or name.endswith(".md"):
                if name not in inputs:
                    inputs.append(name)
            else:
                outputs.append(name)
    if not outputs:
        gaps.append("尚不能确定可修改的文件。请补充功能或文件名，或从项目目录选择。")
    if protected.intersection(outputs):
        gaps.append("有文件在当前模板中仅供读取，需单独核对。")
    if not set(inputs + outputs) <= allowed:
        gaps.append("缺少可核对的项目文件，请先检查项目目录。")
    draft, checks = None, {}
    if outputs and not gaps:
        trial = dict(inputs=inputs, targets=dict(a=outputs[:4], b=outputs[4:]),
                     parallel=min(current.get("parallel", 1), policy["max_slots"]),
                     rounds=min(1, current.get("rounds", 0), policy["rounds"]))
        try:
            access.check_template(trial, policy)
            preset_checks.protect_release(trial)
            checks = preset_checks.options(trial)
            # Never promote current read-only inputs or overlook references outside the candidate.
            diagnostic = goal_match._file_evidence(text,
                goal_match._file_mentions(text, {p.lower() for p in inputs + outputs}),
                {p.lower() for p in inputs}, {p.lower() for p in outputs}, {p.lower() for p in inputs + outputs})
            if diagnostic[1]:
                gaps.append(diagnostic[1])
            else:
                draft = trial
        except (OSError, ValueError, store.StoreError):
            gaps.append("涉及需人工审核的文件或超出预设检查能力，请分步核对。")
    return dict(project=pid, revision=config["revision"], reference=ref, reason=reason,
                inputs=inputs, outputs=outputs, gaps=gaps, checks=checks, draft=draft)
