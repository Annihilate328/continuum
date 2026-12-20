"""Task-local, explicit cold-start continuation between fully verified host turns.

Only the bound live service may call restore(). Reading status, loading a page or
constructing an isolated server never starts a turn. A checkpoint carries no grant.
"""
import hashlib
import sqlite3
from copy import deepcopy

import adaptive
import autonomy
import contracts
import development as dev
import goals
import jobs
import oversight
import resources
import restart_guard
import store
import template_access as access
import workspaces as ws
from oversight import require

SOURCE='Continuum · 安全续跑'
SAVED='flow.checkpoint'
RESUMED='flow.continued'
HELD='flow.continuation_held'
ERRORS=(store.StoreError,KeyError,TypeError,ValueError,IndexError,AttributeError,StopIteration,OSError,RuntimeError,sqlite3.Error)


def enabled(f):
    return f.get('autonomy',{}).get('policy',{}).get('team',{}).get('continuation') is True


def last(data,f):
    return next((e for e in reversed(data['events']) if e['kind'] in (SAVED,RESUMED,HELD)
                 and e['source']==SOURCE and e['project_id']==f['project_id'] and e['task_id']==f['task_id']
                 and isinstance(e['evidence'],dict) and e['evidence'].get('workflow')==f['id']),None)


def work(f,runs,queue):
    import orchestrator as flow
    ids={r for n in f['nodes'].values() for r in n['jobs']}
    done=[j for j in runs if j['request_id'] in ids]
    waiting=[q for q in queue if q['workflow']==f['id'] and q['state']=='waiting']
    expected={dev.latest(f,k) for k in flow.phase_keys(f)}-{j['request_id'] for j in done}
    return done,waiting,expected


