"""A bounded, durable fork/join for source reviews and scoped local development.

Scheduling is event driven. Only an explicit per-task continuation and a validated
checkpoint can restore dispatch on live startup. GET and page reloads never dispatch.
"""
import hashlib
import json
import sqlite3
from copy import deepcopy
from pathlib import Path

import adaptive
import checkpoint
import bridge
import autonomy
import goals
import contracts
import development
import dispatch_queue
import jobs
import oversight
import store
import template_access
import resource_pool
from contracts import KEYS, PLANNER, WORKER
from oversight import require

AUTO = {'planning','working','reviewing'}
END = {'accepted','stopped'}
SOURCE = 'Continuum · 协作调度'
PHASE = {'planning':('plan',),'working':KEYS,'reviewing':('review',)}


def phase_keys(f):
    if f['phase']=='working':
        return tuple(k for k in adaptive.workers(f) if adaptive.ready(f,k))
    return PHASE.get(f['phase'],())


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS workflows (
        id TEXT PRIMARY KEY, project_id TEXT NOT NULL, task_id TEXT NOT NULL,
        revision INTEGER NOT NULL, document TEXT NOT NULL,
        FOREIGN KEY(project_id,task_id) REFERENCES tasks(project_id,id))""")
    db.execute("""CREATE TABLE IF NOT EXISTS workflow_requests (
        id TEXT PRIMARY KEY, digest TEXT NOT NULL, workflow_id TEXT NOT NULL REFERENCES workflows(id))""")
    dispatch_queue.install(db)


def read(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='workflows'").fetchone():
        return []
    return [json.loads(r[0]) for r in db.execute("SELECT document FROM workflows ORDER BY rowid")]


def data_in(db):
    return dict(store.read(db),flows=read(db),queue=dispatch_queue.read(db))


def current(db,uid):
    return json.loads(store._require(db,'workflows',id=uid)['document'])


def members(f):
    return {f['task_id'],*(n['task_id'] for n in f['nodes'].values())}


def owner(data,pid,tid):
    return next((f for f in reversed(data.get('flows',[])) if f['project_id']==pid
                 and tid in members(f) and f['phase'] not in END),None)


def guard(db,cmd):
    """Only this state machine can dispose of an active group's work."""
    if cmd.get('kind')=='job.review':
        evidence=cmd.get('evidence')
        require(isinstance(evidence,dict),'验收内容无效','invalid')
        require(not any(evidence.get('job') in n['jobs'] for f in read(db) for n in f['nodes'].values()),
                '协作回合使用组内裁决，不能单独覆盖结论')
    if (cmd.get('kind')=='job.review' or cmd.get('action')=='task.transition'
            and cmd.get('status') in ('cancelled','completed')):
        import resources
        require(not any(r['state']=='held' and (r['project_id'],r['task_id'])==
                        (cmd['project_id'],cmd['task_id']) for r in resources.records(db)),
                '还有未完成的报告写入，请先核对现场')
        require(not owner({'flows':read(db)},cmd['project_id'],cmd['task_id']),
                '请先在协作图核对分支和独立验收，再统一采纳或停止')


def event(db,f,tid,kind,evidence,source=SOURCE):
    return store.apply_in(db,dict(action='event.record',project_id=f['project_id'],
                          task_id=tid,kind=kind,source=source,evidence=evidence))['event']


def persist(db,f,action,source=SOURCE):
    rev=f['revision']
    f['revision']+=1
    detail=dict(workflow=f['id'],revision=f['revision'],phase=f['phase'],reason=f['reason'])
    f['updated_at']=event(db,f,f['task_id'],'flow.'+action,detail,source)['recorded_at']
    if rev==0:
        db.execute("INSERT INTO workflows VALUES (?,?,?,?,?)",
                   (f['id'],f['project_id'],f['task_id'],1,store._json(f)))
    else:
        changed=db.execute("UPDATE workflows SET revision=?,document=? WHERE id=? AND revision=?",
                           (f['revision'],store._json(f),f['id'],rev))
        require(changed.rowcount==1,'分工已变化，请刷新','conflict')
    if f['paused'] or f['phase'] in END or f['phase']=='blocked':
        dispatch_queue.retire(db,f)


