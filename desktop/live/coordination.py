"""Rank ready branches within a single task."""


def rank(rows, ready, slots):
    """Return queue suggestions and downstream metrics for each branch."""
    branches = {row["key"]: row for row in rows}
    children = {key: [] for key in branches}
    for key, row in branches.items():
        for prerequisite in row["depends"]:
            children[prerequisite].append(key)

    depth = {}
    descendants = {}

    def measure(key):
        if key in depth:
            return

        longest = 1
        downstream = set()
        for child in children[key]:
            measure(child)
            longest = max(longest, depth[child] + 1)
            downstream.add(child)
            downstream.update(descendants[child])

        depth[key] = longest
        descendants[key] = downstream

    for key in branches:
        measure(key)

    unlock = {key: len(descendants[key]) for key in branches}
    ready_keys = set(ready)
    order = sorted(
        (key for key in branches if key in ready_keys),
        key=lambda key: (depth[key], unlock[key], len(branches[key]["files"])),
        reverse=True,
    )
    return {"order": order, "front": order[:slots], "depth": depth, "unlock": unlock}