def material(db,server,f,data,runs,*,restart):
    """Recompute from durable originals, assignments and stopped, sealed attempts."""
    import orchestrator as flow
    uid,pid,tid=f['id'],f['project_id'],f['task_id']
    d=f['development']
    require(enabled(f) and autonomy.enabled(f) and f['phase'] in ('working','reviewing') and
            not d.get('correction') and not d.get('pending') and not d.get('integration'),
            '须在分工已确认、尚未集成的开发或验收队列中。')
    require(access.trusted(server.db,server.access) and server.access.get('project_id')==pid and
            ws.root_of(f)==ws.ROOT and not server.db.with_name('development-access.json').exists(),
            '请核对本机执行授权。')
    require(not any(j.get('status') not in ('completed','failed','starting','running','queued') or
                    restart and j['status'] in oversight.ACTIVE for j in runs),
            '有在途或未确认回合，请先核对宿主。')
    require(not any(not q['reply'] and (restart or q['project_id']==pid and q['task_id'] in flow.members(f))
                    for q in oversight.requests(data['events'])) and not (restart and server.callbacks),
            '仍有待答复的权限请求。')
    require(not any(r['state']=='held' and r['project_id']==pid for r in resources.records(db)),
            '项目仍在写入，请先核对现场。')
    original=store._event(store._require(db,'events',id=d['event']))
    evidence=original['evidence']
    policy=f['autonomy']['policy']
    team=policy['team']
    config=access.selected(access.template(data,pid),team)
    scope=evidence['scope']
    require(original['source']==goals.CHOICE and evidence['type']==access.ISSUE and
            evidence['automation']==policy and scope['goal']==f['goal'] and evidence['baselines']==d['base'] and
            config['revision']==d['template_event'] and config['value']=={k:scope[k] for k in config['value']}
            and policy==goals.rule(policy['request'],scope,goals.ceiling(data,pid,d['template_event'],scope,team),team),
            '原始点击、范围或执行规则已经变化。')
    dev.authorized(server,f,data)
    contracts.inputs(f)
    dev.unchanged(f)
    tasks={t['id']:t['version'] for t in data['tasks'] if t['project_id']==pid and t['id'] in flow.members(f)
           and t['status']=='running'}
    require(set(tasks)==flow.members(f),'有任务已暂停或状态变化。')
    for node in f['nodes'].values():
        reason=flow.preflight(server,data,runs,pid,node['task_id'],node['model'],scope=d,enqueue=True)
        require(not reason,reason)
    completed,waiting,expected=work(f,runs,data['queue'])
    require(waiting and len(waiting)==len(expected) and {r['request_id'] for r in waiting}==expected,
            '待发步骤与原队列不符。')
    for row in waiting:
        key=row['node']
        n=f['nodes'][key]
        require(key in flow.phase_keys(f) and dev.latest(f,key)==row['request_id'] and row['admitted_at'] is None
                and (row['project_id'],row['task_id'],row['model'])==(pid,n['task_id'],n['model'])
                and not db.execute('SELECT 1 FROM job_delivery WHERE request_id=?',(row['request_id'],)).fetchone(),
                '队列已使用或身份不符，不自动派发。')
        if key in f['branches']:
            require(adaptive.handoff(f,key)==adaptive.upstream(db,f,key,live=True),'交接版本有变。')
    by_id={j['request_id']:j for j in completed}
    require(completed and len(completed)+len(waiting)<=adaptive.approved_turns(f) and
            all(len({j[k] for j in completed if j[k]})==len(completed) for k in ('thread_id','turn_id')),
            '回合身份不独立或次数超限。')
    baseline=dev.baseline(db,f)
    adaptive.verify_plan(f,by_id[dev.latest(f,'plan')])
    for k,n in f['nodes'].items():
        for i,rid in enumerate(n['jobs']):
            if rid not in by_id:
                require(i==len(n['jobs'])-1 and (rid in expected or
                        k in f['branches'] and k not in f['reports'] and not adaptive.ready(f,k) or
                        k=='review' and f['phase']=='working'),'已有步骤缺少结束证据。')
                continue
            j=by_id[rid]
            thread=j['receipts']['thread']
            require((j['project_id'],j['task_id'],j['model'])==(pid,n['task_id'],n['model']) and
                    j['status']=='completed' and thread['model']==j['model'] and thread['login']=='chatgpt'
                    and thread['effort']=='high' and j['receipts']['finished']['outcome']=='completed'
                    and not j['receipts']['finished'].get('reconciled'),'有回合缺少完整的宿主回执。')
            dev.ensure_job(j,k in f['branches'],n['model'])
            actual=ws.inspect(ws.location(uid,rid))
            if k=='plan':
                require(actual==baseline,'规划原件变化。')
            elif k=='review':
                record=next((v for v in d['reviews'] if v['job']==rid),None)
                require(record,'缺少历史验收记录。')
                previous=dev.version_pair(f,record)
                dev.review_artifacts(db,previous,j)
                require(actual==dev.proposal(db,previous),'验收原件变化。')
            else:
                view=deepcopy(f)
                view['nodes'][k]['jobs']=n['jobs'][:i+1]
                result=dev.writer_result(j,view,k)
                adaptive.proof(db,view,k,j,result)
                adaptive.check_inputs(db,view,k)
                output=dev.files(db,uid,rid)
                require(output and {p:ws.digest(raw) for p,raw in output.items()}==
                        {v['path']:v['after'] for v in d['attempts'][rid]} and
                        actual=={**dev.start_files(db,view,k),**output},'停写副本或封存文件不符。')
                if rid==dev.latest(f,k):
                    require(result==f['reports'].get(k) and d['changes'][k]==d['attempts'][rid],
                            '尚未登记最新成果。')
    if f['phase']=='reviewing':
        adaptive.verify_handoffs(db,f)
        dev.proposal(db,f)
    # Hash only task-local data. Never put raw results or host identifiers into events.
    attempts=[{k:j[k] for k in ('request_id','thread_id','turn_id','receipts','model','used','cached')}
              for j in completed]
    stamp=store._json(dict(flow=f,tasks=tasks,waiting=waiting,attempts=attempts))
    return dict(workflow=uid,revision=f['revision'],permission=d['event'],phase=f['phase'],
                completed=[j['request_id'] for j in completed],
                queue=[{k:r[k] for k in ('seq','request_id','node')} for r in waiting],
                seal=hashlib.sha256(stamp.encode('utf-8')).hexdigest())

def capture(server,uid):
    """Called under the scheduler gate after queue reasons have been committed."""
    import orchestrator as flow
    with jobs._transaction(server.db,write=True) as db:
        f=flow.current(db,uid)
        if not enabled(f) or f['phase'] not in ('working','reviewing') or not autonomy.enabled(f):
            return
        data=flow.data_in(db)
        runs=jobs.read(db)
        done,waiting,_=work(f,runs,data['queue'])
        if not waiting or any(j['status'] in oversight.ACTIVE for j in done):
            return
        snapshot=material(db,server,f,data,runs,restart=False)
        prior=last(data,f)
        if not prior or prior['kind']!=SAVED or prior['evidence']!=snapshot:
            flow.event(db,f,f['task_id'],SAVED,snapshot,SOURCE)


def refusal(server,uid,exc,*,boot=False):
    """A check failure is a stop, not permission to retry."""
    import orchestrator as flow
    server.permits.discard(uid)
    server.standby.discard(uid)
    reason=str(exc) if isinstance(exc,store.StoreError) else '检查记录不完整，请人工核对。'
    server.continuation_errors[uid]=reason
    try:
        with jobs._transaction(server.db,write=True) as db:
            f=flow.current(db,uid)
            info=dict(workflow=uid,revision=f['revision'],reason=reason,boot=boot)
            prior=last(flow.data_in(db),f)
            if not prior or prior['kind']!=HELD or prior['evidence']!=info:
                flow.event(db,f,f['task_id'],HELD,info,SOURCE)
    except ERRORS:
        # Permit is already revoked, even if the ledger is temporarily unwritable.
        pass