def latest(n):
    return n['jobs'][-1]


def node(f,k,tid,title,depends):
    n=f['nodes'][k]=dict(task_id=tid,title=title,depends=depends,model=WORKER if k in f['branches'] else PLANNER,
                         jobs=[],feedback='')
    attempt(f,k)
    return n


def attempt(f,k,feedback=''):
    n=f['nodes'][k]
    n['jobs'].append(f"wf-{f['id']}-{k}-{len(n['jobs'])+1}")
    n['feedback']=feedback


def start(db,server,cmd,uid,source):
    pid,tid=cmd['project_id'],cmd['task_id']
    version=cmd['expected_version']
    goal=store._text(cmd,'goal')
    require(len(goal)<=1200 and type(cmd['confirm_plan']) is bool and type(version) is int,
            '目标或确认方式无效','invalid')
    if 'title' in cmd:
        title=store._text(cmd,'title')
        require(version==0 and len(title)<=80,'新协作需填写 80 字以内的任务名称','invalid')
        shared=dict(project_id=pid,task_id=tid,source=source)
        store.apply_in(db,dict(shared,action='task.create',title=title))
        started=store.apply_in(db,dict(shared,action='task.transition',expected_version=1,status='running'))
        version=started['entity']['version']
    require(version>0,'请指定有效的任务版本','invalid')
    data=data_in(db)
    runs=jobs.read(db)
    require(not owner(data,pid,tid),'此任务已在协作中，请打开原分支','conflict')
    jobs._is_schedulable(db,pid,tid,version)
    require(not any(r['task_id']==tid and r['project_id']==pid and r['status'] in oversight.ACTIVE
                    for r in runs),'已有在途工作')
    confirmed=None
    if cmd.get('mode')==development.MODE:
        if 'ticket' in cmd:
            require(not server.db.with_name('development-access.json').exists(),'请先核对已有单次开发授权')
            g,confirmed=template_access.confirm(db,server,cmd,data)
        else:
            g=development.options(server,data,pid)
        files=development.manifest(g,cmd)
    else:
        require(pid==server.access.get('project_id'),'此项目只允许登记范围内的开发')
        g=None
        files=contracts.manifest(cmd['files'])
    planner=adaptive.options(cmd['team'])['planner'] if 'team' in cmd else PLANNER
    reason=preflight(server,data,runs,pid,tid,planner,scope=g,enqueue=True)
    require(not reason,reason)
    f=dict(id=uid,project_id=pid,task_id=tid,revision=0,goal=goal,files=files,
           confirm_plan=cmd['confirm_plan'],phase='planning',reason='',nodes={},reports={},
           created_at=jobs._now(),branches={},review=None,paused=False)
    node(f,'plan',tid,'主控规划',[])
    if cmd.get('mode')==development.MODE:
        development.begin(db,server,data,f,g)
        require(confirmed is None or f['development']['base']==confirmed,'确认后原件出现变化，拒绝派发')
        if cmd.get('automatic'):
            autonomy.register(db,f,cmd)
            if f.get('team'):
                import team_load
                team_load.register(db,data,runs,f)
                import project_memory
                project_memory.attach(f,data)
    return f


def fork(db,f,value=None):
    if not f.get('team'):
        f['summary']=value['summary']
        f['branches']={k:value[k] for k in KEYS}
    keys=adaptive.workers(f)
    require(bool(keys),'缺少已确认的分工。')
    for k in keys:
        part=f['branches'][k]
        tid=f"{f['task_id']}-{k.upper()}-{f['id'][:5]}"
        shared=dict(project_id=f['project_id'],task_id=tid,source=SOURCE)
        store.apply_in(db,dict(shared,action='task.create',title=part['title']))
        store.apply_in(db,dict(shared,action='task.transition',expected_version=1,status='running'))
        allocation=adaptive.assignment(f,k) if f.get('team') else {}
        n=node(f,k,tid,part['title'],allocation.get('depends') or ['plan'])
        n['model']=allocation.get('model',WORKER)
        event(db,f,tid,'flow.branch',dict(parent=f['task_id'],workflow=f['id'],**(allocation or part)))
    n=node(f,'review',f['task_id'],'独立验收',list(keys))
    if f.get('team'):
        n['model']=f['team']['reviewer']
    f['phase']='confirm' if f['confirm_plan'] else 'working'


