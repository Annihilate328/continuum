"""校验执行者分工，并计算依赖批次和返工范围。"""

_FIELDS = {"key", "title", "objective", "criterion", "files", "depends"}
_TEXT_FIELDS = (
    ("title", "标题", 60),
    ("objective", "目标", 900),
    ("criterion", "验收标准", 900),
)
_DEFAULT_MODEL = "gpt-6.2-sol"
_MODELS = (_DEFAULT_MODEL, "gpt-6.3-astra")


def _valid_keys(keys, candidates):
    return (
        type(keys) is list
        and all(type(key) is str and key in candidates for key in keys)
        and len(set(keys)) == len(keys)
    )


def validate(rows, allowed, *, custom=False):
    """返回独立的分工列表，并为默认模式补齐模型。"""
    if type(custom) is not bool:
        raise ValueError("自定义模式必须是布尔值")
    if (
        type(allowed) is not list
        or not 1 <= len(allowed) <= 8
        or any(type(path) is not str or not path for path in allowed)
    ):
        raise ValueError("授权文件必须是 1 至 8 个非空文件名")
    if len({path.casefold() for path in allowed}) != len(allowed):
        raise ValueError("授权文件不能重复")
    if type(rows) is not list or not 1 <= len(rows) <= 4:
        raise ValueError("执行者必须有 1 至 4 名")

    fields = _FIELDS | {"model"} if custom else _FIELDS
    ordered_keys = "abcd"[:len(rows)]
    keys = set(ordered_keys)
    allowed_paths = set(allowed)
    assigned = set()
    result = []
    for key, row in zip(ordered_keys, rows):
        if (
            type(row) is not dict
            or any(type(field) is not str for field in row)
            or row.keys() != fields
        ):
            raise ValueError(f"执行者 {key} 的字段不符合要求")
        if type(row["key"]) is not str or row["key"] != key:
            raise ValueError(f"执行者编号应为 {key}")
        for field, label, limit in _TEXT_FIELDS:
            value = row[field]
            if (
                type(value) is not str
                or not 1 <= len(value) <= limit
                or value != value.strip()
                or "\x00" in value
            ):
                raise ValueError(f"执行者 {key} 的{label}格式错误，须为 1 至 {limit} 字")

        files = row["files"]
        if type(files) is not list or not 1 <= len(files) <= 4:
            raise ValueError(f"执行者 {key} 须分配 1 至 4 个文件")
        for path in files:
            if type(path) is not str or path not in allowed_paths:
                raise ValueError(f"执行者 {key} 包含未授权文件")
            if path in assigned:
                raise ValueError("每个授权文件只能分配一次")
            assigned.add(path)

        depends = row["depends"]
        if not _valid_keys(depends, keys - {key}):
            raise ValueError(f"执行者 {key} 的依赖无效")

        model = row["model"] if custom else _DEFAULT_MODEL
        if type(model) is not str or model not in _MODELS:
            raise ValueError(f"执行者 {key} 的模型不受支持")
        result.append(
            {**row, "files": files.copy(), "depends": depends.copy(), "model": model}
        )

    if assigned != allowed_paths:
        raise ValueError("所有授权文件都必须分配")
    levels(result)
    return result


def levels(rows):
    """按最早可执行批次返回编号，每批保持原行序。"""
    pending = list(rows)
    completed = set()
    batches = []
    while pending:
        batch = [row["key"] for row in pending if completed.issuperset(row["depends"])]
        if not batch:
            raise ValueError("执行者依赖存在环")
        batches.append(batch)
        completed.update(batch)
        pending = [row for row in pending if row["key"] not in completed]
    return batches


def affected(rows, keys):
    """按原行序返回指定执行者及其全部下游。"""
    dependencies = {row["key"]: row["depends"] for row in rows}
    if not _valid_keys(keys, dependencies) or not keys:
        raise ValueError("返工编号须为非空且不重复的有效编号列表")

    affected_keys = set(keys)
    for batch in levels(rows):
        for key in batch:
            if affected_keys.intersection(dependencies[key]):
                affected_keys.add(key)
    return [key for key in dependencies if key in affected_keys]
