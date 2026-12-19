"""Parse NUL-delimited Git porcelain v1 status output."""


def parse_status(raw: bytes) -> list[dict]:
    """Return changes in input order, preserving both paths where present."""
    if not raw:
        return []

    try:
        status = raw.decode("utf-8")
    except UnicodeDecodeError:
        status = None
    if status is None:
        raise ValueError("Invalid UTF-8 in Git status")
    if not status.endswith("\0"):
        raise ValueError("Missing Git status record terminator")

    records = iter(status[:-1].split("\0"))
    changes = []
    for record in records:
        if len(record) < 4 or record[2] != " ":
            raise ValueError("Invalid Git status record")

        xy = record[:2]
        x, y = xy
        allowed = " MTADRCUm?!"
        if (
            x not in allowed or y not in allowed or xy == "  "
            or ((x in "?!" or y in "?!") and x != y)
        ):
            raise ValueError("Invalid Git status code")

        original = None
        if x in "RC" or y in "RC":
            original = next(records, None)
            if not original:
                raise ValueError("Missing original path in Git status")

        conflict = xy in {"DD", "AU", "UD", "UA", "DU", "AA", "UU"}
        changes.append({
            "path": record[3:],
            "original": original,
            "x": x,
            "y": y,
            "staged": not conflict and x not in " ?!",
            "conflict": conflict,
        })
    return changes
