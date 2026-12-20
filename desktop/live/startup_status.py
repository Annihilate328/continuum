"""Summarize the results supplied by the local startup checks."""

_REQUIRED = ("python", "sqlite", "web", "database")
_OPTIONAL = ("git", "node", "codex", "host")
_ORDERED_CHECKS = _REQUIRED + _OPTIONAL


def summarize(items: list[dict]) -> dict:
    """Treat missing and repeated check IDs as unverified."""
    statuses = {}
    for item in items:
        check_id = item["id"]
        if check_id in _ORDERED_CHECKS:
            statuses[check_id] = None if check_id in statuses else item["status"]

    found = [check_id for check_id in _ORDERED_CHECKS if statuses.get(check_id) == "ok"]
    required = [check_id for check_id in _REQUIRED if check_id not in found]
    optional = [check_id for check_id in _OPTIONAL if check_id not in found]
    return {
        "ready": not required,
        "required": required,
        "optional": optional,
        "found": found,
    }
