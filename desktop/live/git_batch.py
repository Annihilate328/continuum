"""Validate Git batch output against an ordered list of expected blobs."""

import re
from hashlib import sha256


_LOWER_HEX = re.compile(r"[0-9a-f]+")
_INVALID_BATCH = "Invalid Git batch data"


def _is_lower_hex(value: object, width: int) -> bool:
    return (
        type(value) is str
        and len(value) == width
        and _LOWER_HEX.fullmatch(value) is not None
    )


def validate(raw: bytes, entries: list[dict], width: int) -> None:
    """Raise ValueError unless the batch exactly matches the expected blobs."""
    if (
        type(raw) is not bytes
        or type(entries) is not list
        or not entries
        or type(width) is not int
        or width not in (40, 64)
    ):
        raise ValueError(_INVALID_BATCH)

    content = memoryview(raw)
    offset = 0
    for entry in entries:
        if type(entry) is not dict:
            raise ValueError(_INVALID_BATCH)
        fields = {
            key: value
            for key, value in entry.items()
            if type(key) is str and key in ("oid", "blob", "bytes")
        }
        oid = fields.get("oid")
        blob = fields.get("blob")
        size = fields.get("bytes")
        if (
            not _is_lower_hex(oid, width)
            or not _is_lower_hex(blob, 64)
            or type(size) is not int
            or not 0 < size < len(raw) - offset
        ):
            raise ValueError(_INVALID_BATCH)

        header = f"{oid} blob {size}\n".encode("ascii")
        if not raw.startswith(header, offset):
            raise ValueError(_INVALID_BATCH)

        body_start = offset + len(header)
        body_end = body_start + size
        if body_end >= len(raw) or raw[body_end] != 0x0A:
            raise ValueError(_INVALID_BATCH)
        if sha256(content[body_start:body_end]).hexdigest() != blob:
            raise ValueError(_INVALID_BATCH)
        offset = body_end + 1

    if offset != len(raw):
        raise ValueError(_INVALID_BATCH)
