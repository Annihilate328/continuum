"""A read-only projection for the initial dashboard, never used for write validation.

Pending approvals and unfinished work are never limited by a row count. Only the
latest closed workflow per project needs its receipt chain on the landing page.
Statistics and time labels are derived before history is omitted.
"""
from collections import Counter
from datetime import datetime, timezone

DONE = ('accepted', 'stopped')
FINISHED = ('completed', 'cancelled')
RUNNING = ('queued', 'starting', 'running', 'unknown')
PROOFS = {
    'roadmap.link', 'roadmap.verified', 'goal.delivered', 'flow.integrated',
    'flow.reviewed', 'flow.return', 'quality.plan', 'quality.testing',
    'quality.checked', 'quality.released', 'quality.version',
}
REFERENCE = {
    'workflow', 'type', 'task', 'permission', 'phase', 'revision', 'receipt',
    'plan', 'checked', 'accepted', 'test_file', 'start', 'passed', 'checks_event',
    'branch', 'sha256', 'observed', 'build_sha256',
}


def _last(values):
    def stamp(value):
        try:
            time = datetime.fromisoformat(value.replace('Z', '+00:00'))
            return time.astimezone(timezone.utc)
        except (ValueError, AttributeError, TypeError, OverflowError):
            return datetime.min.replace(tzinfo=timezone.utc)
    return max((v for v in values if v), key=stamp, default=None)


def _counts(data):
    # Match UsageBook's known final subtotal. A last reading from an interrupted
    # turn, a running job and a request with no turn are not final consumption.
    rows = {r['request_id']: r for r in data['allocations'] if r['origin'] == 'host'}
    memory = Counter(item['project_id'] for item in data['memory'])
    stats = {}
    for p in ['', *(project['id'] for project in data['projects'])]:
        stats[p] = dict(requests=0, turns=0, complete=0, input=0, output=0,
                        used=0, cached=0, memory=memory[p] if p else sum(memory.values()))
    for j in data['jobs']:
        item = rows.get(j['request_id'])
        complete = (j['status'] not in RUNNING and item
                    and not ((j.get('receipts') or {}).get('finished') or {}).get('reconciled')
                    and all(type(item.get(k)) is int and 0 <= item[k] <= 2**53 - 1
                            for k in ('input', 'output', 'used', 'cached'))
                    and item['input'] + item['output'] == item['used'])
        for p in ('', j['project_id']):
            row = stats[p]
            row['requests'] += 1
            if j.get('turn_id'):
                row['turns'] += 1
                if complete:
                    row['complete'] += 1
                    for k in ('input', 'output', 'used', 'cached'):
                        row[k] += item[k]
    return stats


def _receipt(f):
    if f['phase'] not in DONE:
        return f
    # The UI needs the actual dependency order and file/decision checks for the
    # last result. Historical reports and review notes wait for the details view.
    item = {k: f[k] for k in ('id', 'task_id', 'project_id', 'revision', 'phase', 'nodes',
            'usage', 'updated_at', 'restart', 'paused') if k in f}
    item['branches'] = dict.fromkeys(f.get('branches') or {})
    item['review'] = {k: {'verdict': v.get('verdict')} for k, v in (f.get('review') or {}).items()
                      if isinstance(v, dict)}
    if f.get('development'):
        d = f['development']
        item['development'] = {k: d[k] for k in ('event', 'integration') if k in d}
    if f.get('autonomy'):
        a = f['autonomy']
        item['autonomy'] = {k: a[k] for k in ('state', 'delivery') if k in a}
    if f.get('team'):
        item['team'] = {'rows': [{'key': r['key'], 'files': r.get('files')} for r in f['team'].get('rows', [])]}
    return item


