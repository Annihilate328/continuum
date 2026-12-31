"""Local operational records. Never grant a host permission or manufacture a receipt."""
from collections import Counter
from datetime import datetime, timezone
import store
import resource_pool

ACTIVE = {'queued', 'starting', 'running', 'unknown'}
CHANNELS = ('gpt-6.2-sol', 'gpt-6.3-astra')
RESERVE = 60000
PER_TURN = 30000
MAX_PARALLEL = 2
COSTS = ('used', 'input', 'output', 'cached')
OPERATIONS = ('control.global', 'control.policy', 'control.model', 'approval.open',
              'approval.receipt', 'job.review', 'job.resolved')


def require(test, message, code='blocked'):
    if not test:
        raise store.StoreError(code, message)


class _DisplayEvents(tuple):
    """An immutable sequence and two lookups owned by a single read. Never shared with writers."""
    def __init__(self, events):
        self.settings = getattr(events, 'settings', {})
        self.by_kind = {}
        self.by_scope = {}
        for e in self:
            self.by_kind.setdefault(e['kind'], []).append(e)
            self.by_scope.setdefault((e['kind'], e['project_id'], e['task_id']), []).append(e)


def relevant(events, kind, project=None, task=None):
    if isinstance(events, _DisplayEvents):
        if project is None:
            return list(events.by_kind.get(kind, ()))
        return list(events.by_scope.get((kind, project, task), ()))
    return [e for e in events if e['kind']==kind and
            (project is None or (e['project_id'], e['task_id'])==(project, task))]


def last(events, kind, project=None, task=None, **scope):
    return next((e for e in reversed(relevant(events,kind,project,task))
                 if all(e['evidence'].get(k)==v for k,v in scope.items())), None)


def policy(events, pid, tid=None):
    event = last(events,'control.policy',pid,tid)
    return dict(event['evidence'], revision=event['id']) if event else dict(
        model=None, cap=None, parallel=None, revision=0)


def model_hold(events, pid, tid, model):
    event = last(events,'control.model',pid,tid,model=model)
    return dict(paused=bool(event and event['evidence']['paused']),revision=event['id'] if event else 0)


def global_hold(events):
    event = last(events,'control.global')
    revision, paused = getattr(events, 'settings', {}).get('control.global', (0, 0))
    if revision and (not event or revision > event['id']):
        return dict(paused=bool(paused), revision=revision)
    return dict(paused=bool(event and event['evidence']['paused']),revision=event['id'] if event else 0)


def requests(events):
    result=[]
    for event in events:
        if event['kind'] not in ('approval.open','host.request','host.prompt'):
            continue
        pid, tid = event['project_id'], event['task_id']
        live = event['kind']=='host.prompt'
        reply = last(events,'host.reply' if live else 'approval.receipt',pid,tid,ref=event['id'])
        extra = dict(resolved=last(events,'host.resolved',pid,tid,ref=event['id'])) if live else {}
        result.append(dict(event,reply=reply,**extra))
    return result


def outcome(job, events):
    pid,tid=job['project_id'],job['task_id']
    finding=last(events,'job.finding',pid,tid,job=job['request_id'])
    review=last(events,'job.review',pid,tid,job=job['request_id'])
    resolution=last(events,'job.resolved',pid,tid,job=job['request_id'])
    fact=finding['evidence'] if finding else {}
    state=job['status']
    stage={'completed':'pending','failed':'failed','unknown':'unknown'}.get(state,state)
    if state=='completed' and job['result'] in (None,'null','""',''):
        stage='blocked'
    if fact:
        stage=fact['status']
    if review:
        stage=review['evidence']['verdict']
    return dict(stage=stage, finding=finding, review=review, resolution=resolution,
                resolved=bool(fact.get('resolved') or resolution))


def repair_started_after(old, repair, events):
    current=outcome(old,events)
    evidence=current['review'] or current['finding']
    failure=evidence['recorded_at'] if current['stage']=='blocked' and evidence else old['updated_at']
    try:
        before=datetime.fromisoformat(failure.replace('Z','+00:00'))
        after=datetime.fromisoformat(repair['created_at'].replace('Z','+00:00'))
        return before.tzinfo is not None and after.tzinfo is not None and after>before
    except (AttributeError, TypeError, ValueError):
        return False


