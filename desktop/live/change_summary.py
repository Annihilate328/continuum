"""Build a JSON-compatible preview of changes between two source texts."""

from difflib import SequenceMatcher
from itertools import islice


_CONTEXT = 3
_ROW_LIMIT = 300


def build_change(path: str, before: str, after: str) -> dict:
    """Count all changed lines and return at most 300 preview rows."""
    old = before.splitlines()
    new = after.splitlines()
    changes = list(_changed_ranges(old, new))
    rows = list(islice(_preview_rows(old, new, changes), _ROW_LIMIT + 1))
    return {
        "path": path,
        "added": sum(new_end - new_start for _, _, new_start, new_end in changes),
        "removed": sum(old_end - old_start for old_start, old_end, _, _ in changes),
        "truncated": len(rows) > _ROW_LIMIT,
        "rows": rows[:_ROW_LIMIT],
    }


def _changed_ranges(old, new):
    # Preserve matching edges even when the matcher skips frequent lines.
    start = 0
    old_end, new_end = len(old), len(new)
    shared_length = min(old_end, new_end)
    while start < shared_length and old[start] == new[start]:
        start += 1
    while old_end > start and new_end > start and old[old_end - 1] == new[new_end - 1]:
        old_end -= 1
        new_end -= 1

    old_middle = old[start:old_end]
    new_middle = new[start:new_end]
    # Use the same alignment in both directions. The longer side goes second
    # because autojunk filters frequent lines from that side's search index.
    reverse = (len(old_middle), old_middle) > (len(new_middle), new_middle)
    first, second = (new_middle, old_middle) if reverse else (old_middle, new_middle)
    matcher = SequenceMatcher(None, first, second, autojunk=True)
    for kind, first_start, first_end, second_start, second_end in matcher.get_opcodes():
        if kind == "equal":
            continue
        if reverse:
            first_start, second_start = second_start, first_start
            first_end, second_end = second_end, first_end
        yield (
            start + first_start,
            start + first_end,
            start + second_start,
            start + second_end,
        )


def _preview_rows(old, new, changes):
    if not changes:
        return

    old_cursor = new_cursor = 0
    for index, (old_start, old_end, new_start, new_end) in enumerate(changes):
        yield from _context_rows(
            old, old_cursor, new_cursor, old_start - old_cursor,
            following_change=True, preceding_change=index > 0,
        )
        for line in range(old_start, old_end):
            yield {"kind": "del", "old": line + 1, "new": None, "text": old[line]}
        for line in range(new_start, new_end):
            yield {"kind": "add", "old": None, "new": line + 1, "text": new[line]}
        old_cursor, new_cursor = old_end, new_end

    yield from _context_rows(
        old, old_cursor, new_cursor, len(old) - old_cursor,
        following_change=False, preceding_change=True,
    )


def _context_rows(old, old_start, new_start, length, *, following_change, preceding_change):
    head_end = min(length, _CONTEXT) if preceding_change else 0
    tail_start = max(head_end, length - _CONTEXT) if following_change else length
    for offset in range(head_end):
        yield {
            "kind": "same", "old": old_start + offset + 1,
            "new": new_start + offset + 1, "text": old[old_start + offset],
        }
    if head_end < tail_start:
        yield {"kind": "gap", "old": None, "new": None, "text": ""}
    for offset in range(tail_start, length):
        yield {
            "kind": "same", "old": old_start + offset + 1,
            "new": new_start + offset + 1, "text": old[old_start + offset],
        }
