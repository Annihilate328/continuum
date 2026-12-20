def channels(keys):
    """Group state fields by refresh channel, preserving order within each group."""
    channel_by_key = {
        "jobs": "work",
        "flows": "work",
        "tasks": "work",
        "restart_readiness": "work",
        "host_actions": "approval",
        "approvals": "approval",
        "queue": "queue",
        "queue_history": "queue",
        "capacity": "queue",
        "resources": "queue",
        "decisions": "queue",
        "resource_advice": "queue",
        "overlaps": "queue",
        "share_summary": "queue",
        "usage": "usage",
        "allocations": "usage",
        "budget": "usage",
        "historical": "usage",
        "metering": "usage",
        "events": "history",
        "memory": "history",
    }
    groups = {}
    for key in keys:
        channel = channel_by_key.get(key, "control")
        groups.setdefault(channel, []).append(key)
    return groups
