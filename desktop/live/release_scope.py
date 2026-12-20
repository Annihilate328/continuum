"""Verify the contents of a prechecked release archive."""

import hashlib
import json


def audit(actual, declared, required):
    """Validate the release inventory and summarize the verified file bytes."""
    if not required or not (actual.keys() == declared.keys() == required):
        raise ValueError("Release file names do not match the required inventory")

    digests = {}
    total_bytes = 0
    for name, content in actual.items():
        digest = hashlib.sha256(content).hexdigest()
        if digest != declared[name]:
            raise ValueError("Release file digest does not match the manifest")
        digests[name] = digest
        total_bytes += len(content)

    inventory = json.dumps(
        digests, ensure_ascii=True, sort_keys=True, separators=(",", ":"),
    ).encode("ascii")
    return {
        "files": len(digests),
        "bytes": total_bytes,
        "inventory": hashlib.sha256(inventory).hexdigest(),
    }
