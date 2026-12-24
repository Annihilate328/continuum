"""离线核对四臂计划和观测。只读外部 JSON，不访问回执位置或推断胜负。"""

import argparse
import hashlib
import json
from math import isfinite
from pathlib import Path
from statistics import median


ARMS = ("native", "stable", "dev", "candidate")
METRICS = ("elapsed_ms", "tokens")


def require(valid, message):
    if not valid:
        raise ValueError(message)


def unique_fields(pairs):
    fields = dict(pairs)
    require(len(fields) == len(pairs), "JSON 字段重复")
    return fields


def label(value):
    return isinstance(value, str) and value and value.strip() == value


def known(value):
    return label(value) and value.casefold() not in {
        "unknown", "unverified", "n/a", "na", "none", "null", "-", "?", "未知", "未核实", "待核实", "待核对"}


def read_plan(data):
    plan = json.loads(data, object_pairs_hook=unique_fields)
    require(isinstance(plan, dict), "计划须为对象")
    arms, repeats, cases = (plan.get(key) for key in ("arms", "repeats", "cases"))
    require(isinstance(arms, dict) and set(arms) == set(ARMS) and all(map(known, arms.values())),
            "须固定四臂版本")
    require(type(repeats) is int and repeats > 0, "重复轮次须为正整数")
    require(isinstance(cases, list) and cases, "缺少用例")
    ids = set()
    for case in cases:
        require(isinstance(case, dict) and all(known(case.get(k)) for k in ("id", "level", "condition")),
                "缺少用例标识、层级或条件")
        require(case["id"] not in ids, "用例标识重复或跨样本复用")
        ids.add(case["id"])
        require(case.get("split") in ("dev", "holdout"), "须指定开发或保留样本")
        gates = case.get("gates")
        require(isinstance(gates, list) and gates and all(map(label, gates))
                and len(set(gates)) == len(gates), "须逐项指定必过条件且不得重复")
    return plan


def index_runs(data, digest, plan):
    observed = json.loads(data, object_pairs_hook=unique_fields)
    require(isinstance(observed, dict) and observed.get("plan_sha256") == digest,
            "观测与冻结计划摘要不一致")
    require(isinstance(observed.get("runs"), list), "缺少观测列表")
    cases = {case["id"]: case for case in plan["cases"]}
    runs, receipts = {}, set()
    for run in observed["runs"]:
        require(isinstance(run, dict), "观测须为对象")
        ident, arm, number = key = tuple(run.get(k) for k in ("case", "arm", "round"))
        require(label(ident) and ident in cases and arm in ARMS and type(number) is int
                and 1 <= number <= plan["repeats"], f"计划外观测 {key}")
        require(key not in runs, f"重复观测 {key}")
        require(run.get("status") in ("ok", "failed", "incomparable", "not_run"), f"未知状态 {key}")
        receipt = run.get("evidence")
        if known(receipt):
            require(receipt not in receipts, f"重复使用回执 {key}")
            receipts.add(receipt)
        gates = run.get("gates", {})
        require(isinstance(gates, dict) and set(gates).issubset(cases[ident]["gates"])
                and all(type(v) is bool or v is None for v in gates.values()), f"判据不符 {key}")
        for metric in METRICS:
            value = run.get(metric)
            if value is not None:
                require((type(value) is int or metric == "elapsed_ms" and type(value) is float
                         and isfinite(value)) and value >= 0, f"计量无效 {key} {metric}")
        runs[key] = run
    return runs


def classify(case, version, run):
    state = run.get("status", "missing")
    if state in ("missing", "not_run"):
        return state, []
    gaps = []
    if run.get("version") != version:
        gaps.append("version")
    if run.get("condition") != case["condition"]:
        gaps.append("condition")
    for name in ("split", "level"):
        if name in run and run[name] != case[name]:
            gaps.append(name)
    if not known(run.get("evidence")):
        gaps.append("evidence")
    if state != "ok":
        return state, gaps
    gates = run.get("gates", {})
    gaps.extend("unknown:" + g for g in case["gates"] if gates.get(g) is None)
    failed = ["failed:" + g for g in case["gates"] if gates.get(g) is False]
    if gaps:
        return "incomparable", gaps + failed
    return ("gate_failed", failed) if failed else ("passed", [])


def summarize(case, plan, runs):
    """按计划逐项核对。各用例分别报告，重复轮次不增加独立样本数。"""
    repeats = plan["repeats"]
    arms, issues, models = {}, [], set()
    measurements = {key: {arm: [] for arm in ARMS} for key in METRICS}
    comparable = True
    for arm in ARMS:
        counts = arms[arm] = dict(passed=0, gate_failed=0, failed=0, incomparable=0,
                                  missing=0, not_run=0, model_unknown=0)
        for number in range(1, repeats + 1):
            run = runs.get((case["id"], arm, number), {})
            state, gaps = classify(case, plan["arms"][arm], run)
            if state not in ("missing", "not_run"):
                model = run.get("model")
                if not known(model):
                    counts["model_unknown"] += 1
                    gaps.append("model")
                    comparable = False
                else:
                    models.add(model)
                for metric in METRICS:
                    if run.get(metric) is not None:
                        measurements[metric][arm].append(run[metric])
            counts[state] += 1
            if state not in ("passed", "gate_failed"):
                comparable = False
            if state != "passed" or gaps:
                issues.append(dict(arm=arm, round=number, state=state, gaps=gaps))
        for metric in METRICS:
            counts[metric + "_n"] = len(measurements[metric][arm])

    comparable = comparable and len(models) == 1
    passed = all(counts["passed"] == repeats for counts in arms.values())
    resources = dict.fromkeys(METRICS)
    if passed and comparable:
        for key, values in measurements.items():
            if all(len(v) == repeats for v in values.values()):
                resources[key] = {arm: dict(median=median(v), min=min(v), max=max(v))
                                  for arm, v in values.items()}
    return dict(id=case["id"], split=case["split"], level=case["level"], planned_per_arm=repeats,
                arms=arms, issues=issues, models=sorted(models), mixed_models=len(models) > 1,
                comparable=comparable, resources=resources)


def score(data, observations=None):
    plan = read_plan(data)
    digest = hashlib.sha256(data).hexdigest()
    report = dict(plan_sha256=digest, planned=len(ARMS) * len(plan["cases"]) * plan["repeats"])
    if observations is not None:
        runs = index_runs(observations, digest, plan)
        report.update(observed=len(runs), cases=[summarize(case, plan, runs) for case in plan["cases"]])
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path, help="冻结计划")
    parser.add_argument("observations", type=Path, nargs="?", help="观测记录，省略时预检计划")
    args = parser.parse_args()
    try:
        print(json.dumps(score(args.plan.read_bytes(), args.observations and args.observations.read_bytes()),
                         allow_nan=False, indent=2))
    except (OSError, ValueError, OverflowError) as error:
        parser.error(str(error))
