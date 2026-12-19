"""Verify the local receipts for a range of commits."""


def trace(base: str, tip: str, commits: list[dict], receipts: list[dict]) -> dict:
    """Return the range status and the matching receipt IDs in commit order."""
    if not commits:
        return {"code": "same" if base == tip else "gap", "ids": []}

    previous = base
    commit_shas = set()
    for commit in commits:
        sha = commit["sha"]
        if sha == base or sha in commit_shas or commit["parents"] != [previous]:
            return {"code": "gap", "ids": []}
        commit_shas.add(sha)
        previous = sha
    if previous != tip:
        return {"code": "gap", "ids": []}

    receipts_by_sha = {}
    for receipt in receipts:
        sha = receipt["sha"]
        if sha not in commit_shas:
            continue
        if sha in receipts_by_sha:
            return {"code": "unrelated", "ids": []}
        receipts_by_sha[sha] = receipt

    ids = []
    seen_ids = set()
    for commit in commits:
        receipt = receipts_by_sha.get(commit["sha"])
        if receipt is None:
            return {"code": "unrelated", "ids": []}
        receipt_id = receipt["id"]
        files = commit["files"]
        if (
            receipt_id in seen_ids
            or receipt["parent"] != commit["parents"][0]
            or not files
            or set(files) != set(receipt["files"])
        ):
            return {"code": "unrelated", "ids": []}
        seen_ids.add(receipt_id)
        ids.append(receipt_id)

    return {"code": "ready", "ids": ids}
