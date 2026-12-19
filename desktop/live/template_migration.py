"""Convert project templates to and from the portable version 1 format."""

import re


_PATH_PREFIX = "desktop/live/"
_PATH_PATTERN = re.compile(r"(?:tests/)?([A-Za-z0-9_][A-Za-z0-9_.-]*\.(?:py|js|cjs|css|html|md))")
_RESERVED_NAMES = frozenset({
    "con", "prn", "aux", "nul",
    *(f"com{number}" for number in range(1, 10)),
    *(f"lpt{number}" for number in range(1, 10)),
})
_TEMPLATE_KEYS = frozenset({"inputs", "targets", "parallel", "rounds"})
_TARGET_KEYS = frozenset({"a", "b"})
_PROFILE_KEYS = frozenset({"version", "inputs", "a", "b", "parallel", "rounds"})


def _has_keys(value, keys):
    return (
        type(value) is dict
        and len(value) == len(keys)
        and all(type(key) is str and key in keys for key in value)
    )


def _validate_options(value):
    parallel = value["parallel"]
    rounds = value["rounds"]
    if type(parallel) is not int or parallel not in (1, 2):
        raise ValueError("Invalid parallel value")
    if type(rounds) is not int or rounds not in (0, 1):
        raise ValueError("Invalid rounds value")
    return parallel, rounds


def _convert_paths(paths, seen, *, exporting):
    if type(paths) is not list or not 1 <= len(paths) <= 32:
        raise ValueError("Invalid path list")

    converted = []
    for path in paths:
        if type(path) is not str:
            raise ValueError("Invalid path")
        if exporting and not path.startswith(_PATH_PREFIX):
            raise ValueError("Invalid path prefix")
        suffix = path[len(_PATH_PREFIX):] if exporting else path
        if not 1 <= len(suffix) <= 120:
            raise ValueError("Invalid path length")
        match = _PATH_PATTERN.fullmatch(suffix)
        if match is None:
            raise ValueError("Invalid path")
        if match[1].partition(".")[0].lower() in _RESERVED_NAMES:
            raise ValueError("Reserved filename")

        normalized = suffix.lower()
        if normalized in seen:
            raise ValueError("Duplicate path")
        seen.add(normalized)
        converted.append(suffix if exporting else _PATH_PREFIX + suffix)
    return converted


def export_profile(value):
    """Validate an old template and return its portable profile."""
    if not _has_keys(value, _TEMPLATE_KEYS):
        raise ValueError("Invalid template fields")
    targets = value["targets"]
    if not _has_keys(targets, _TARGET_KEYS):
        raise ValueError("Invalid target fields")
    parallel, rounds = _validate_options(value)

    seen = set()
    return {
        "version": 1,
        "inputs": _convert_paths(value["inputs"], seen, exporting=True),
        "a": _convert_paths(targets["a"], seen, exporting=True),
        "b": _convert_paths(targets["b"], seen, exporting=True),
        "parallel": parallel,
        "rounds": rounds,
    }


def import_profile(profile):
    """Validate a portable profile and return a template for revalidation."""
    if not _has_keys(profile, _PROFILE_KEYS):
        raise ValueError("Invalid profile fields")
    version = profile["version"]
    if type(version) is not int or version != 1:
        raise ValueError("Invalid profile version")
    parallel, rounds = _validate_options(profile)

    seen = set()
    return {
        "inputs": _convert_paths(profile["inputs"], seen, exporting=False),
        "targets": {
            "a": _convert_paths(profile["a"], seen, exporting=False),
            "b": _convert_paths(profile["b"], seen, exporting=False),
        },
        "parallel": parallel,
        "rounds": rounds,
    }
