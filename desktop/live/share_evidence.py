"""Summarize shared execution slots for a batch of scheduling receipts."""

from collections import defaultdict


def summarize(rows: list[dict]) -> dict:
    """Summarize validated rows without modifying them."""
    projects = {}
    events = defaultdict(lambda: defaultdict(int))

    for row in rows:
        project = row["project"]
        admit_us = row["admit_us"]
        wait_us = admit_us - row["queued_us"]
        totals = projects.setdefault(
            project, {"turns": 0, "wait_us": 0, "longest_us": 0, "used": 0, "cached": 0},
        )
        totals["turns"] += 1
        totals["wait_us"] += wait_us
        totals["longest_us"] = max(totals["longest_us"], wait_us)
        totals["used"] += row["used"]
        totals["cached"] += row["cached"]

        events[admit_us][project] += 1
        events[row["finish_us"]][project] -= 1

    project_slots = {}
    occupied = peak = overlap_us = previous_us = 0
    for event_us, deltas in sorted(events.items()):
        if len(project_slots) >= 2:
            overlap_us += event_us - previous_us

        # Apply all changes at this boundary before measuring the new occupancy.
        for project, delta in deltas.items():
            slots = project_slots.get(project, 0) + delta
            if slots:
                project_slots[project] = slots
            else:
                project_slots.pop(project, None)
            occupied += delta
        peak = max(peak, occupied)
        previous_us = event_us

    return {
        "projects": dict(sorted(projects.items())),
        "peak": peak,
        "overlap_us": overlap_us,
        "wait_us": sum(totals["wait_us"] for totals in projects.values()),
    }
