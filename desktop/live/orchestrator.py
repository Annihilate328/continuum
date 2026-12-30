"""Read historical workflow status, limits and usage. Never resume or dispatch."""
import json
from pathlib import Path

import adaptive
import bridge
import oversight
import store
from contracts import PLANNER as PLANNER
from dispatch_queue import END, data_in as data_in, members

AUTO = {'planning','working','reviewing'}
PHASE = {'planning':('plan',),'reviewing':('review',)}


def phase_keys(f):
    if f['phase']=='working':
        return tuple(k for k in adaptive.workers(f) if adaptive.ready(f,k))
    return PHASE.get(f['phase'],())


def current(db,uid):
    return json.loads(store._require(db,'workflows',id=uid)['document'])


def latest(n):
    return n['jobs'][-1]


def preflight(server,data,runs,pid,tid,model,*,scope=None,enqueue=False):
    if getattr(server,'organizing',False):
        return '正在整理想法，请稍后再确认派发'
    root=Path(scope['root']) if scope and 'root' in scope else bridge.ROOT
    if not any(p['id']==pid and root==Path(p['root']) for p in data['projects']):
        return '本机项目路径不匹配'
    cfg=server.access
    usage=bridge.totals(server.db,runs,cfg)
    rows=oversight.allocations(data,usage,cfg,runs)
    limits=oversight.budget(usage,runs,cfg)
    scoped=dict(cfg,project_id=pid,flow_parallel=scope.get('parallel',oversight.MAX_PARALLEL)) if scope else cfg
    return oversight.gate(data,runs,rows,limits,pid,tid,model,scoped,enqueue=enqueue)


def measured(group):
    rows=list(oversight.host_usage(group))
    result=oversight.summary(rows)
    known=[r for r in rows if all(type(r.get(k)) is int for k in oversight.COSTS)]
    if len(known)!=len(rows):
        result.update(known=oversight.summary(known),missing=len(rows)-len(known))
    return result


def project(data,runs,permits):
    tasks={(t['project_id'],t['id']):t for t in data['tasks']}
    by_id={j['request_id']:j for j in runs}
    for f in data.get('flows',[]):
        f['restart']=f['phase'] in AUTO and not f['paused'] and f['id'] not in permits
        group=[]
        for key,n in f['nodes'].items():
            branch=[by_id[rid] for rid in n['jobs'] if rid in by_id]
            for job in branch:
                job.update(flow_id=f['id'],node=key)
            group.extend(branch)
            n['usage']=measured(branch)
        f['usage']=measured(group)
        f['overlaps']=oversight.overlaps(group)
        if f.get('team'):
            import team_load
            team_load.project(f)
        for member in members(f):
            t=tasks[f['project_id'],member]
            t['flow_id']=f['id']
            t['parent']=None if member==f['task_id'] else f['task_id']
            if f['phase'] in END:
                continue
            t['gates']={m:'任务由协作计划管理' for m in t['gates']}
            if t['stage'] in ('unknown','failed','executing') or t['status']=='paused':
                continue
            if member==f['task_id']:
                queued=any(r['workflow']==f['id'] and r['state']=='waiting' for r in data.get('queue',[]))
                project_paused=any(p['id']==f['project_id'] and p['status']=='paused' for p in data['projects'])
                t['stage']=('blocked' if f['phase']=='blocked' or f['restart']
                            else 'paused' if project_paused and queued else 'inqueue' if queued and not f['paused']
                            else 'blocked' if f['reason'] and not f['paused']
                            else 'paused' if f['paused'] else 'pending' if f['phase'] in ('decision','confirm')
                            else 'executing' if any(j['status'] in oversight.ACTIVE for j in group)
                            else 'running')
