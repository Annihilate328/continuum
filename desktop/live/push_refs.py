"""Parse Git branch reference listings."""

import re


_HEAD_PREFIX = b"refs/heads/"
_OBJECT_ID = re.compile(rb"[0-9a-f]+")
_SEGMENT = re.compile(rb"[A-Za-z0-9_.-]+")
_INVALID_LISTING = "Invalid Git branch reference listing"


def parse_heads(raw: bytes, width: int) -> dict[str, str]:
    """Return the full branch references and object IDs in a Git listing."""
    if width not in (40, 64):
        raise ValueError("Invalid Git object ID width")
    if not raw:
        return {}

    heads: dict[str, str] = {}
    zero_id = b"0" * width
    listing = raw.replace(b"\r\n", b"\n").removesuffix(b"\n")
    for line in listing.split(b"\n"):
        object_id, separator, ref = line.partition(b"\t")
        if (
            not separator
            or len(object_id) != width
            or not _OBJECT_ID.fullmatch(object_id)
            or object_id == zero_id
            or not ref.startswith(_HEAD_PREFIX)
        ):
            raise ValueError(_INVALID_LISTING)

        for segment in ref[len(_HEAD_PREFIX):].split(b"/"):
            folded = segment.lower()
            if (
                not _SEGMENT.fullmatch(segment)
                or folded.startswith(b".")
                or folded.endswith((b".", b".lock"))
                or b".." in folded
                or b".private" in folded
            ):
                raise ValueError(_INVALID_LISTING)

        name = ref.decode("ascii")
        if name in heads:
            raise ValueError(_INVALID_LISTING)
        heads[name] = object_id.decode("ascii")

    return heads
