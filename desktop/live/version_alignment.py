"""Compare version manifests of paths and raw file bytes."""


def _validate_manifest(manifest, name):
    if not isinstance(manifest, dict):
        raise ValueError(f"{name} must be a dict")

    for path, content in manifest.items():
        if not isinstance(path, str) or not path:
            raise ValueError(f"{name} paths must be non-empty strings")
        if not isinstance(content, bytes):
            raise ValueError(f"{name} contents must be bytes")


def compare(expected, actual):
    """Classify complete paths, treating CRLF and LF as equivalent."""
    _validate_manifest(expected, "expected")
    _validate_manifest(actual, "actual")

    same = []
    changed = []
    for path in sorted(expected.keys() & actual.keys()):
        expected_content = expected[path].replace(b"\r\n", b"\n")
        actual_content = actual[path].replace(b"\r\n", b"\n")
        if expected_content == actual_content:
            same.append(path)
        else:
            changed.append(path)

    return {
        "same": same,
        "changed": changed,
        "missing": sorted(expected.keys() - actual.keys()),
        "extra": sorted(actual.keys() - expected.keys()),
    }
