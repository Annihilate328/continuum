"""Compare source snapshots using only the supplied file bytes."""

from difflib import SequenceMatcher
from hashlib import sha256


def _line_counts(previous: bytes, current: bytes) -> tuple[int | None, int | None]:
    if b"\x00" in previous or b"\x00" in current:
        return None, None

    try:
        old_lines = previous.decode("utf-8").splitlines(keepends=True)
        new_lines = current.decode("utf-8").splitlines(keepends=True)
    except UnicodeDecodeError:
        return None, None

    insertions = deletions = 0
    matcher = SequenceMatcher(None, old_lines, new_lines, autojunk=False)
    for tag, old_start, old_end, new_start, new_end in matcher.get_opcodes():
        if tag in ("insert", "replace"):
            insertions += new_end - new_start
        if tag in ("delete", "replace"):
            deletions += old_end - old_start
    return insertions, deletions


def compare(
    before: dict[str, bytes], after: dict[str, bytes],
) -> list[dict[str, str | int | None]]:
    """Return differences in path order, distinguishing missing and empty files."""
    changes = []
    for path in sorted(before.keys() | after.keys()):
        previous = before.get(path)
        current = after.get(path)
        if previous == current:
            continue

        if previous is None:
            kind = "added"
        elif current is None:
            kind = "removed"
        else:
            kind = "changed"

        insertions, deletions = _line_counts(previous or b"", current or b"")
        changes.append({
            "path": path,
            "kind": kind,
            "before": sha256(previous).hexdigest() if previous is not None else None,
            "after": sha256(current).hexdigest() if current is not None else None,
            "insertions": insertions,
            "deletions": deletions,
        })
    return changes
