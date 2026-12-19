"""Normalize source text and build a reproducible manifest."""

import hashlib
import json
import re


_PATH_COMPONENT = re.compile(r"[A-Za-z0-9_.-]+")


def normalize(raw: bytes) -> bytes:
    """Convert CRLF to LF and validate the source bytes."""
    if not isinstance(raw, bytes):
        raise ValueError("Source must be bytes.")

    normalized = raw.replace(b"\r\n", b"\n")
    if b"\0" in normalized or b"\r" in normalized:
        raise ValueError("Source contains NUL or a standalone CR.")

    try:
        normalized.decode("utf-8")
    except UnicodeDecodeError:
        # The decode error retains the source bytes.
        pass
    else:
        return normalized
    raise ValueError("Source must be valid UTF-8.")


def _validate_path(path: str) -> None:
    if not isinstance(path, str):
        raise ValueError("Invalid source path.")
    if path == ".gitignore":
        return

    for component in path.split("/"):
        if (
            not _PATH_COMPONENT.fullmatch(component)
            or component.startswith(".")
            or component.endswith(".")
            or ".." in component
        ):
            raise ValueError("Invalid source path.")


def index(files: dict[str, bytes]) -> dict:
    """Return the sorted file entries and the aggregate source digest."""
    if not isinstance(files, dict) or not files:
        raise ValueError("Source files must be a nonempty dictionary.")

    entries = []
    seen_paths = set()
    for path, raw in files.items():
        _validate_path(path)
        folded_path = path.lower()
        if folded_path in seen_paths:
            raise ValueError("Source paths must be unique regardless of case.")
        seen_paths.add(folded_path)

        normalized = normalize(raw)
        if not normalized:
            raise ValueError("Source files must be nonempty.")
        entries.append({
            "path": path,
            "sha256": hashlib.sha256(normalized).hexdigest(),
            "bytes": len(normalized),
        })

    entries.sort(key=lambda entry: entry["path"])
    serialized = json.dumps(entries, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return {
        "files": entries,
        "sha256": hashlib.sha256(serialized).hexdigest(),
        "bytes": sum(entry["bytes"] for entry in entries),
    }