def resolve(db,f,reason,source,accept):
    """Commit real decisions, child closures and flow status together. Root stays open."""
    data=data_in(db)
    by_id={j['request_id']:j for j in jobs.read(db)}
    keys=adaptive.workers(f)
    require(not any(j['project_id']==f['project_id'] and j['task_id'] in members(f)
                    and j['status'] in oversight.ACTIVE for j in by_id.values()),
            '仍有在途或未确认的回合。可以暂停后续派发，不能强行结案')
    if accept:
        require(f['phase']=='decision' and f.get('review') and
                keys and all(f['review'][k]['verdict']=='pass' for k in keys),'须有逐项通过的独立验收')
        require(not any(not r['reply'] and r['project_id']==f['project_id'] and
                        r['task_id'] in members(f) for r in oversight.requests(data['events'])),
                '存在尚未核对的审批请求')
        docs=contracts.inputs(f)
        writing='development' in f
        if f.get('team'):
            adaptive.verify(f,data)
            adaptive.verify_handoffs(db,f)
        for key,n in f['nodes'].items():
            j=by_id[latest(n)]
            require(not oversight.outcome(j,data['events'])['review'],'已有其他验收决定','conflict')
            if key=='plan':
                if writing:
                    development.ensure_job(j,False,n['model'])
                if f.get('team'):
                    adaptive.verify_plan(f,j)
                else:
                    value=contracts.plan(j,automatic=bool(f.get('autonomy')))
                    require(all(value[k]==f['branches'][k] for k in KEYS),'规划内容不匹配')
            elif key in keys:
                report=development.writer_result(j,f,key) if writing else contracts.report(j,docs)
                require(report==f['reports'][key],'分支内容不匹配')
                adaptive.proof(db,f,key,j,report)
            else:
                review=development.review_artifacts(db,f,j) if writing else contracts.review(j,docs)
                require(review==f['review'],'验收记录不匹配')
            event(db,f,n['task_id'],'job.review',dict(job=latest(n),verdict='accepted',reason=reason),source)
    for k in keys:
        if k not in f['nodes']:
            continue
        tid=f['nodes'][k]['task_id']
        task=store._require(db,'tasks',project_id=f['project_id'],id=tid)
        store.apply_in(db,dict(action='task.transition',project_id=f['project_id'],task_id=tid,
            source=source,status='completed' if accept else 'cancelled',
            expected_version=task['version'],evidence=reason))
    f.update(phase='accepted' if accept else 'stopped',reason=reason,paused=False,decided_by=source)


