"""Classify local changes against the task's delivery digests."""

import re


def classify(rows: list[dict], expected: dict[str, str]) -> list[str]:
    """Return one classification per row in input order."""
    classifications = []
    for row in rows:
        path = row["path"]
        current = row["current"]
        if row["conflict"]:
            classification = "conflict"
        elif row["staged"]:
            classification = "staged"
        elif not row["allowed"]:
            classification = "excluded"
        elif path not in expected:
            classification = "other"
        elif (
            current is not None
            and current == expected[path]
            and re.fullmatch(r"[0-9a-f]{64}", current)
        ):
            classification = "matched"
        else:
            classification = "changed"
        classifications.append(classification)
    return classifications
