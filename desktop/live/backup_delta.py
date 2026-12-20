"""Compare execution coverage between the management database and a backup."""


def compare(live, saved):
    """Return aggregate counts for validated request-to-summary dictionaries."""
    total = len(live)
    if saved is None:
        return {
            "state": "absent",
            "total": total,
            "saved": None,
            "same": None,
            "missing": None,
            "changed": None,
            "extra": None,
        }

    same = changed = 0
    for request_id, summary in live.items():
        if request_id not in saved:
            continue
        if summary == saved[request_id]:
            same += 1
        else:
            changed += 1

    saved_total = len(saved)
    shared = same + changed
    missing = total - shared
    extra = saved_total - shared
    if changed or extra:
        state = "diverged"
    elif missing:
        state = "behind"
    else:
        state = "current"

    return {
        "state": state,
        "total": total,
        "saved": saved_total,
        "same": same,
        "missing": missing,
        "changed": changed,
        "extra": extra,
    }