def task_stage(task, runs, events):
    # Closing the ledger, a terminal turn, and review of the deliverable are distinct.
    if any(j['status']=='unknown' for j in runs):
        return 'unknown'
    if any(j['status'] in ACTIVE for j in runs):
        return 'executing'
    if task['status']=='cancelled':
        return 'cancelled'
    if runs:
        stage=outcome(runs[-1],events)['stage']
        return 'reviewed' if stage=='accepted' and task['status']!='completed' else (
            'completed' if stage=='accepted' else stage)
    return task['status']


def task_rows(data, runs, pid, tid):
    return [j for j in runs if (j['project_id'],j['task_id'])==(pid,tid)]


def pending_files(db, events, project=None, creating=()):
    opened = set()
    for e in events:
        if e['kind'] in ('creation.start', 'creation.continued'):
            uid = e['evidence']['uid']
            if uid in creating:
                return True
            opened.add((e['project_id'], uid))
        elif e['kind'] in ('creation.saved', 'creation.reject', 'creation.stop', 'creation.superseded'):
            opened.discard((e['project_id'], e['evidence']['uid']))
    if opened:
        return True
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='publications'").fetchone():
        return False
    return bool(db.execute("SELECT 1 FROM publications WHERE state='held' AND (? IS NULL OR project_id=?) LIMIT 1",
                           (project, project)).fetchone())


def validate_closure(db, command):
    pid,tid=command['project_id'],command['task_id']
    events=[store._event(row) for row in db.execute(
        'SELECT * FROM events WHERE project_id=? AND task_id=? ORDER BY id',(pid,tid))]
    runs=[]
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='jobs'").fetchone():
        runs=[dict(row) for row in db.execute(
            'SELECT * FROM jobs WHERE project_id=? AND task_id=? ORDER BY rowid',(pid,tid))]
    require(not any(j['status'] in ACTIVE for j in runs),'仍有在途执行或未确认的宿主回执')
    import native_team
    if command['status']=='cancelled':
        require(not native_team.unsettled(events), '仍有派发或交接待确认，请先核对宿主回执。')
    elif command['status']=='completed':
        native_team.closure(db,command,events)
        require(not any(not r['reply'] for r in requests(events)),'有尚未核对的审批记录')
        if runs:
            require(outcome(runs[-1],events)['stage']=='accepted',
                    '最新执行尚无通过的人工验收，请先核对业务成果')


