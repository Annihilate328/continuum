"""One explicit operator action publishes an accepted schedule and its independent report."""
import json
import subprocess
import sys
from datetime import datetime

import development
import dispatch_queue
import jobs
import orchestrator
import resource_pool
import resources
import store
import template_access
import workspaces as ws
from oversight import MAX_PARALLEL, require

SOURCE={'desktop/live/schedule_export.py','desktop/live/decision_view.js'}
CHECKER={'inspector/priority.py','inspector/priority_report.py'}


def ready(data):
    bound={t['project_id']:t['bound'] for t in data.get('templates',[]) if t['bound']}
    flows=[f for f in data.get('flows',[]) if f['phase']=='accepted' and
           f.get('development',{}).get('template_event') and bound.get(f['project_id'])==f['task_id']]
    a=next((f for f in flows if targets(f)==SOURCE),None)
    b=next((f for f in flows if targets(f)==CHECKER),None)
    if not a or not b or any(e['kind']=='delivery.verified' and
            e['evidence'].get('sender')==a['id'] for e in data['events']):
        return None
    return dict(sender=a['id'],receiver=b['id'],source_sha=a['development']['reviewed_sha256'],
                checker_sha=b['development']['reviewed_sha256'])


def targets(f):
    return {item['path'] for batch in f.get('development',{}).get('changes',{}).values() for item in batch}


def validate(db,server,uid,expected,sha):
    f=orchestrator.current(db,uid)
    dev=f.get('development',{})
    require(f['phase']=='accepted' and dev.get('template_event') and targets(f)==expected
            and dev['integration']['verified'] and dev['integration']['sha256']==sha
            and dev['reviewed_sha256']==sha,'只允许交付已核对的集成版本')
    development.authorized(server,f,orchestrator.data_in(db))
    require(store._require(db,'tasks',project_id=f['project_id'],id=f['task_id'])['status']=='running'
            and store._require(db,'projects',id=f['project_id'])['status']=='active','项目或任务已暂停或结束')
    require(not development.conflicts(f,after=True) and
            development.fingerprint(development.proposal(db,f))==sha,'集成原件有变化，禁止交付')
    return f


def inputs(db,flows):
    scope={rid for f in flows for n in f['nodes'].values() for rid in n['jobs']}
    runs=[j for j in jobs.read(db) if j['request_id'] in scope]
    def terminal(r):
        end=r['receipts'].get('finished',{})
        complete=(r['status']=='completed' and end.get('process_closed') is True
                  and end.get('outcome')=='completed' and not end.get('reconciled'))
        interrupted=(r['status']=='failed' and end.get('outcome')=='interrupted'
                     and end.get('reconciled') is True)
        return (r['turn_id'] and r['thread_id'] and r['receipts'].get('sending')
                and r['receipts'].get('started') and (complete or interrupted))
    require(len(runs)==len(scope) and all(terminal(r) for r in runs),'实际执行回执不全')
    queue=[r for r in dispatch_queue.read(db) if r['request_id'] in scope]
    choices=[d for d in resource_pool.decisions(db) if d['request_id'] in scope]
    require(len(queue)==len(choices)==len(runs) and all(q['state']=='admitted' for q in queue),
            '任务占位凭据不完整，禁止交付')
    start=min(f['created_at'] for f in flows)
    end=max(j['receipts']['finished']['at'] for j in runs)
    family={(f['project_id'],f['task_id']) for f in flows}
    # Include a real pre-existing setting if the operator changed priority
    # or seat count before starting the first plan. Replay from the last
    # default value. Do not manufacture an initial event.
    settings=[e for e in store.read(db)['events'] if e['recorded_at']<=end and
              (e['kind']=='control.capacity' or e['kind']=='control.priority' and
               (e['project_id'],e['task_id']) in family)]
    initial={}
    changes=[]
    for e in settings:
        if e['recorded_at']>=start:
            changes.append(e)
            continue
        capacity=e['kind']=='control.capacity'
        key=None if capacity else (e['project_id'],e['task_id'])
        value=e['evidence']['limit' if capacity else 'level']
        if value==(MAX_PARALLEL if capacity else resource_pool.NORMAL):
            initial.pop(key,None)
        else:
            initial.setdefault(key,[]).append(e)
    prefix=sorted((e for group in initial.values() for e in group),key=lambda e:e['id'])
    require(not any(e['evidence']['occupied'] for e in prefix),
            '初始调度设置关联了本批以外的执行，无法单独核验')
    changes=prefix+changes
    check_occupancy(runs,queue,choices,changes)
    return runs,queue,choices,changes


