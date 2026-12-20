"""Classify project-relative paths in a recoverable workspace manifest."""

import re


_EXTERNAL = (".gitignore", "desktop/icons.js")
_DIRECTORIES = {"desktop/live": "code", "desktop/live/tests": "tests"}
_FILENAME = r"[A-Za-z0-9_][A-Za-z0-9_.-]*\.(?:py|js|css|md|html|cjs)"
_DEVICE_NAME = r"aux|con|prn|nul|com[1-9]|lpt[1-9]"


def classify(paths):
    """Validate a manifest and return sorted path lists without changing it."""
    if not isinstance(paths, list) or not paths:
        raise ValueError("paths must be a non-empty list")

    result = {"code": [], "tests": [], "external": [], "missing": []}
    seen = set()

    for path in paths:
        if not isinstance(path, str):
            raise ValueError("each path must be a string")
        folded = path.casefold()
        if folded in seen:
            raise ValueError(f"duplicate path: {path!r}")
        seen.add(folded)

        if path in _EXTERNAL:
            result["external"].append(path)
            continue

        directory, _, filename = path.rpartition("/")
        if path != "desktop/live/start.cmd":
            stem = filename.partition(".")[0].lower()
            if (
                directory not in _DIRECTORIES
                or ".." in filename
                or not re.fullmatch(_FILENAME, filename)
                or re.fullmatch(_DEVICE_NAME, stem)
            ):
                raise ValueError(f"invalid workspace path: {path!r}")

        result[_DIRECTORIES[directory]].append(path)

    result["missing"] = [path for path in _EXTERNAL if path not in result["external"]]
    return {category: sorted(entries) for category, entries in result.items()}