def return_work(db,f,key,reason):
    keys=adaptive.workers(f)
    both=key=='both' and 'development' in f
    some=bool(f.get('team')) and type(key) is list
    require(f['phase'] in ('decision','blocked') and 'review' in f['nodes']
            and (some or both or key in (*keys,'review')),
            '请停止本次规划后重新建立协作，或选择可退回的分支')
    require(key!='review' or len(f['reports'])==len(keys),'分支尚不完整，不能单独重验')
    active=[j for j in jobs.read(db) if j['status'] in oversight.ACTIVE and
            j['project_id']==f['project_id'] and j['task_id'] in members(f)]
    require(not active,'仍有在途或未确认的回合，禁止重派')
    contracts.inputs(f)
    targets=key if some else keys if both else ((key,) if key in keys else ())
    require(not some or bool(targets),'请选择返工范围。','invalid')
    targets=adaptive.affected(f,targets)
    if 'development' in f:
        development.retry(f,targets)
    for selected in targets:
        n=f['nodes'][selected]
        rid=latest(n)
        # Preserve a real outstanding queue reference on explicit recovery.
        # An admitted or sent request must never be reused.
        if 'development' in f and not store._find(db,'jobs',request_id=rid):
            row=next((q for q in dispatch_queue.read(db) if q['request_id']==rid),None)
            if row:
                require(row['state']=='withdrawn' and row['admitted_at'] is None and
                        row['workflow']==f['id'] and row['node']==selected and
                        row['project_id']==f['project_id'] and row['task_id']==n['task_id']
                        and row['model']==n['model'],'无法核实待派发请求，保留现场')
                at=jobs._now()
                note='已核实未派发，按原队号恢复'
                changed=db.execute("""UPDATE dispatch_queue SET state='waiting',reason=?,updated_at=?
                     WHERE seq=? AND state='withdrawn' AND admitted_at IS NULL""",(note,at,row['seq']))
                require(changed.rowcount==1,'队列已变化','conflict')
                dispatch_queue.log(db,row['seq'],at,'waiting',note)
            n['feedback']=reason
        else:
            attempt(f,selected,reason)
        f['reports'].pop(selected,None)
    if store._find(db,'jobs',request_id=latest(f['nodes']['review'])):
        attempt(f,'review',reason)
    else:
        f['nodes']['review']['feedback']=reason
    f.update(phase='working' if targets else 'reviewing',review=None,reason='',paused=False)
    if f.get('autonomy'):
        require(sum(len(n['jobs']) for n in f['nodes'].values())<=adaptive.approved_turns(f),
                '返工和重验会超出本次授权回合数，请先核对。')
    f.pop('blocked_key',None)


def decide(db,f,cmd,source):
    action=cmd['action']
    require(f['phase'] not in END,'协作已经结束','conflict')
    require(f['phase']!='integrating','请先核对并完成已登记的集成','conflict')
    require(action!='accept' or 'development' not in f,'开发成果须核对候选摘要并单独集成')
    require(type(cmd['revision']) is int and cmd['revision']==f['revision'],'分工已变化，请重新核对','conflict')
    if action in ('stop','accept','return'):
        reason=store._text(cmd,'reason')
        require(len(reason)<=900,'说明须在 900 字内','invalid')
        if action=='return':
            return_work(db,f,cmd['key'],reason)
            event(db,f,f['task_id'],'flow.feedback',dict(node=cmd['key'],reason=reason),source)
        else:
            resolve(db,f,reason,source,action=='accept')
    elif action=='approve':
        require(f['phase']=='confirm' and not f.get('team'),'自适应分工请通过分工编辑器确认。')
        f.update(phase='working',reason='',paused=False)
    else:
        require(f['phase'] in AUTO and action in ('pause','resume'),'当前阶段不能暂停或恢复')
        f.update(paused=action=='pause',reason='协作已暂停新派发，已发送回合继续' if action=='pause' else '')


