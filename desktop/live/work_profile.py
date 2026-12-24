"""Read-only timing summaries. No inference about user latency, causality or actual work from registrations."""
from collections import Counter
from datetime import datetime, timezone

import creation_contract as contract
import oversight
import wait_metrics


def coverage(intervals, total):
    """Half-open intervals. A triple overlap occupies one wall interval, not three pairwise ones."""
    end = None
    covered = accumulated = 0
    for lo, hi in sorted(intervals):
        accumulated += hi - lo
        covered += max(0, hi - (lo if end is None else max(lo, end)))
        end = hi if end is None else max(end, hi)
    return dict(total=total, measured=len(intervals), cumulative=accumulated if intervals else None,
                covered=covered if intervals else None)


def registrations(history, agents):
    """Only active → returned. No time before activation or after handback."""
    starts, ends = {}, {}
    for event in history:
        if event['kind'] != 'assignment.transition':
            continue
        aid = event['assignment_id']
        if event['status'] == 'active':
            starts[aid] = event.get('recorded_at')
        elif event['status'] == 'returned':
            ends[aid] = event.get('recorded_at')
    intervals = []
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    for agent in agents:
        aid = agent['id']
        a = wait_metrics._parse_time(starts.get(aid))
        b = wait_metrics._parse_time(ends.get(aid))
        if a and b and a <= b:
            intervals.append(((a - epoch) // wait_metrics._MICROSECOND, (b - epoch) // wait_metrics._MICROSECOND))
    return coverage(intervals, len(agents))


def host(runs, queue=(), *, attempts=()):
    """Per selected task and its linked branches. Keep queue samples separate from host seconds."""
    intervals = []
    stages = Counter()
    labels = {}
    for uid, revised in attempts:
        for role in (*contract.ROLES, 'audit'):
            label = {'build':'repair', 'test':'retest'}.get(role, role) if revised else role
            labels[contract.role_id(uid, role)] = label
    for _, _, start, end, job in oversight.host_intervals(runs):
        intervals.append((start, end))
        stages[labels.get(job['request_id'], 'other')] += end - start
    result = dict(host_s=coverage(intervals, len(runs)), stages_s=dict(stages))
    if queue:
        result['queue'] = wait_metrics.summarize(queue)[0]
    return result
