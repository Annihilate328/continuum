"""Assess restart risks from caller-provided service state."""

_ACTIVE_STATUSES = frozenset({"running", "starting", "queued"})
_KNOWN_STATUSES = _ACTIVE_STATUSES | {"completed", "failed"}


def assess(statuses: list[str], pending: int, writing: bool, workflows: list[dict]) -> dict:
    """Count each risk independently and report the first in priority order."""
    counts = {
        "unknown": sum(status not in _KNOWN_STATUSES for status in statuses),
        "active": sum(status in _ACTIVE_STATUSES for status in statuses),
        "approvals": pending,
        "writes": int(writing),
        "refused": sum(workflow["refused"] for workflow in workflows),
        "manual": sum(not workflow["enabled"] for workflow in workflows),
        "waiting": sum(
            workflow["enabled"] and not (workflow["standby"] and workflow["ready"])
            for workflow in workflows
        ),
    }
    issues = [issue for issue, count in counts.items() if count > 0]
    if issues:
        state = issues[0]
    else:
        state = "checkpoint" if workflows else "idle"

    return {"state": state, "counts": counts, "issues": issues}