def command(server,cmd,source='本机管理台 · 用户决定',*,notify_file=None):
    action=store._text(cmd,'action')
    request=store._text(cmd,'request_id')
    require(action in ('start','approve','coordinate','pause','resume','standby','release','return','stop','accept','integrate','recover','recheck') and len(request)<=100,
            '协作操作无效','invalid')
    fields={'request_id','action','project_id','task_id'}
    if action=='start':
        fields.update(('expected_version','goal','files','confirm_plan'))
        if 'mode' in cmd:
            require(cmd['mode']==development.MODE and ('title' not in cmd or 'ticket' in cmd),
                    '新开发任务须先核对并确认项目模板','invalid')
            fields.add('mode')
            if 'ticket' in cmd:
                fields.add('ticket')
                if 'automatic' in cmd:
                    require(cmd['automatic'] is True and 'title' in cmd and cmd['confirm_plan'] is True,
                            '自动执行仅接受本次预览的新目标','invalid')
                    fields.add('automatic')
                    if 'team' in cmd:
                        adaptive.options(cmd['team'])
                        fields.add('team')
                    source=goals.CHOICE
        if 'title' in cmd:
            fields.add('title')
    else:
        fields.update(('id','revision'))
        if action=='coordinate':
            fields.update(('rows','reviewer'))
        if action in ('return','stop','accept','integrate','recover'):
            fields.add('reason')
        if action in ('integrate','recover','recheck'):
            fields.add('sha256')
        if action=='recover':
            fields.add('stamp')
        if action=='return':
            fields.add('key')
    require(set(cmd)==fields and all(store._text(cmd,k)==cmd[k] for k in
            ('request_id','action','project_id','task_id')),'协作请求字段无效','invalid')
    require(cmd['project_id']==server.access.get('project_id') or action!='start'
            or cmd.get('mode')==development.MODE,'项目未授权')
    digest=hashlib.sha256(store._json(cmd).encode()).hexdigest()
    with server.gate:
        with jobs._transaction(server.db,write=True) as db:
            install(db)
            prior=store._find(db,'workflow_requests',id=request)
            if prior:
                require(prior['digest']==digest,'请求已用于其他协作决定','conflict')
                return current(db,prior['workflow_id'])
            if action=='start':
                f=start(db,server,cmd,digest[:20],source)
            else:
                f=current(db,store._text(cmd,'id'))
                require('development' in f or f['project_id']==server.access.get('project_id'),'项目未授权')
                require((cmd['project_id'],cmd['task_id'])==(f['project_id'],f['task_id']),'项目或任务不匹配')
                if f.get('autonomy') and action not in ('pause','resume','coordinate','standby','release','recheck'):
                    f['autonomy'].update(state='manual',takeover=action)
                if action in ('standby','release'):
                    require(type(cmd['revision']) is int and cmd['revision']==f['revision']
                            and checkpoint.enabled(f) and autonomy.enabled(f) and f['phase'] in AUTO
                            and f['id'] in server.permits and (f['id'] in server.standby)==(action=='release'),
                            '任务状态已变化或未开启安全续跑。','conflict')
                    development.authorized(server,f,data_in(db))
                    f['reason']='等待现有回合结束，再停在检查点。' if action=='standby' else ''
                elif action=='coordinate':
                    require(f.get('team') and f['team'].get('waiting'),'当前无需确认分工。','conflict')
                    development.authorized(server,f,data_in(db))
                    development.unchanged(f)
                    adaptive.confirmation(db,f,cmd)
                elif action=='recheck':
                    # The same operator may recheck held, already approved work. Never replay a turn.
                    a=f.get('autonomy',{})
                    d=f.get('development',{})
                    keys=adaptive.workers(f)
                    require(type(cmd['revision']) is int and cmd['revision']==f['revision']
                            and f['phase']=='decision' and a.get('state')=='held'
                            and a.get('hold') and not f['paused'] and f.get('review') and keys
                            and all(f['review'][k]['verdict']=='pass' for k in keys)
                            and not d.get('correction') and not d.get('pending')
                            and cmd['sha256'] and cmd['sha256']==d.get('reviewed_sha256'),
                            '只能复核未写入、已独立通过的同一批成果。请刷新后核对。','conflict')
                    a['recheck']=event(db,f,f['task_id'],'flow.recheck_request',
                        dict(hold=a.pop('hold'),revision=f['revision'],sha256=cmd['sha256']),source)['id']
                    a['state']='active'
                    server.permits.add(f['id'])
                    try:
                        require(autonomy.next_step(db,server,f)=='integrate'
                                and f['phase']=='integrating','复核未通过，请保留现场。')
                    finally:
                        server.permits.discard(f['id'])
                elif action in ('integrate','recover'):
                    require('development' in f and type(cmd['revision']) is int and cmd['revision']==f['revision'],
                            '请重新核对开发版本','conflict')
                    development.intent(db,server,f,cmd)
                else:
                    if 'development' in f and action not in ('pause','stop'):
                        development.authorized(server,f,data_in(db))
                    decide(db,f,cmd,source)
            persist(db,f,action,source)
            db.execute("INSERT INTO workflow_requests VALUES (?,?,?)",(request,digest,f['id']))
        if action=='recheck':
            server.permits.add(f['id'])
            try:
                return finish(server,f['id'],goals.SOURCE,f['revision'],notify_file)
            finally:
                server.permits.discard(f['id'])
        if action=='standby':
            server.standby.add(f['id'])
        elif action in ('release','resume','pause','stop'):
            server.standby.discard(f['id'])
        server.continuation_errors.pop(f['id'],None)
        if (f['phase'] in AUTO or action=='coordinate') and not f['paused']:
            server.permits.add(f['id'])
            tick(server)
        else:
            server.permits.discard(f['id'])
        if action in ('integrate','recover'):
            return finish(server,f['id'],source,f['revision'],notify_file)
        with jobs._transaction(server.db) as db:
            return current(db,f['id'])