def project(data):
    tasks, flows, jobs = (data[k] for k in ('tasks', 'flows', 'jobs'))
    open_tasks = {(t['project_id'], t['id']) for t in tasks if t['status'] not in FINISHED}
    pending = [a for a in data['approvals'] if not a.get('reply')]
    open_tasks.update((a['project_id'], a['task_id']) for a in pending)
    waiting = [r for r in data['queue'] if r['state'] == 'waiting']
    open_tasks.update((r['project_id'], r['task_id']) for r in waiting)
    open_tasks.update((j['project_id'], j['task_id']) for j in jobs if j['status'] in RUNNING)
    open_tasks.update((g['project_id'], g['bound']) for g in data['templates'] if g.get('bound'))
    active = {f['id'] for f in flows if f['phase'] not in DONE}
    active.update(t['flow_id'] for t in tasks if t.get('flow_id') and (t['project_id'], t['id']) in open_tasks)
    recent = {f['project_id']: f['id'] for f in flows}
    work = active.union(recent.values())
    picked = [f for f in flows if f['id'] in work]
    keep = open_tasks.copy()
    keep.update({t['project_id']: t['id'] for t in tasks}.items())
    for f in picked:
        keep.add((f['project_id'], f['task_id']))
        keep.update((f['project_id'], n['task_id']) for n in f['nodes'].values() if n.get('task_id'))
    events, permissions, amendments = [], {}, {}
    for e in data['events']:
        kind, p, t = e['kind'], e['project_id'], e['task_id']
        v = e['evidence']
        if kind == 'permission' and not t and isinstance(v, dict) and v.get('type') == 'local.project.templates.v1':
            permissions[p] = {**e, 'evidence': {k: v[k] for k in ('type', 'disabled') if k in v}}
        elif kind in PROOFS and isinstance(v, dict) and v.get('workflow') in work:
            if kind == 'roadmap.link':
                keep.add((p, t))
            events.append({**e, 'evidence': {k: x for k, x in v.items() if k in REFERENCE}})
        elif (p, t) in open_tasks and kind == 'task.amend':
            # Keep the current goal for a development preview from the compact
            # homepage. The full history is loaded only on the detail page.
            amendments[p, t] = e
        elif (p, t) in open_tasks and kind in ('task.supervision', 'roadmap.step', 'task.create', 'roadmap.link'):
            events.append(e)
    events.extend(permissions.values())
    events.extend(amendments.values())
    events.sort(key=lambda e: e['id'])
    runs = []
    for j in jobs:
        pair = (j['project_id'], j['task_id'])
        if j.get('flow_id') in active or pair in open_tasks:
            runs.append(j)
        elif j.get('flow_id') in work:
            runs.append({k: j[k] for k in ('project_id', 'task_id', 'request_id', 'flow_id', 'node',
                         'status', 'stage', 'used', 'cached', 'updated_at') if k in j})
        else:
            continue
        keep.add(pair)
    # Explicit top-level fields keep future history collections out by default.
    result = {k: data[k] for k in (
        'projects', 'global_hold', 'host_actions', 'capacity', 'models', 'templates',
        'execution', 'goal_ready', 'workspace_tag', 'nonce', 'metering', 'budget', 'read_at',
        'development_permit', 'development_permits', 'reconcilable_flows', 'restart_readiness',
    ) if k in data}
    usage = data.get('usage')
    result.update(
        landing=dict(format=1, stats=_counts(data), last_event=data['events'][-1]['id'] if data['events'] else None,
                     delivered=[f['id'] for f in flows if (f.get('autonomy') or {}).get('state') == 'delivered']),
        activity_times=dict(
            host=_last(r.get('at') for j in jobs for k in ('thread', 'started', 'finished')
                       if (r := (j.get('receipts') or {}).get(k)) and not r.get('reconciled')),
            meter=_last((j.get('context') or {}).get('at') for j in jobs)),
        usage={'checked': usage.get('checked')} if usage else None,
        events=events, tasks=[t for t in tasks if (t['project_id'], t['id']) in keep],
        jobs=runs, queue=waiting, approvals=pending, flows=[_receipt(f) for f in picked],
        allocations=[r for r in data['allocations'] if (r['project_id'], r['task_id']) in open_tasks],
    )
    return result
