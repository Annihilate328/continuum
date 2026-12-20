"""Compare accepted delivery digests with other excerpts and current digests."""


def assess(records: list[dict], live: dict) -> dict:
    """Report the highest-priority finding and its paths for each event."""
    first_digests = {}
    conflicting_paths = set()
    for record in records:
        for path, digest in record["files"].items():
            if first_digests.setdefault(path, digest) != digest:
                conflicting_paths.add(path)

    result = {}
    for record in records:
        event = record["event"]
        files = record["files"]
        conflicts = conflicting_paths.intersection(files)
        if conflicts:
            result[event] = {"state": "conflict", "paths": sorted(conflicts)}
            continue

        unknown = []
        stale = []
        for path, accepted_digest in files.items():
            current_digest = live.get(path)
            if current_digest is None:
                unknown.append(path)
            elif current_digest != accepted_digest:
                stale.append(path)

        if unknown:
            result[event] = {"state": "unknown", "paths": sorted(unknown)}
        elif stale:
            result[event] = {"state": "stale", "paths": sorted(stale)}
        else:
            result[event] = {"state": "current", "paths": []}

    return result