def finish(server,uid,source,revision,notify_file=None):
    """An interrupted publication remains an explicit, recoverable integration intent."""
    with jobs._transaction(server.db,write=True) as db:
        f=current(db,uid)
        require(f['phase']=='integrating' and f['revision']==revision,'没有对应的待执行集成','conflict')
        development.authorized(server,f,data_in(db))
        automatic=autonomy.enabled(f)
        if automatic:
            require(source==goals.SOURCE and f['id'] in server.permits,'自动执行已停止，保留集成现场')
            autonomy.check(db,server,f)
        dev=f['development']
        directed=bool(f.get('team') and dev.get('correction'))
        if directed:
            autonomy.manual_check(db,server,f)
        require(dev['pending']['sha256']==dev['reviewed_sha256'],'集成版本已变化')
        decision=dev['pending']['reason']
        if dev.get('resumes'):
            approved=dev['resumes'][-1]
            require(recovery_matches(db,f,approved),'现场已变化，停止写入，请重新核对','conflict')
            decision=approved['reason']
        else:
            development.unchanged(f)
        f['phase']='decision'
        resolve(db,f,decision,source,True)
        try:
            dev['integration']=development.publish(db,f,notify_file)
        except OSError as exc:
            raise store.StoreError('conflict','文件写入未完成，保留集成意图。请核对目录权限、文件占用与当前版本后重试') from exc
        if automatic or directed:
            autonomy.delivered(db,f,source)
        persist(db,f,'integrated',source)
        return f


def recovery_matches(db,f,approved):
    status=development.recovery(db,f)
    return status['ready'] and status['sha256']==approved['sha256'] and status['files']==approved['files']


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


def check_launch(server,data,runs,cmd,uid=None,db=None,*,reserved=False):
    pid,tid=cmd['project_id'],cmd['task_id']
    f=owner(data,pid,tid)
    if uid:
        require(f and f['id']==uid and uid in server.permits and not f['paused']
                and any(latest(f['nodes'][k])==cmd['request_id'] and f['nodes'][k]['model']==cmd['model']
                        and f['nodes'][k]['task_id']==tid for k in phase_keys(f)),
                '协作已暂停或计划版本变化')
        contracts.inputs(f)
        if 'development' in f:
            development.authorized(server,f,data)
            development.check_start(db,f,cmd['request_id'])
    else:
        require(not f,'此任务由协作计划管理，请进入协作图')
        require(not cmd['request_id'].startswith('wf-'),'请求标识由协作计划保留','invalid')
    reason=preflight(server,data,runs,pid,tid,cmd['model'],scope=f.get('development') if uid else None,
                     enqueue=reserved)
    require(not reason,reason)
    require(any(t['project_id']==pid and t['id']==tid and t['version']==cmd['expected_version']
                for t in data['tasks']),'任务版本变化','conflict')


