"""Resolve file mentions against caller-supplied relative paths."""


def resolve(mentions, available):
    """Return distinct matches, unknown mentions, and ambiguous mentions in order."""
    by_path = {}
    by_name = {}
    for path in available:
        normalized = path.replace("\\", "/").casefold()
        name = normalized.rsplit("/", 1)[-1]
        by_path.setdefault(normalized, set()).add(path)
        by_name.setdefault(name, set()).add(path)

    result = {"found": [], "unknown": [], "ambiguous": []}
    for mention in mentions:
        normalized = mention.replace("\\", "/").casefold()
        index = by_path if "/" in normalized else by_name
        matches = index.get(normalized)
        if not matches:
            result["unknown"].append(mention)
        elif len(matches) == 1:
            result["found"].append(next(iter(matches)))
        else:
            result["ambiguous"].append(mention)

    return {key: list(dict.fromkeys(values)) for key, values in result.items()}
