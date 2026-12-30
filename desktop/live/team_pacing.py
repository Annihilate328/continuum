"""Summarize dependencies and execution priorities for a validated plan."""


def describe(rows: list[dict], slots: int) -> dict:
    """Return dependency waves, downstream impact, and current root priorities."""
    dependencies = {row["key"]: set(row["depends"]) for row in rows}
    file_counts = {row["key"]: len(row["files"]) for row in rows}

    waves = []
    placed = set()
    while len(placed) < len(dependencies):
        wave = [
            key for key, upstream in dependencies.items()
            if key not in placed and upstream <= placed
        ]
        if not wave:
            raise ValueError("分工依赖存在环或缺失")
        waves.append(wave)
        placed.update(wave)

    downstream = {key: set() for key in dependencies}
    longest_path = dict.fromkeys(dependencies, 1)
    # In reverse wave order, each branch's downstream data is complete.
    for wave in reversed(waves):
        for key in wave:
            for upstream in dependencies[key]:
                downstream[upstream].add(key)
                downstream[upstream].update(downstream[key])
                longest_path[upstream] = max(longest_path[upstream], longest_path[key] + 1)

    impact = {key: len(descendants) for key, descendants in downstream.items()}
    priority = sorted(
        waves[0],
        key=lambda key: (longest_path[key], impact[key], file_counts[key]),
        reverse=True,
    )
    return {
        "waves": waves,
        "front": priority[:slots],
        "waiting": priority[slots:],
        "impact": impact,
        "files": sum(file_counts.values()),
        "depth": len(waves),
    }
