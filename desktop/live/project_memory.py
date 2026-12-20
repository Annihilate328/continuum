"""Ground opt-in planning notes in immutable, scoped delivery receipts."""
import re
from oversight import require


def _prose(value):
    if not isinstance(value,str):
        return value
    # Drop attachment targets before excerpt limits are applied. Do not open or render the links.
    value=re.sub(r'!?\[([^\]\n]{1,180})\]\([^()\n]{1,550}\)', r'\1',value)
    return value.replace('\u200b','').strip()


def sources(data, *, legacy=False):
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
        if a.get('branch_only') and not any(ev['kind']=='quality.released' and ev['project_id']==p
                and ev['source']=='本机质量核对 · 整版功能' and ev['evidence'].get('workflow')==f['id']
                and ev['evidence'].get('receipt')==e['id'] for ev in data['events']):
            continue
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
        if not legacy:
            for field in ('limits','summary'):
                raw[field]=_prose(raw[field])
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


def _selected(data,pid,ids,*,legacy=False):
    require(type(ids) is list and 1<=len(ids)<=3 and all(type(i) is int and i>0 for i in ids)
            and len(ids)==len(set(ids)), '请选择一至三条不同的验收记录。','invalid')
    choices = {item['event']: item for item in sources(data,legacy=legacy) if item['project_id'] == pid}
    require(all(e in choices for e in ids), '所选记忆已变化或不属于本项目，请重新选择。', 'conflict')
    return [choices[e] for e in ids]


def check_records(data, pid, notes):
    """Hash only the selected, sealed branch outputs. Never follow a path from the client."""
    from pathlib import Path
    import stat
    import memory_scope
    import store
    import workspaces as ws
    project = next((p for p in data['projects'] if p['id']==pid),None)
    require(project and Path(project['root'])==ws.ROOT,'只能复核当前工作区的交付。','conflict')
    events = {e['id']: e for e in data['events'] if e['project_id']==pid and e['kind']=='goal.delivered'}
    records,paths,live=[],{},{}
    for note in notes:
        evidence=events[note['delivery']]['evidence']
        files={}
        for item in evidence['files']:
            path=item['path']
            key=path.casefold()
            require(path.startswith('desktop/live/') and key not in files
                    and re.fullmatch('[0-9a-f]{64}',item['after'] or ''),'交付文件记录不完整。','conflict')
            files[key]=item['after']
            paths[key]=path
        require(files,'缺少可复核的交付文件。','conflict')
        records.append(dict(event=note['event'],files=files))
    for key,name in paths.items():
        try:
            path=ws.source(name)
            for part in (path,path.parent,path.parent.parent):
                require(not getattr(part.lstat(),'st_file_attributes',0) &
                        (stat.FILE_ATTRIBUTE_HIDDEN|stat.FILE_ATTRIBUTE_SYSTEM),
                        '不可读取隐藏或系统文件。')
            live[key]=ws.digest(ws.read(path))
        except (store.StoreError, OSError, ValueError):
            live[key]=None
    checks=memory_scope.assess(records,live)
    return [dict(event=v['event'],state=checks[v['event']]['state'],files=len(v['files']),
                 paths=[paths[p] for p in checks[v['event']]['paths']]) for v in records]


def preview(server, cmd):
    import jobs
    import orchestrator
    import template_access as access
    require(set(cmd)=={'project_id','events'} and type(cmd['project_id']) is str,
            '只接受项目和验收记录编号。','invalid')
    pid=cmd['project_id']
    require(access.trusted(server.db,server.access) and pid==server.access.get('project_id'),
            '请在已授权工作区核对。')
    with server.gate,jobs._transaction(server.db) as db:
        data=orchestrator.data_in(db)
        notes=_selected(data,pid,cmd['events'])
        return dict(project_id=pid,checks=check_records(data,pid,notes),checked=jobs._now())


def resolve(data, pid, team, *, current=True, legacy=False):
    if not team or not team.get('memory'):
        return []
    from memory_digest import compact
    notes=_selected(data,pid,team['memory'],legacy=legacy)
    if current:
        checks=check_records(data,pid,notes)
        for item in checks:
            state=item['state']
            reason={'stale':'交付文件已变化','unknown':'无法核对当前交付文件',
                    'conflict':'所选摘录引用了不同版本'}.get(state,'交付记录不完整')
            require(state=='current', f"记忆 #{item['event']} · {reason}。请复核来源或取消引用。",'conflict')
    return compact(notes)


def validate_for_plan(f,data):
    team=f.get('team')
    if team and team['settings'].get('memory'):
        require(team.get('context')==resolve(data,f['project_id'],team['settings']),
                '规划前复核发现交付记录已变化，请重新选择。','conflict')


def attach(f, data):
    team = f['team']
    selected = resolve(data, f['project_id'], team['settings'])
    if selected:
        team['context'] = selected


def verify(f, data):
    team = f['team']
    if 'context' in team or 'memory' in team['settings']:
        expected = resolve(data,f['project_id'],team['settings'],current=False)
        # Old deliveries are bound to the exact excerpt in their one-time grant.
        require(team.get('context') == expected or team.get('context') ==
                resolve(data,f['project_id'],team['settings'],current=False,legacy=True),
                '已选记忆与验收记录不符，请核对来源。')
