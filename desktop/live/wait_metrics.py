"""Summarize actual queue waits by project."""

from datetime import datetime, timedelta


_MICROSECOND = timedelta(microseconds=1)


def _parse_time(value):
    if not isinstance(value, str):
        return None
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    try:
        timestamp = datetime.fromisoformat(value)
    except ValueError:
        return None
    return timestamp if timestamp.tzinfo is not None else None


def _wait_us(row):
    queued = _parse_time(row.get("queued_at"))
    admitted = _parse_time(row.get("admitted_at"))
    if queued is None or admitted is None or admitted < queued:
        return None
    return (admitted - queued) // _MICROSECOND


def summarize(rows):
    """Return queue counts and nearest-rank waits in first-seen project order."""
    projects = {}
    for row in rows:
        project_id = row["project_id"]
        if project_id not in projects:
            projects[project_id] = ({
                "project_id": project_id,
                "admitted": 0,
                "waiting": 0,
                "withdrawn": 0,
                "measured": 0,
                "missing": 0,
                "median_us": None,
                "p95_us": None,
                "max_us": None,
            }, [])

        summary, waits = projects[project_id]
        state = row["state"]
        summary[state] += 1
        if state == "admitted":
            wait = _wait_us(row)
            if wait is not None:
                waits.append(wait)

    for summary, waits in projects.values():
        count = len(waits)
        summary["measured"] = count
        summary["missing"] = summary["admitted"] - count
        if count:
            waits.sort()
            summary["median_us"] = waits[(count + 1) // 2 - 1]
            summary["p95_us"] = waits[(95 * count + 99) // 100 - 1]
            summary["max_us"] = waits[-1]

    return [summary for summary, _ in projects.values()]
