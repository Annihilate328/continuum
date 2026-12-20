"""Evaluate check results for the current build fingerprint."""


def _valid_digest(value):
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(character in "0123456789abcdef" for character in value)
    )


def evaluate(required, results, digest):
    """Return the ordered check states and whether all required checks passed."""
    if not isinstance(required, list) or not required:
        raise ValueError("required 必须是非空列表")
    if not _valid_digest(digest):
        raise ValueError("digest 必须是 64 位小写十六进制字符串")
    if not isinstance(results, list):
        raise ValueError("results 必须是列表")

    states = {}
    for name in required:
        if not isinstance(name, str) or not name or name != name.strip():
            raise ValueError("检查名称必须是非空且首尾无空白的字符串")
        if name in states:
            raise ValueError("required 中的检查名称不能重复")
        states[name] = "missing"

    seen = set()
    for result in results:
        if not isinstance(result, dict) or result.keys() != {"name", "sha256", "exit"}:
            raise ValueError("结果必须恰含 name、sha256 和 exit")
        name = result["name"]
        if not isinstance(name, str) or name not in states or name in seen:
            raise ValueError("结果名称必须在 required 中且不能重复")
        fingerprint = result["sha256"]
        if not _valid_digest(fingerprint):
            raise ValueError("结果的 sha256 必须是 64 位小写十六进制字符串")
        exit_code = result["exit"]
        if exit_code is not None and (
            not isinstance(exit_code, int) or isinstance(exit_code, bool)
        ):
            raise ValueError("结果的 exit 必须是非布尔整数或 None")

        seen.add(name)
        if fingerprint != digest:
            states[name] = "stale"
        elif exit_code is None:
            states[name] = "unknown"
        elif exit_code == 0:
            states[name] = "passed"
        else:
            states[name] = "failed"

    return {"passed": all(state == "passed" for state in states.values()), "states": states}
