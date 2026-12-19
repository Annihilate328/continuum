"""Classify a push outcome from remote readback evidence."""


def classify(
    expected: str,
    before: str | None,
    observed: str | None,
    readable: bool,
    contains: bool | None,
    ever_verified: bool,
) -> str:
    """Return the outcome for one target branch."""
    if not readable:
        return "unknown"
    if observed == expected:
        return "verified"
    if observed is not None and contains is True:
        return "included"
    if ever_verified:
        return "changed"
    if observed == before:
        return "absent"
    return "changed"