def validate(db,server,f,data,runs):
    prior=last(data,f)
    require(prior and prior['kind']==SAVED,'没有有效检查点，请人工核对已有回合。')
    proof=material(db,server,f,data,runs,restart=True)
    require(prior['evidence']==proof,'授权、文件、队号、回合或任务版本已变，需人工核对。')
    return prior


def global_readiness(data,runs,*,busy=False):
    """All projects, independent of the current view. This snapshot cannot enable dispatch."""
    import orchestrator as flow
    pending=sum(not row['reply'] for row in oversight.requests(data['events']))
    writing=bool(busy or data.get('host_actions') or any(row['state']=='held' for row in data['resources']))
    projections=[]
    for f in data['flows']:
        if f['phase'] in flow.END:
            continue
        current=f.get('continuation') or {}
        projections.append(dict(enabled=enabled(f),standby=bool(current.get('standby')),
            ready=bool(current.get('ready')),refused=bool(current.get('refusal') or f.get('restart'))))
    return dict(restart_guard.assess([j.get('status','') for j in runs],pending,writing,projections),
                workflows=len(projections),checked=sum(r['ready'] and r['standby'] and r['enabled']
                                                        and not r['refused'] for r in projections))


def startup_blocker(events,runs):
    """Capture pending work before crash reconciliation can change its status."""
    pending=sum(not row['reply'] for row in oversight.requests(events))
    gate=restart_guard.assess([j.get('status','') for j in runs],pending,False,[])
    if gate['counts']['unknown'] or gate['counts']['active']:
        return '停服时有在途或未确认回合，核对宿主后再手动恢复。'
    if pending:
        return '停服时仍有待处理的权限请求，须人工核对。'
    return ''


def before_recovery(path):
    if not path.is_file():
        return ''
    try:
        with jobs._transaction(path) as db:
            if not store._schema(db):
                return ''
            return startup_blocker(store.read(db)['events'],jobs.read(db))
    except ERRORS:
        return '未能核对停服时的派发状态，须人工核对。'


def restore(server,*,blocker):
    """Live startup only, after exclusive bind, host reconciliation and access loading."""
    import orchestrator as flow
    if not access.trusted(server.db,server.access) or server.restored:
        return
    with server.gate:
        if server.restored:
            return
        server.restored=True
        with jobs._transaction(server.db) as db:
            ids=[f['id'] for f in flow.read(db) if enabled(f) and autonomy.enabled(f) and
                 f['phase'] in flow.AUTO and f['project_id']==server.access.get('project_id')]
        for uid in ids:
            try:
                with jobs._transaction(server.db,write=True) as db:
                    f=flow.current(db,uid)
                    require(not blocker,blocker)
                    prior=validate(db,server,f,flow.data_in(db),jobs.read(db))
                    # Consume the checkpoint before rejoining normal queue arbitration.
                    # A second crash without a fresh checkpoint cannot reuse this event.
                    item=dict(workflow=uid,checkpoint=prior['id'],at=jobs._now(),
                              queue=prior['evidence']['queue'],completed=prior['evidence']['completed'])
                    event=flow.event(db,f,f['task_id'],RESUMED,item,SOURCE)
                    f['autonomy'].setdefault('continuations',[]).append(dict(item,event=event['id']))
                    f['reason']=''
                    flow.persist(db,f,'resumed_safely',SOURCE)
                server.permits.add(uid)
            except ERRORS as exc:
                refusal(server,uid,exc,boot=True)
        if server.permits:
            flow.tick(server)


def project(server,data,runs):
    """Read model only. Never capture, consume or activate a checkpoint here."""
    for f in data.get('flows',[]):
        if not enabled(f):
            continue
        uid=f['id']
        prior=last(data,f)
        snap=prior['evidence'] if prior and prior['kind']==SAVED else None
        completed,waiting,_=work(f,runs,data['queue'])
        current=bool(snap and uid in server.permits and f['revision']==snap.get('revision') and
                     not any(j['status'] in oversight.ACTIVE for j in completed) and
                     [r['request_id'] for r in waiting]==[r['request_id'] for r in snap['queue']])
        error=server.continuation_errors.get(uid)
        if not error and prior and prior['kind']==HELD and f.get('restart'):
            error=prior['evidence']['reason']
        f['continuation']=dict(standby=uid in server.standby,ready=current,
            checkpoint=prior['id'] if current else None,refusal=error or '',
            restored=len(f['autonomy'].get('continuations',[])))
