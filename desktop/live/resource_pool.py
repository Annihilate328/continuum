"""Priorities, bounded slot sharing and durable admission evidence. No timers or host calls."""
from datetime import datetime,timedelta
import json
import hashlib

import store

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


def configure(server,cmd):
    import jobs,orchestrator
    from oversight import require,MAX_PARALLEL,ACTIVE
    kind=store._text(cmd,'action')
    pid=store._text(cmd,'project_id')
    require(server.access and kind in ('control.priority','control.capacity'),'调度操作未授权')
    require(set(cmd)=={'action','project_id','task_id','revision','request_id','value'}
            and type(cmd['value']) is int and type(cmd['revision']) is int
            and len(store._text(cmd,'request_id'))<=100,'核对调度字段','invalid')
    tid=cmd['task_id']
    level=kind=='control.priority'
    if level:
        require(store._text(cmd,'task_id')==tid and 0<=cmd['value']<=HIGHEST,'任务优先级无效','invalid')
    else:
        require(pid==server.access['project_id'] and tid is None and 1<=cmd['value']<=MAX_PARALLEL,
                '全局执行位只能在本机上限内调整','invalid')
    with server.gate:
        with jobs._transaction(server.db,write=True) as db:
            data=orchestrator.data_in(db)
            runs=[r for r in jobs.read(db) if r['status'] in ACTIVE]
            current=priority(data['events'],pid,tid) if level else capacity(data['events'])
            key='level' if level else 'limit'
            old=store._find(db,'events',request_id=cmd['request_id'])
            if old:
                e=store._event(old)
                require((e['project_id'],e['task_id'],e['kind'])==(pid,tid,kind) and
                        (e['evidence'].get('revision'),e['evidence'].get(key))==(cmd['revision'],cmd['value']),
                        '请求编号已使用','conflict')
                return e
            if level:
                t=store._require(db,'tasks',project_id=pid,id=tid)
                require(t['status'] in ('open','running','paused','blocked') and
                        not any(f['project_id']==pid and f['task_id']!=tid and tid in orchestrator.members(f)
                                for f in data['flows']),'请在未结束的主任务设置优先级')
            require(current['revision']==cmd['revision'],'调度设置已变化，请刷新','conflict')
            require(current[key]!=cmd['value'],'该设置已生效')
            value={key:cmd['value'],'before':current[key],'revision':cmd['revision'],'occupied':len(runs)}
            event=store.apply_in(db,dict(action='event.record',kind=kind,project_id=pid,task_id=tid,
                     request_id=cmd['request_id'],source='本机控制台 · 调度决定',evidence=value))['event']
        orchestrator.tick(server)
        return event


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS admission_decisions(
        request_id TEXT PRIMARY KEY REFERENCES jobs(request_id) DEFERRABLE INITIALLY DEFERRED,
        seq INTEGER NOT NULL UNIQUE REFERENCES dispatch_queue(seq),
        at TEXT NOT NULL, seat_limit INTEGER NOT NULL, occupied INTEGER NOT NULL,
        revision INTEGER NOT NULL, candidates TEXT NOT NULL)""")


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
    Both the scheduler and the admission transaction consume this exact ordering.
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


def sorted_waiting(data,at,runs=()):
    return [row for row,_ in ordered(data,runs,at)]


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


def admit(db,server,cmd):
    """Re-evaluate all competing eligible rows inside the job reservation transaction."""
    import jobs,orchestrator
    from oversight import ACTIVE,require
    install(db)
    at=jobs._now()
    data=orchestrator.data_in(db)
    runs=jobs.read(db)
    cap=capacity(data['events'])
    taken=sum(r['status'] in ACTIVE for r in runs)
    require(taken<cap['limit'],'执行位已满，保留队位','reschedule')
    winner=next(r for r in data['queue'] if r['request_id']==cmd['request_id'])
    eligible=candidates(server,data,runs,at)
    require(eligible and eligible[0]['seq']==winner['seq'],'可用队列已变化，重新选择','reschedule')
    db.execute('INSERT INTO admission_decisions VALUES(?,?,?,?,?,?,?)',
               (cmd['request_id'],winner['seq'],at,cap['limit'],taken,cap['revision'],store._json(eligible)))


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