def record_progress(db,f,runs):
    keys=phase_keys(f)
    by_id={j['request_id']:j for j in runs}
    docs=contracts.inputs(f)
    writing='development' in f
    if writing:
        development.unchanged(f)
    missing=[]
    for key in keys:
        n=f['nodes'][key]
        j=by_id.get(latest(n))
        if j is None:
            if f.get('team') and key in f['branches'] and adaptive.release(db,f,key):
                return 'handoff',[]
            missing.append(key)
            continue
        if j['status'] in ('queued','starting','running'):
            continue
        try:
            require(j['model']==n['model'] and j['project_id']==f['project_id'] and j['task_id']==n['task_id'],
                    '分工与回合不匹配')
            require(j['status']=='completed',j['progress'] or '没有宿主完成回执')
            if key=='plan':
                if writing:
                    development.ensure_job(j,False,n['model'])
                if store._require(db,'projects',id=f['project_id'])['status']!='active':
                    if not f['reason']:
                        f['reason']='项目暂停中，恢复后生成分支'
                        return 'gate',[]
                    return 'held',[]
                # Persist the entire plan atomically. A human preview creates no child tasks.
                db.execute('SAVEPOINT branch_registration')
                try:
                    registered=deepcopy(f)
                    if f.get('team'):
                        adaptive.planning(registered,j)
                        if not registered['team']['waiting']:
                            fork(db,registered)
                    else:
                        fork(db,registered,contracts.plan(j,automatic=bool(f.get('autonomy'))))
                except Exception:
                    db.execute('ROLLBACK TO branch_registration')
                    raise
                finally:
                    db.execute('RELEASE branch_registration')
                f.update(registered)
                f['reason']=''
                return 'planned',[]
            if key in f['branches']:
                if key not in f['reports']:
                    f['reports'][key]=(development.collect(db,f,key,j) if writing else contracts.report(j,docs))
                    f['reason']=''
                    return 'reported',[]
            else:
                current_jobs=[by_id[latest(item)] for item in f['nodes'].values()]
                require(all(len({job[field] for job in current_jobs})==len(current_jobs)
                            for field in ('thread_id','turn_id')),'独立线程未核实')
                f['review']=development.reviewed(db,f,j) if writing else contracts.review(j,docs)
                if writing:
                    development.remember_review(f)
                f['phase']='decision'
                f['reason']='' if all(f['review'][k]['verdict']=='pass' for k in adaptive.workers(f)) else '独立验收要求补充或修订'
                return 'reviewed',[]
        except store.StoreError as exc:
            f.update(phase='blocked',blocked_key=key,reason=n['title']+' · '+str(exc))
            return 'blocked',[]
    if f['phase']=='working' and all(k in f['reports'] for k in adaptive.workers(f)):
        f.update(phase='reviewing',reason='')
        return 'joined',[]
    return None,missing


def wait_reason(server,uid,reason,blocked=False):
    with jobs._transaction(server.db,write=True) as db:
        f=current(db,uid)
        if blocked and autonomy.enabled(f):
            f['autonomy'].update(state='held',hold=reason)
            if f['phase'] in ('confirm','decision','integrating'):
                f['reason']='自动执行暂停 · '+reason
                persist(db,f,'hold',goals.SOURCE)
                return
        if f['phase'] not in AUTO or f['paused']:
            return
        if blocked:
            f.update(phase='blocked')
            server.permits.discard(uid)
        if f['reason']!=reason or blocked:
            f['reason']=reason
            persist(db,f,'blocked' if blocked else 'gate')


def advance(server,uid):
    """Collect sealed work, then persist every missing request before choosing a slot."""
    while uid in server.permits:
        publish=None
        with jobs._transaction(server.db,write=True) as db:
            dispatch_queue.install(db)
            f=current(db,uid)
            if f['phase'] in ('confirm','decision') and autonomy.enabled(f):
                change=autonomy.next_step(db,server,f)
                persist(db,f,change,goals.SOURCE)
                if f['phase']!='integrating':
                    continue
                publish=f['revision']
            elif f['phase'] not in AUTO or f['paused']:
                server.permits.discard(uid)
                return
            else:
                runs=jobs.read(db)
                change,missing=record_progress(db,f,runs)
                if change=='held':
                    return
                if change:
                    if f['phase']=='blocked' and autonomy.enabled(f):
                        f['autonomy'].update(state='held',hold=f['reason'])
                    persist(db,f,change)
                    continue
                import team_load
                for key in team_load.ready_order(db,f,missing,runs):
                    dispatch_queue.enqueue(db,f,key)
                return
        if publish is not None:
            finish(server,uid,goals.SOURCE,publish)
            server.permits.discard(uid)
            return


