"""Read historical priorities, queue positions and admission evidence."""
from datetime import datetime,timedelta
import json
import hashlib


AGING_SECONDS=300
NORMAL=1
HIGHEST=2


def capacity(events):
    from oversight import MAX_PARALLEL
    prior=next((e for e in reversed(events) if e['kind']=='control.capacity'),None)
    revision, limit = getattr(events, 'settings', {}).get('control.capacity', (0, 0))
    if revision and (not prior or revision > prior['id']):
        return dict(limit=limit, revision=revision, maximum=MAX_PARALLEL)
    return dict(limit=prior['evidence']['limit'] if prior else MAX_PARALLEL,
                revision=prior['id'] if prior else 0,maximum=MAX_PARALLEL)


def priority(events,pid,tid):
    row=next((e for e in reversed(events) if e['kind']=='control.priority'
              and (e['project_id'],e['task_id'])==(pid,tid)),None)
    return dict(level=row['evidence']['level'] if row else NORMAL,revision=row['id'] if row else 0)


def decisions(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='admission_decisions'").fetchone():
        return []
    return [dict(r,candidates=json.loads(r['candidates']),
                 digest=hashlib.sha256(r['request_id'].encode()).hexdigest()) for r in
            db.execute("SELECT * FROM admission_decisions ORDER BY rowid")]


def rank(events,flow,row,at):
    pr=priority(events,flow['project_id'],flow['task_id'])
    age=datetime.fromisoformat(at)-datetime.fromisoformat(row['queued_at'])
    wait_us=max(0,age//timedelta(microseconds=1))
    effective=min(HIGHEST,pr['level']+wait_us//(AGING_SECONDS*1000000))
    return dict(seq=row['seq'],project_id=row['project_id'],task_id=row['task_id'],
                parent=flow['task_id'],level=pr['level'],effective=effective,revision=pr['revision'],
                queued_at=row['queued_at'],wait_us=wait_us)


def ordering(item):
    return -item['effective'],item['seq']


def ordered(data,runs,at):
    """Share tied project slots across adaptive parents, retaining age and priority.

    Apply parent fairness within a project, then give an unrepresented project
    the next tied slot. A full aging interval restores original queue precedence.
    This order only informs the compatibility view.
    """
    from oversight import ACTIVE
    flows={f['id']:f for f in data['flows']}
    active={j['request_id'] for j in runs if j['status'] in ACTIVE}
    busy={uid for uid,f in flows.items() if any(rid in active for n in f['nodes'].values() for rid in n['jobs'])}
    rows=[]
    for row in data['queue']:
        if row['state']=='waiting':
            item=rank(data['events'],flows[row['workflow']],row,at)
            rows.append((row,item))
    rows.sort(key=lambda pair:ordering(pair[1]))
    slots={}
    for i,(row,score) in enumerate(rows):
        f=flows[row['workflow']]
        if f.get('team') and score['wait_us']<AGING_SECONDS*1000000:
            slots.setdefault((row['project_id'],score['effective']),[]).append(i)
    for indexes in slots.values():
        contenders=[rows[i] for i in indexes]
        if len({row['workflow'] for row,_ in contenders})<2:
            continue
        for row,item in contenders:
            item['parent_busy']=row['workflow'] in busy
        for i,pair in zip(indexes,sorted(contenders,key=lambda pair:pair[1]['parent_busy'])):
            rows[i]=pair
    # Preserve the project-local order. Never move a candidate across a priority
    # boundary or ahead of a peer that has aged a full interval.
    represented={j['project_id'] for j in runs if j['status'] in ACTIVE}
    buckets={}
    for i,(row,score) in enumerate(rows):
        if score['wait_us']<AGING_SECONDS*1000000:
            buckets.setdefault(score['effective'],[]).append(i)
    for indexes in buckets.values():
        group=[rows[i] for i in indexes]
        if len({r['project_id'] for r,_ in group})<2:
            continue
        for row,item in group:
            item['project_busy']=row['project_id'] in represented
        for i,pair in zip(indexes,sorted(group,key=lambda pair:pair[1]['project_busy'])):
            rows[i]=pair
    return rows


def candidates(server,data,runs,at):
    import orchestrator
    flows={f['id']:f for f in data['flows']}
    result=[]
    for row,score in ordered(data,runs,at):
        if row['workflow'] not in server.permits or row['workflow'] in server.standby:
            continue
        f=flows[row['workflow']]
        key=row['node']
        if (f['paused'] or key not in orchestrator.phase_keys(f) or
                orchestrator.latest(f['nodes'][key])!=row['request_id']):
            continue
        if not orchestrator.preflight(server,data,runs,row['project_id'],row['task_id'],row['model'],
                                      scope=f.get('development')):
            result.append(score)
    return result


def project(data):
    import jobs
    data['capacity']=capacity(data['events'])
    data['aging_seconds']=AGING_SECONDS
    at=jobs._now()
    flows={f['id']:f for f in data.get('flows',[])}
    for row in data.get('queue',[]):
        if row['state']=='waiting':
            chosen=rank(data['events'],flows[row['workflow']],row,at)
            row['priority']={k:chosen[k] for k in ('parent','level','effective','revision')}
    parents={(f['project_id'],n['task_id']):f['task_id'] for f in data.get('flows',[])
             for n in f['nodes'].values()}
    changes=[e for e in data['events'] if e['kind']=='control.priority']
    for task in data['tasks']:
        pid,tid=task['project_id'],task['id']
        parent=parents.get((pid,tid),tid)
        task['priority']=priority(changes,pid,parent)
        task['priority']['owner']=parent