def record(path, cmd, *, source='本机人工登记'):
    """Optimistic event append. The client cannot assert host state or emit host requests."""
    kind=cmd['kind']
    require(kind in OPERATIONS and set(cmd)=={
        'project_id','task_id','kind','request_id','revision','evidence'},'操作字段无效','invalid')
    pid,tid=store._text(cmd,'project_id'),cmd['task_id']
    require(tid is None or isinstance(tid,str) and tid==tid.strip() and tid,'任务编号无效','invalid')
    req=store._text(cmd,'request_id')
    rev=cmd['revision']
    value=cmd['evidence']
    require(type(rev) is int and rev>=0 and type(value) is dict,'操作版本无效','invalid')
    def fields(*names):
        require(set(value)==set(names),'操作字段无效','invalid')
    if kind=='control.global':
        fields('paused','reason')
        require(tid is None and type(value['paused']) is bool,'暂停范围无效','invalid')
    elif kind=='control.model':
        fields('model','paused','reason')
        require(tid and value['model'] in CHANNELS and type(value['paused']) is bool,'通道无效','invalid')
    elif kind=='control.policy':
        fields('model','cap','parallel')
        require(value['model'] in (None,*CHANNELS),'模型不可选','invalid')
        require(value['cap'] is None or type(value['cap']) is int and 0<=value['cap']<2**53,
                '上限须为非负安全整数','invalid')
        require(value['parallel'] is None or (not tid and type(value['parallel']) is int and
                1<=value['parallel']<=MAX_PARALLEL),'并发设置无效','invalid')
    elif kind=='approval.open':
        fields('agent','reason')
        require(tid,'请指定任务','invalid')
        store._text(value,'agent')
    elif kind=='approval.receipt':
        fields('ref','reason','decision')
        require(type(value['ref']) is int and value['decision'] in ('confirmed','declined','withdrawn'),
                '必须登记真实外部回执','invalid')
    elif kind=='job.resolved':
        fields('job','repair','reason')
        require(tid and value['job']!=value['repair'],'请选择不同的原事项和修复回合','invalid')
        store._text(value,'job')
        store._text(value,'repair')
    elif kind=='job.review':
        fields('job','reason','verdict')
        require(tid and value['verdict'] in ('blocked','accepted'),'验收结论无效','invalid')
        store._text(value,'job')
    if 'reason' in value:
        store._text(value,'reason')

    def validate(db):
        events=store.read_events(db)
        if kind=='control.global':
            prior=global_hold(events)['revision']
        elif kind=='control.model':
            prior=model_hold(events,pid,tid,value['model'])['revision']
        elif kind=='control.policy':
            prior=policy(events,pid,tid)['revision']
        elif kind=='approval.receipt':
            opened=next((v for v in requests(events) if v['project_id']==pid and v['task_id']==tid
                         and v['id']==value['ref']),None)
            require(opened and not opened['reply'],'请求不存在或已有回执','conflict')
            require(opened['kind']!='host.prompt','实时请求须在原通道中单次决定，不能登记外部回执。')
            prior=opened['id']
        elif kind=='job.resolved':
            require(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='jobs'").fetchone(),
                    '没有执行记录')
            rows=db.execute('SELECT rowid AS position,* FROM jobs WHERE request_id IN (?,?) '
                            'AND project_id=? AND task_id=?',(value['job'],value['repair'],pid,tid)).fetchall()
            by_id={j['request_id']:j for j in rows}
            old,repair=by_id.get(value['job']),by_id.get(value['repair'])
            require(old and repair and repair['position']>old['position'] and repair_started_after(old,repair,events),
                    '须有同任务后续修复回合')
            prior=outcome(old,events)
            require(not prior['resolved'] and (old['status']=='failed' or prior['stage']=='blocked'),
                    '原事项已处理或无需解决','conflict')
            require(repair['status']=='completed' and repair['turn_id']
                    and outcome(repair,events)['stage']=='accepted','修复回合须已验收')
            prior=0
        elif kind=='job.review':
            require(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='jobs'").fetchone(),
                    '没有执行记录')
            job=db.execute('SELECT * FROM jobs WHERE request_id=? AND project_id=? AND task_id=?',
                           (value['job'],pid,tid)).fetchone()
            require(job and job['status']=='completed' and job['turn_id'],'须有已结束的真实回合')
            current=outcome(job,events)
            require(not current['review'],'已有验收结论','conflict')
            if value['verdict']=='accepted':
                require(current['stage']=='pending' and job['result'] not in (None,'null','""'),
                        '缺少成果或存在受阻记录，请核对新的执行结果')
            prior=0
        else:
            prior=0
        require(prior==rev,'记录已变化，请刷新后核对','conflict')

    return store.apply(path,dict(action='event.record',kind=kind,request_id=req,source=source,
                                 project_id=pid,task_id=tid,evidence=value),validate=validate)


def host_usage(runs):
    """Independent host receipts are available even without a native session snapshot."""
    for job in runs:
        if not job['turn_id'] and job['status']=='failed':
            continue
        partial=job['status']=='unknown' or job.get('receipts',{}).get('finished',{}).get('reconciled')
        values=dict(input=job['input_tokens'],output=job['output_tokens'],used=job['used'],cached=job['cached'])
        if partial:
            values=dict.fromkeys(values) | {'partial':values}
        yield dict(values,role=job['task_id']+' · '+job['model'],id=job['thread_id'],
                   request_id=job['request_id'],at=job['updated_at'])


def allocations(data, usage, cfg, runs):
    """Split only at measured boundaries. Never divide a shared thread by estimates."""
    pid=cfg.get('project_id')
    windows={w['id']:w for w in cfg.get('allocations',[])}
    by_request={j['request_id']:j for j in runs}
    result=[]
    for row in usage['rows'] if usage else host_usage(runs):
        sid=row['id']
        job=by_request.get(row.get('request_id'))
        if job:
            result.append(dict(row,project_id=job['project_id'],task_id=job['task_id'],
                               agent=job['request_id'],model=job['model'],origin='host'))
            continue
        window=windows.get(sid)
        if not window or any(type(row.get(k)) is not int or row[k]<window['subtotal'][k] for k in COSTS):
            result.append(dict(row,project_id=pid,task_id=None,agent=None,model=None,origin='manual'))
            continue
        for slot in ('first','second'):
            tid=window[slot]
            assignment=next((a for t in data['tasks'] if (t['project_id'],t['id'])==(pid,tid)
                             for a in t['assignments'] if a['thread_id']==sid),None)
            counts={k:(window['subtotal'][k] if slot=='first' else row[k]-window['subtotal'][k]) for k in COSTS}
            result.append(dict(**counts,id=sid,role=row['role'],project_id=pid,task_id=tid,
                               agent=assignment['id'] if assignment else None,
                               model=assignment['model'] if assignment else None,origin='native',
                               cap=window[slot+'_budget'],at=window['first_at'] if slot=='first' else row['at']))
    return result