def send_waiting(server,row):
    uid,key=row['workflow'],row['node']
    if uid in server.standby:
        return '准备重启，保留原队号'
    with jobs._transaction(server.db,write=key=='plan') as db:
        f=current(db,uid)
        n=f['nodes'][key]
        require(key in phase_keys(f) and latest(n)==row['request_id'] and row['model']==n['model']
                and not f['paused'],'队列步骤已变化')
        scope=f.get('development')
        data=data_in(db)
        if scope:
            development.authorized(server,f,data)
        reason=preflight(server,data,jobs.read(db),f['project_id'],n['task_id'],n['model'],scope=scope)
        if reason:
            return reason
        version=store._require(db,'tasks',project_id=f['project_id'],id=n['task_id'])['version']
        if scope:
            if key=='plan':
                import team_load
                import project_memory
                project_memory.validate_for_plan(f,data)
                team_load.planner(db,data,jobs.read(db),f,row)
            env=development.prepare(db,f,key,server)
            text,schema=development.assignment(f,key)
        else:
            env=None
            text,schema=contracts.assignment(f,key)
    cmd=dict(request_id=latest(n),project_id=f['project_id'],task_id=n['task_id'],
             model=n['model'],instruction=text,expected_version=version)
    server.dispatch(cmd,uid,schema,env)
    return None


def fail_closed(server,uid,exc):
    reason=str(exc) if isinstance(exc,store.StoreError) else '调度中断，请核对回执 · '+type(exc).__name__
    try:
        wait_reason(server,uid,reason,True)
    finally:
        server.permits.discard(uid)


ERRORS=(store.StoreError,KeyError,ValueError,sqlite3.Error,OSError,RuntimeError)


def tick(server):
    """Re-rank on each real event. Paused projects retain their sequence and their waiting time."""
    with server.gate:
        if not server.permits:
            return
        with jobs._transaction(server.db) as db:
            order=[f['id'] for f in read(db) if f['id'] in server.permits]
        for uid in order:
            try:
                advance(server,uid)
            except ERRORS as exc:
                fail_closed(server,uid,exc)
        delays={}
        while True:
            with jobs._transaction(server.db) as db:
                waiting=resource_pool.sorted_waiting(data_in(db),jobs._now(),jobs.read(db))
            restart=False
            delays={key:[] for key in delays}
            for row in waiting:
                uid=row['workflow']
                if uid not in server.permits:
                    continue
                try:
                    reason=send_waiting(server,row)
                    delays.setdefault(uid,[])
                    if reason:
                        with jobs._transaction(server.db,write=True) as db:
                            dispatch_queue.transition(db,row,'waiting',reason)
                        delays[uid].append(row['node'].upper()+' · '+reason)
                    else:
                        restart=True
                        break
                except ERRORS as exc:
                    if isinstance(exc,store.StoreError) and exc.code=='reschedule':
                        restart=True
                        break
                    fail_closed(server,uid,exc)
            if not restart:
                break
        for uid,reasons in delays.items():
            if uid in server.permits:
                wait_reason(server,uid,' / '.join(reasons))
        server.standby.intersection_update(server.permits)
        for uid in order:
            if uid in server.permits:
                try:
                    checkpoint.capture(server,uid)
                except checkpoint.ERRORS as exc:
                    checkpoint.refusal(server,uid,exc)


def measured(group):
    rows=[]
    for j in group:
        if not j['turn_id'] and j['status']=='failed':
            continue
        if j['status']=='unknown' or j['receipts'].get('finished',{}).get('reconciled'):
            rows.append(dict.fromkeys(oversight.COSTS))
        else:
            rows.append(dict(used=j['used'],cached=j['cached'],input=j['input_tokens'],output=j['output_tokens']))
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
            for rid in n['jobs']:
                if rid in by_id:
                    by_id[rid].update(flow_id=f['id'],node=key)
                    group.append(by_id[rid])
            n['usage']=measured([by_id[rid] for rid in n['jobs'] if rid in by_id])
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
