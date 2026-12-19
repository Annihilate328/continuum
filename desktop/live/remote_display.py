"""Normalize GitHub remotes for public display."""

import re


_GITHUB_REMOTE = re.compile(
    r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)"
    r"([A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?)/"
    r"([A-Za-z0-9][A-Za-z0-9_.-]{0,99})"
)
_TOKEN_MARKERS = ("ghp_", "gho_", "ghs_", "ghr_", "ghu_", "github_pat_")


def public_remote(value: str) -> str | None:
    """Return the public repository path for an allowed GitHub remote."""
    match = _GITHUB_REMOTE.fullmatch(value.removesuffix(".git"))
    if match is None:
        return None

    owner, name = match.groups()
    repository = f"{owner}/{name}"
    lowered = repository.lower()
    if any(marker in lowered for marker in _TOKEN_MARKERS):
        return None

    return f"github.com/{repository}"
