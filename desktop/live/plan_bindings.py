"""Resolve plan steps to local task IDs."""


def resolve(series, steps, available, prior):
    """Return the task ID for each step, preserving saved bindings on edit."""
    if prior is not None and prior.keys() != {step["key"] for step in steps}:
        raise ValueError("步骤键集合与已保存的绑定不一致")

    bindings = {}
    used_ids = set()
    for step in steps:
        key = step["key"]
        existing = None
        if "existing" in step:
            existing = step["existing"]
            if type(existing) is not str or not existing:
                raise ValueError("已有任务 ID 须为非空内置字符串")

        if prior is not None:
            task_id = prior[key]
            if type(task_id) is not str or not task_id:
                raise ValueError("已保存的任务 ID 须为非空内置字符串")
            if existing is not None and existing != task_id:
                raise ValueError("编辑时不能更换已绑定的任务")
        elif existing is None:
            task_id = series + "-" + key[1:].zfill(2)
        else:
            task_id = existing
            if task_id not in available:
                raise ValueError("已有任务不在可关联范围内")
            task = available[task_id]
            if task["title"].strip() != step["title"].strip():
                raise ValueError("已有任务与步骤的标题不一致")
            status = task["status"]
            if status not in {"open", "running"}:
                raise ValueError("当前任务状态不允许关联")
            if status == "running" and step["depends"]:
                raise ValueError("运行中的任务不能关联到有依赖的步骤")

        if task_id in used_ids:
            raise ValueError("多个步骤不能绑定同一任务")
        used_ids.add(task_id)
        bindings[key] = task_id

    return bindings