def check_occupancy(runs,queue,choices,changes):
    """Replay actual admissions as well as decisions. Capacity cuts never evict older leases."""
    stamp=datetime.fromisoformat
    finish={j['request_id']:stamp(j['receipts']['finished']['at']) for j in runs}
    seats={q['request_id']:stamp(q['admitted_at']) for q in queue}
    require(seats.keys()==finish.keys()=={d['request_id'] for d in choices}
            and all(at<finish[rid] for rid,at in seats.items()),'占位与回执未能一一对应')
    cuts=[(stamp(e['recorded_at']),e['evidence']['limit']) for e in changes if e['kind']=='control.capacity']
    # At a shared timestamp an adjustment is recorded after releases and
    # before new admissions. This differs from the post-admission census.
    for e in changes:
        at=stamp(e['recorded_at'])
        carried=sum(start<at<finish[key] for key,start in seats.items())
        require(e['evidence']['occupied']==carried,'调整时原有占位数不一致，停止交付')
    prior=None
    for d in choices:
        rid=d['request_id']
        when=stamp(d['at'])
        at=seats[rid]
        require((prior is None or prior<=when) and when<=at,'调度事务时序不一致')
        prior=at
        before=sum(key!=rid and start<=when<finish[key] for key,start in seats.items())
        require(before==d['occupied'] and before<d['seat_limit'],'决定时已占位数量不一致')
        limit=next((n for t,n in reversed(cuts) if t<=at),MAX_PARALLEL)
        occupied=sum(start<=at<finish[key] for key,start in seats.items())
        require(0<occupied<=limit<=MAX_PARALLEL and d['seat_limit']==limit,
                '实际占位超出当时可用执行位，停止交付')


def independent(root,path):
    """Run only the installed and checked local CLI. No shell, API key or Codex turn."""
    runner="""import pathlib,sys,types
package=types.ModuleType('inspector')
package.__path__=[str(pathlib.Path.cwd()/'inspector')]
sys.modules['inspector']=package
from inspector.priority_report import main
sys.exit(main(sys.argv[1:]))
"""
    args=[sys.executable,'-I','-B','-S','-X','utf8','-c',runner,str(path)]
    try:
        proc=subprocess.run(args,cwd=root,stdin=subprocess.DEVNULL,capture_output=True,timeout=30)
    except (subprocess.SubprocessError,OSError) as exc:
        raise store.StoreError('blocked','独立核验未返回，请保留凭据并核对工具') from exc
    require(proc.returncode==0 and not proc.stderr and proc.stdout.strip(),'核验方没有确认本次调度，保留凭据')
    text=proc.stdout.decode('utf8').replace('\r\n','\n')
    require(text.startswith('# ') and '|' in text,'核验方未生成可查阅的报告')
    return text.encode('utf8')


def assign(server,uid,receiver,name,body):
    """Repeat the same claim only if its project, path and original digest are identical."""
    with jobs._transaction(server.db) as db:
        _,path=resources.target(db,server,uid,receiver,name)
        prior=next((r for r in resources.records(db) if r['workflow']==uid and
                    r['destination']==str(path) and r['state'] in ('published','held')),None)
    if prior:
        require(prior['digest']==ws.digest(body),'已有不同的交付版本，保留原件','conflict')
        if prior['state']=='published':
            require(ws.read(path)==body,'原报告已变化，禁止覆盖','conflict')
            return prior['id'],path
    else:
        prior=resources.claim(server,uid,receiver,name,body)
    require(prior['state']=='held',prior['reason'],'conflict')
    return prior['id'],resources.publish(server,prior['id'],uid,receiver,name,body)