def summary(rows):
    return {k:sum(r[k] for r in rows) if rows and all(type(r.get(k)) is int for r in rows) else None
            for k in COSTS}


def reserved(job):
    return max(0,PER_TURN-(job['used'] or 0)) if job['status'] in ACTIVE else 0


def budget(usage, runs, cfg):
    unlimited='limit' in cfg and cfg['limit'] is None
    active=[j for j in runs if j['status'] in ACTIVE]
    held=sum(reserved(j) for j in active)
    # Live jobs without their first usage event are reserved in full. Unknown prior spend is never zero.
    check=None
    if usage and cfg:
        try:
            age=datetime.now(timezone.utc).timestamp()-datetime.fromisoformat(usage['checked']).timestamp()
            if 0<=age<120 and usage['limit']==cfg['limit']:
                known=[r['used'] for r in usage['rows'] if r.get('used') is not None]
                missing=[r for r in usage['rows'] if r.get('used') is None]
                if all(any(j['status']!='unknown' and r.get('request_id')==j['request_id'] for j in active)
                       for r in missing) and len(known)>=len(cfg['threads']):
                    retained = usage.get('retained_used', 0)
                    if type(retained) is int and retained >= 0:
                        check=sum(known) + retained
        except (ValueError,TypeError,KeyError):
            pass
    if unlimited:
        return dict(unlimited=True,held=0,buffer=0,turn=None,parallel=MAX_PARALLEL,
                    available=None,fresh=check is not None)
    free=None if check is None else max(0,cfg['limit']-check-held-RESERVE)
    return dict(held=held,buffer=RESERVE,turn=PER_TURN,parallel=MAX_PARALLEL,
                available=free,fresh=check is not None,unlimited=False)


def gate(data, runs, rows, limits, pid, tid, model, cfg, *, enqueue=False):
    """Pure preflight shared by the dashboard and the serialized admission path."""
    events=data['events']
    project=next((p for p in data['projects'] if p['id']==pid),None)
    task=next((t for t in data['tasks'] if (t['project_id'],t['id'])==(pid,tid)),None)
    running=[j for j in runs if j['status'] in ACTIVE]
    local=[j for j in running if j['project_id']==pid]
    parent=None
    family={tid}
    for f in data.get('flows',[]):
        if f['project_id']!=pid:
            continue
        branch_ids={n['task_id'] for n in f['nodes'].values()}
        if tid in branch_ids and tid!=f['task_id']:
            parent=f['task_id']
    for f in data.get('flows',[]):
        if f['project_id']==pid and f['task_id']==(parent or tid):
            family.update(n['task_id'] for n in f['nodes'].values())
    if not project or cfg.get('project_id')!=pid:
        return '此项目未授权 Codex 执行'
    if global_hold(events)['paused']:
        return '全局暂停新派发'
    if project['status']!='active':
        return '项目暂停新派发'
    if tid and (not task or task['status']!='running'):
        return '任务未处于进行中'
    if tid and model_hold(events,pid,tid,model)['paused']:
        return '本任务已暂停该模型的新派发'
    if parent:
        if not any(t['id']==parent and t['project_id']==pid and t['status']=='running' for t in data['tasks']):
            return '上级任务未处于进行中'
        if model_hold(events,pid,parent,model)['paused']:
            return '上级任务已暂停该模型的新派发'
    if tid and any(not r['reply'] and r['project_id']==pid and r['task_id'] in
                   ({tid,parent} if parent else family) for r in requests(events)):
        return '本任务有待核对的审批请求'
    if any(j['status']=='unknown' for j in running):
        return '存在待核对的宿主执行，禁止重派'
    if any(j['task_id']==tid for j in local):
        return '本任务已有在途执行'
    if any(a['status'] in ('issued','active') and a['write_paths']
           for t in data['tasks'] if t['project_id']==pid for a in t['assignments']):
        return '项目仍有保留写入范围的原生分工'
    if not enqueue:
        if len(running)>=resource_pool.capacity(events)['limit']:
            return '并发位置已用完'
        if len(local)>=(policy(events,pid)['parallel'] or MAX_PARALLEL):
            return '项目并发位置已用完'
        if tid and len([j for j in local if j['task_id'] in family])>=cfg.get('flow_parallel',MAX_PARALLEL):
            return '本次开发的授权执行位已用完'
    scopes = [None,tid,parent] if parent else [None,tid] if tid else [None]
    if not limits['fresh'] and (not limits['unlimited'] or any(
            policy(events,pid,s)['cap'] is not None for s in scopes)):
        return '用量缺失或快照已过期，请单次核对'
    if not limits['unlimited'] and limits['available']<PER_TURN:
        return '扣除收尾余量后不足一次预留'
    for scope in scopes:
        cap=policy(events,pid,scope)['cap']
        if cap is not None:
            included=family if scope==(parent or tid) else {scope}
            spend=sum((r['used'] or 0) for r in rows if r['project_id']==pid and
                      (scope is None or r['task_id'] in included))
            held=sum(reserved(j) for j in local if scope is None or j['task_id'] in included)
            if spend+held+PER_TURN>cap:
                return ('项目' if scope is None else '任务')+'额度不足'
    return None


