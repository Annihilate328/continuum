"""Compute content identities from supplied file names and bytes."""

import hashlib
import json


def identify(files):
    """Return the file count, build digest, and per-file digests."""
    if not isinstance(files, dict) or not files:
        raise ValueError("files must be a non-empty dict")

    digests = {}
    for name, content in files.items():
        if not isinstance(name, str) or not name:
            raise ValueError("file names must be non-empty strings")
        if not isinstance(content, bytes):
            raise ValueError("file contents must be bytes")
        digests[name] = hashlib.sha256(content).hexdigest()

    try:
        payload = json.dumps(
            digests, sort_keys=True, ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError("file names must be UTF-8 encodable") from exc

    return {
        "count": len(digests),
        "sha256": hashlib.sha256(payload).hexdigest(),
        "files": digests,
    }