def command(server,cmd):
    require(set(cmd)=={'action','request_id','sender','receiver','source_sha','checker_sha'} and
            all(store._text(cmd,k)==cmd[k] for k in cmd) and cmd['action']=='delivery.publish'
            and len(cmd['request_id'])<=100,'交付请求不匹配','invalid')
    require(template_access.trusted(server.db,server.access),'仅限本机控制台')
    sender,receiver=cmd['sender'],cmd['receiver']
    digest=ws.digest(store._json(cmd).encode())
    with server.gate:
        with jobs._transaction(server.db) as db:
            prior=store._find(db,'events',request_id=cmd['request_id'])
            if prior:
                e=store._event(prior)
                require(e['kind']=='delivery.verified' and e['evidence']['command']==digest,
                        '请求标识已被占用','conflict')
                return e['evidence']
            done=next((e for e in store.read(db)['events'] if e['kind']=='delivery.verified' and
                       e['evidence'].get('sender')==sender),None)
            if done:
                require(all(done['evidence'].get(k)==cmd[k] for k in ('sender','receiver','source_sha','checker_sha')),
                        '该协作已交付其他版本','conflict')
                return done['evidence']
            a=validate(db,server,sender,SOURCE,cmd['source_sha'])
            b=validate(db,server,receiver,CHECKER,cmd['checker_sha'])
            root=ws.root_of(b)
            require(ws.root_of(a)==ws.ROOT and root!=ws.ROOT and
                    'desktop/live/receipt_export.py' in a['files'] and
                    {'inspector/schema.py','inspector/audit.py','inspector/policy_spec.py'}<=b['files'].keys(),
                    '交付的输入、核验工具或工程与约定不符')
            bundle=inputs(db,[a,b])
        from schedule_export import build_schedule
        try:
            document=build_schedule(*bundle)
        except ValueError as exc:
            raise store.StoreError('blocked','调度凭据校验失败，未传递给核验方') from exc
        raw=(json.dumps(document,ensure_ascii=False,indent=2)+'\n').encode('utf8')
        ws.base(receiver)
        ws.directory(root/'evidence'/receiver,root=root,create=True)
        ident,path=assign(server,sender,receiver,'schedule.json',raw)
        report=independent(root,path)
        require(ws.read(path)==raw and not development.conflicts(b,after=True)
                and not development.conflicts(a,after=True),'核验期间文件发生变化，保留现场')
        rid,output=assign(server,receiver,receiver,'priority.md',report)
        require(ws.read(output)==report,'交付报告回读失败')
        complete=[j for j in bundle[0] if j['status']=='completed']
        interrupted=[j for j in bundle[0] if j['status']=='failed']
        require(len(document['receipts']['rows'])==len(complete)
                and len(document.get('interrupted',[]))==len(interrupted)
                and len(document['seats'])==len(bundle[0]),'报告统计范围不一致')
        stats=dict(sender=sender,receiver=receiver,source_sha=cmd['source_sha'],checker_sha=cmd['checker_sha'],
                   command=digest,receipts=ident,report=rid,sha256=ws.digest(report),document=ws.digest(raw),
                   turns=len(bundle[0]),completed=len(complete),interrupted=len(interrupted),
                   used=sum(j['used'] for j in complete),cached=sum(j['cached'] for j in complete),
                   partial_used=sum(j['used'] for j in interrupted),partial_cached=sum(j['cached'] for j in interrupted),
                   decisions=len(bundle[2]),changes=len(bundle[3]))
        with jobs._transaction(server.db,write=True) as db:
            require(resources.preview(db,rid)['digest']==stats['sha256'],'报告封存未核实')
            for f in (a,b):
                store.apply_in(db,dict(project_id=f['project_id'],task_id=f['task_id'],kind='delivery.verified',
                    evidence=stats,source='控制台 · 交付并回读',action='event.record',
                    request_id=cmd['request_id'] if f is a else None))
        return stats
