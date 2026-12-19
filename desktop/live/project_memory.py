"""Ground opt-in planning notes in immutable, scoped delivery receipts."""
import re
from oversight import require


def sources(data):
    from memory_digest import compact
    tasks = {(t['project_id'], t['id']): t for t in data['tasks']}
    flows = {f['id']: f for f in data.get('flows', [])}
    verified = {}
    for e in data['events']:
        v = e.get('evidence')
        if e['kind'] == 'roadmap.verified' and isinstance(v, dict) and v.get('type') == 'roadmap.verified.v1':
            verified[e['project_id'], v.get('receipt')] = e
    results = []
    for e in data['events']:
        if e['kind'] != 'goal.delivered':
            continue
        p, task, v = e['project_id'], e['task_id'], e['evidence']
        t = tasks.get((p, task))
        f = flows.get(v.get('workflow')) if isinstance(v, dict) else None
        if not f or not t or t['status'] != 'completed' or f['project_id'] != p or f['task_id'] != task:
            continue
        a = f.get('autonomy', {})
        d = f.get('development', {}).get('integration', {})
        if not (f['phase'] == 'accepted' and a.get('state') == 'delivered' and a.get('delivery') == e['id']
                and d.get('verified') and d.get('sha256') == v.get('sha256') and d.get('files') == v.get('files')):
            continue
        check = verified.get((p, e['id']))
        if check:
            plan = tasks.get((p, check['task_id']))
            value = check['evidence']
            if not (plan and plan['status'] == 'completed' and value.get('workflow') == f['id']
                    and value.get('sha256') == d['sha256']):
                continue
            t = plan
        elif any(ev['kind'] == 'roadmap.link' and ev['project_id'] == p and
                 ev['evidence'].get('workflow') == f['id'] for ev in data['events']):
            # Branch work can finish before the parent has accepted it.
            continue
        origin = check or e
        evidence = origin['evidence']
        raw = dict(event=origin['id'], task=t['id'], summary=evidence.get('summary', ''),
                   limits=evidence.get('limits', '仅对应这次交付，当前版本需重新核对。'))
        try:
            note = compact([raw])[0]
        except ValueError:
            continue
        if re.search(r'(?i)(?:\.private|bearer\s|-----BEGIN |sk-[a-z0-9]{12}|(?:password|api[_-]?key|secret)\s*[:=])',
                     note['summary'] + ' ' + note['limits']):
            continue
        results.append(dict(note, project_id=p, title=t['title'], pending=False, workflow=f['id'],
                            delivery=e['id'], accepted_at=origin['recorded_at'],
                            files=[r['path'] for r in d['files']]))
    return results


def resolve(data, pid, team):
    if not team or not team.get('memory'):
        return []
    from memory_digest import compact
    choices = {item['event']: item for item in sources(data) if item['project_id'] == pid}
    require(all(e in choices for e in team['memory']), '所选记忆已变化或不属于本项目，请重新选择。', 'conflict')
    return compact([choices[e] for e in team['memory']])


def attach(f, data):
    team = f['team']
    selected = resolve(data, f['project_id'], team['settings'])
    if selected:
        team['context'] = selected


def verify(f, data):
    team = f['team']
    if 'context' in team or 'memory' in team['settings']:
        require(team.get('context') == resolve(data, f['project_id'], team['settings']),
                '已选记忆与验收记录不符，请核对来源。')
