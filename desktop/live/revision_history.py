"""Build delivery history from records already collected by the controller."""


_FILE_FIELDS = ("path", "action", "before", "after", "size")


def build_history(attempts: list[dict]) -> list[dict]:
    """Return ordered deliveries with their predecessor and individual review."""
    history = []
    seen_ids = set()
    seen_attempts = set()

    for entry in attempts:
        request_id = entry["id"]
        branch = entry["branch"]
        attempt = entry["attempt"]
        used = entry["used"]
        cached = entry["cached"]

        if not isinstance(request_id, str) or not request_id:
            raise ValueError("id must be a non-empty string")
        if branch not in ("a", "b", "c", "d"):
            raise ValueError("unrecognised branch")
        if type(attempt) is not int or attempt < 1:
            raise ValueError("attempt must be a positive integer")
        for name, count in (("used", used), ("cached", cached)):
            if count is not None and (type(count) is not int or count < 0):
                raise ValueError(f"{name} must be a non-negative integer or None")

        branch_attempt = (branch, attempt)
        if request_id in seen_ids:
            raise ValueError("duplicate delivery id")
        if branch_attempt in seen_attempts:
            raise ValueError("duplicate attempt within a branch")
        seen_ids.add(request_id)
        seen_attempts.add(branch_attempt)

        history.append({
            "id": request_id,
            "branch": branch,
            "attempt": attempt,
            "used": used,
            "cached": cached,
            "files": _copy_files(entry["files"]),
            "review": _copy_review(entry.get("review")),
        })

    history.sort(key=lambda entry: (entry["branch"], -entry["attempt"]))
    newer_entry = None
    for entry in history:
        entry["current"] = newer_entry is None or newer_entry["branch"] != entry["branch"]
        entry["previous"] = None
        if not entry["current"]:
            newer_entry["previous"] = entry["id"]
        newer_entry = entry
    return history


def _copy_review(review: dict | None) -> dict | None:
    if review is None:
        return None
    if not isinstance(review, dict):
        raise ValueError("review must be a dictionary or None")

    verdict = review["verdict"]
    if verdict not in ("pass", "revise", "blocked"):
        raise ValueError("review verdict must be pass, revise, or blocked")
    return {"id": review["id"], "verdict": verdict, "reason": review["reason"]}


def _copy_files(files: list[dict]) -> list[dict]:
    if not isinstance(files, list) or not files:
        raise ValueError("files must be a non-empty list")

    changes = []
    for file in files:
        change = {field: file[field] for field in _FILE_FIELDS}
        if change["action"] not in ("add", "modify"):
            raise ValueError("file action must be add or modify")
        if change["action"] == "add" and change["before"] is not None:
            raise ValueError("added files must have before set to None")
        changes.append(change)
    return changes