def host_interval(job):
    """A matched start and normal finish on both clocks, with an identifiable host turn."""
    r = job['receipts']
    if not (job['status'] == 'completed' and job['turn_id'] and job['thread_id']
            and 'started' in r and 'finished' in r):
        return None
    start, end = r['started'], r['finished']
    if (end.get('reconciled') or end.get('outcome') != 'completed'
            or any(type(v) is not int for v in (start.get('host_start'), end.get('host_start'), end.get('host_end')))
            or start['host_start'] != end['host_start'] or not 0 <= start['host_start'] <= end['host_end']):
        return None
    try:
        a, b = (datetime.fromisoformat(row.get('at')) for row in (start, end))
        if a.tzinfo and b.tzinfo and a <= b:
            return a, b, start['host_start'], end['host_end'], job
    except (TypeError, ValueError):
        pass
    return None


def host_intervals(runs):
    """Exclude all sides of an ambiguous identity within the selected scope."""
    runs = tuple(runs)
    counts = {key: Counter(row.get(key) for row in runs) for key in ('request_id', 'turn_id')}
    for job in runs:
        if any(not job.get(k) or c[job[k]] != 1 for k, c in counts.items()):
            continue
        span = host_interval(job)
        if span:
            yield span


def overlaps(runs):
    """Only intersect independently identified host turns, never job queue lifetimes."""
    intervals = host_intervals(runs)
    pending=[]
    rows=[]
    for a,b,c,d,job in sorted(intervals,key=lambda v:v[0]):
        pending=[v for v in pending if v[1]>a]
        for _,ob,oc,od,other in pending:
            if (other['turn_id']==job['turn_id'] or other['thread_id']==job['thread_id'] or
                    (other['project_id'],other['task_id'])==(job['project_id'],job['task_id'])):
                continue
            host=min(d,od)-max(c,oc)
            observed=(min(b,ob)-a).total_seconds()
            if host>0 and observed>0:
                rows.append(dict(first=other['request_id'],second=job['request_id'],
                                 host_s=host,observed_s=observed))
        pending.append((a,b,c,d,job))
    return rows[::-1]


def project(data, runs, usage, cfg):
    rows=allocations(data,usage,cfg,runs)
    limits=budget(usage,runs,cfg)
    events=_DisplayEvents(data['events'])
    resource_pool.project(data)
    display={**data, 'events':events}
    limits['parallel']=data['capacity']['limit']
    for j in runs:
        j.update(outcome(j,events))
    for p in data['projects']:
        pid=p['id']
        p['policy']=policy(events,pid)
        p['gate']=gate(display,runs,rows,limits,pid,None,None,cfg)
    for t in data['tasks']:
        pid,tid=t['project_id'],t['id']
        t['stage']=task_stage(t,task_rows(data,runs,pid,tid),events)
        t['policy']=policy(events,pid,tid)
        t['holds']={m:model_hold(events,pid,tid,m) for m in CHANNELS}
        t['gates']={m:gate(display,runs,rows,limits,pid,tid,m,cfg) for m in CHANNELS}
    return dict(global_hold=global_hold(events),approvals=requests(events),allocations=rows,overlaps=overlaps(runs),
                budget=limits,historical=cfg.get('historical'),models=CHANNELS)

