"""Describe tracking relationships between locally recorded Git references."""

import re


_COUNTS = re.compile(r"([0-9]{1,12})[ \t]+([0-9]{1,12})(?:\r?\n)?")


def relation(
    head: str | None, upstream: str | None, recorded: str | None, counts: str | None
) -> dict:
    """Return the local tracking state and commit counts, when known."""
    if head is None:
        return {"state": "unborn", "ahead": None, "behind": None}
    if upstream is None:
        return {"state": "untracked", "ahead": None, "behind": None}
    if recorded is None:
        return {"state": "unavailable", "ahead": None, "behind": None}
    if head == recorded:
        return {"state": "same", "ahead": 0, "behind": 0}

    match = _COUNTS.fullmatch(counts) if counts is not None else None
    if match is None:
        return {"state": "unknown", "ahead": None, "behind": None}

    ahead, behind = map(int, match.groups())
    if ahead and behind:
        state = "diverged"
    elif ahead:
        state = "ahead"
    elif behind:
        state = "behind"
    else:
        return {"state": "unknown", "ahead": None, "behind": None}
    return {"state": state, "ahead": ahead, "behind": behind}
