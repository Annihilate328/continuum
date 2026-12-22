"""Per-goal team contracts. Only the operator can change models or edit an accepted plan."""
from copy import deepcopy

import contracts
import jobs
import store
import workspaces as ws
from contracts import PLANNER, WORKER, TEXT, obj, enum
from oversight import require

MODELS=(PLANNER,WORKER)
DECISION='本机控制台 · 确认自适应分工'
PLAN=obj(status=enum('ready','blocked'),scope=enum('within_scope','needs_decision'),summary=TEXT,
         rows={'type':'array','items':obj(key=enum('a','b','c','d'),title=TEXT,objective=TEXT,criterion=TEXT,
                 files={'type':'array','items':TEXT},depends={'type':'array','items':enum('a','b','c','d')})})


def options(value):
    require(type(value) is dict and {'confirm','planner'}<=set(value)<={'confirm','planner','continuation','files','memory'}
            and type(value['confirm']) is bool and ('continuation' not in value or value['continuation'] is True)
            and value['planner'] in MODELS and (value['confirm'] or value['planner']==PLANNER),
            '请核对分工确认方式和规划模型。','invalid')
    if 'memory' in value:
        ids=value['memory']
        require(type(ids) is list and 1<=len(ids)<=3 and all(type(i) is int and i>0 for i in ids)
                and len(ids)==len(set(ids)), '本次最多带入 3 条不同的同项目验收记录。','invalid')
    if 'files' in value:
        files=value['files']
        require(type(files) is list and 1<=len(files)<=8 and all(type(p) is str and p for p in files)
                and len(files)==len(set(files)),'请为本次任务选择互不重复的文件。','invalid')
    return deepcopy(value)


def pool(template):
    original=template.get('pool',template['targets'])
    return [path for group in original.values() for path in group]


def limit(t):
    people=min(4,len(pool(t)))
    return 2+people+(1+people)*t['rounds']


def workers(f):
    return tuple(f['branches']) if f.get('team') else contracts.KEYS


def validate(rows,d,*,custom):
    import team_rules
    try:
        return team_rules.validate(rows,pool(d),custom=custom)
    except ValueError as exc:
        raise store.StoreError('invalid',str(exc)) from exc


def proposed(job,d):
    v=contracts.parse(job,PLAN)
    require(v['scope']=='within_scope' and v['status']=='ready','请核对目标和权限 · '+v['summary'])
    require(v['summary'].strip(),'规划须说明人数和依赖的选择理由。')
    return v['summary'],validate(v['rows'],d,custom=False)


def initialise(f):
    settings=options(f['autonomy']['policy']['team'])
    d=f['development']
    d['pool']=deepcopy(d['targets'])
    f['team']=dict(settings=settings,waiting=False,handoffs={})
    f['nodes']['plan']['model']=settings['planner']


def planning(f,j):
    team=f['team']
    f['summary'],team['proposed']=proposed(j,f['development'])
    team['waiting']=team['settings']['confirm']
    f['phase']='confirm'
    if not team['waiting']:
        allocate(f,team['proposed'],PLANNER)


def allocate(f,rows,reviewer):
    import team_rules
    require(reviewer in MODELS,'请选择本项目已开放的验收模型。','invalid')
    require(len(rows)+2<=f['autonomy']['policy']['max_turns'],'人数超出本次已确认回合数。')
    team=f['team']
    team.update(rows=rows,reviewer=reviewer,waiting=False,levels=team_rules.levels(rows))
    f['development']['targets']={r['key']:r['files'] for r in rows}
    f['branches']={r['key']:{k:r[k] for k in ('title','objective','criterion')} for r in rows}


def assignment(f,k):
    return next(r for r in f['team']['rows'] if r['key']==k)


def confirmation(db,f,cmd):
    import orchestrator as flow
    team=f.get('team')
    require(team and team['waiting'] and team['settings']['confirm'] and f['phase']=='confirm'
            and not f['paused'] and f['autonomy']['state']=='active' and set(f['nodes'])=={'plan'}
            and type(cmd['revision']) is int and cmd['revision']==f['revision'],
            '分工已变化或不再等待确认，请刷新。','conflict')
    rows=validate(cmd['rows'],f['development'],custom=True)
    allocate(f,rows,cmd['reviewer'])
    event=flow.event(db,f,f['task_id'],'flow.assignment_confirmed',
             dict(workflow=f['id'],request=cmd['request_id'],revision=f['revision'],
                  plan=f['nodes']['plan']['jobs'][-1],rows=rows,reviewer=cmd['reviewer']),DECISION)
    team['decision']=event['id']
    flow.fork(db,f)


def verify(f,data):
    """Rebind the persisted layout and models to the original grant and, if applicable, a human edit."""
    team=f['team']
    d=f['development']
    import team_load
    team_load.verify(f,data)
    import project_memory
    project_memory.verify(f,data)
    settings=options(f['autonomy']['policy']['team'])
    receipt=next((e for e in data['events'] if e['id']==d['event']),None)
    require(receipt and receipt['kind']=='permission' and receipt['project_id']==f['project_id']
            and receipt['task_id']==f['task_id'] and receipt['evidence']['automation']==f['autonomy']['policy']
            and team.get('context')==receipt['evidence'].get('context')
            and team['settings']==settings and f['nodes']['plan']['model']==settings['planner']
            and d['pool']==receipt['evidence']['scope']['targets']
            and ('files' not in settings or settings['files']==pool(d)),'分工与单次授权不符。')
    if 'rows' not in team:
        require(set(f['nodes'])=={'plan'} and not f['branches'] and d['targets']==d['pool'],
                '尚未确认分工，不能派发。')
        return
    rows=validate(team['rows'],d,custom=True)
    if settings['confirm']:
        choice=next((e for e in data['events'] if e['id']==team.get('decision')),None)
        require(choice and choice['kind']=='flow.assignment_confirmed' and choice['source']==DECISION and
                choice['project_id']==f['project_id'] and choice['task_id']==f['task_id'],'缺少分工确认回执。')
        value=choice['evidence']
        require(value['workflow']==f['id'] and value['plan']==f['nodes']['plan']['jobs'][-1] and
                value['rows']==rows and value['reviewer']==team['reviewer'],'分工或验收模型和确认的版本不符。')
    else:
        require(rows==team['proposed'] and team['reviewer']==PLANNER and all(r['model']==WORKER for r in rows),
                '自动分工不允许模型自行更换配置。')
    keys=[r['key'] for r in rows]
    require(not team['waiting'] and set(f['nodes'])=={'plan','review',*keys} and
            list(workers(f))==keys and f['nodes']['review']['model']==team['reviewer'] in MODELS
            and f['nodes']['review']['depends']==keys and d['targets']=={r['key']:r['files'] for r in rows},
            '执行清单、验收依赖或文件归属与分工不符。')
    for r in rows:
        k=r['key']
        n=f['nodes'][k]
        require(n['model']==r['model'] and n['depends']==(r['depends'] or ['plan']) and n['title']==r['title']
                and f['branches'][k]=={name:r[name] for name in ('title','objective','criterion')},
                '分工职责、模型或依赖不符。')


def verify_plan(f,job):
    summary,rows=proposed(job,f['development'])
    require(f['team']['proposed']==rows and f['summary']==summary,'规划原件与登记版本不符。')


def affected(f,keys):
    if not keys or not f.get('team'):
        return list(keys)
    import team_rules
    try:
        return team_rules.affected(f['team']['rows'],list(keys))
    except ValueError as exc:
        raise store.StoreError('invalid',str(exc)) from exc


DIRECTED='本机主控 · 单次定向修订'


def approved_turns(f):
    """A separate local decision never edits the original automatic policy."""
    d=f['development']
    if f.get('team') and d.get('correction'):
        return d['correction']['max_turns']
    return f['autonomy']['policy']['max_turns']


def verify_directed(data,f):
    """One locally documented manual repair of one terminal branch, then independent review.

    No browser operation can issue or attach this permission. Each check rebinds the
    exact pre-existing requests and review, assignment, models, and authorized files.
    """
    d=f['development']
    ext=d['correction']
    a=f['autonomy']
    branch=ext['branch']
    keys=workers(f)
    require(set(ext)=={'event','branch','max_turns'} and branch in keys and affected(f,[branch])==[branch]
            and d['rounds']==2 and d['used_rounds'] in (1,2) and a['state'] in ('held','manual','delivered')
            and f['nodes'][branch]['model']==WORKER and f['nodes']['review']['model']==PLANNER,
            '单支定向修订不能代替下游返工或修改原分工。')
    event=next((e for e in data['events'] if e['id']==ext['event']),None)
    require(event and event['id']>d['event'] and event['kind']=='permission' and event['source']==DIRECTED
            and event['task_id']==f['task_id'] and event['project_id']==f['project_id'],'缺少本任务独立的定向许可。')
    v=event['evidence']
    require(v['type']=='local.adaptive.manual-repair.v1' and v['workflow']==f['id']
            and v['source_event']==d['event'] and v['original_grant']==d['grant']
            and v['branch']==branch and v['files']==d['targets'][branch]
            and v['models']==[WORKER,PLANNER] and v['effort']=='high' and v['extra_turns']==2
            and v['integration']=='manual','修订任务、文件、模型或集成方式不符。')
    requests=deepcopy(v['requests'])
    count=sum(map(len,requests.values()))
    require(set(requests)==set(f['nodes']) and count<=a['policy']['max_turns']
            and count+2==ext['max_turns']==v['max_turns'] and len(requests['review'])==2
            and any(r['job']==requests['review'][-1] and r['sha256']==v['reviewed_sha256']
                    and r['pair']=={k:requests[k][-1] for k in keys} for r in d['reviews']),
            '单次修订须绑定最新独立验收版本和全部已用请求。')
    if d['used_rounds']==1:
        require(f['phase']=='decision' and f['review'][branch]['verdict']=='revise' and
                all(k==branch or f['review'][k]['verdict']=='pass' for k in keys),'只能退回唯一未通过的末端分支。')
    else:
        for k in (branch,'review'):
            requests[k].append(f"wf-{f['id']}-{k}-{len(requests[k])+1}")
    require(requests=={k:n['jobs'] for k,n in f['nodes'].items()},'定向许可只允许本支修订与一次联合重验。')


def ready(f,k):
    return not f.get('team') or k not in workers(f) or all(
        dep in f['reports'] for dep in assignment(f,k)['depends'])


def upstream(db,f,k,*,live=False):
    """Verify a direct predecessor's stopped job, artifact bytes and checks before handing it off."""
    import development as dev
    import preset_checks
    sources=[]
    depends=assignment(f,k)['depends']
    if not depends:
        return sources
    require(ready(f,k),'等待前置分支交回成果。')
    by_id={j['request_id']:j for j in jobs.read(db)}
    for parent in depends:
        rid=dev.latest(f,parent)
        j=by_id[rid]
        require(j['model']==f['nodes'][parent]['model'] and j['task_id']==f['nodes'][parent]['task_id']
                and j['project_id']==f['project_id'] and dev.writer_result(j,f,parent)==f['reports'][parent],
                '上游回执与停写依据不匹配。')
        contents=dev.files(db,f['id'],rid)
        changes=f['development']['changes'][parent]
        require(contents and {p:ws.digest(raw) for p,raw in contents.items()}=={e['path']:e['after'] for e in changes}
                and set(contents)<=set(f['development']['targets'][parent]),'上游成果与文件归属或摘要不匹配。')
        for name,raw in sorted(contents.items()):
            if live:
                p=ws.location(f['id'],rid)
                ws.directory(p)
                require(ws.inspect(p).get(name)==raw,'上游停写副本发生变化，暂停派发。')
                preset_checks.check(name,raw,root=f['development'].get('root'))
            sources.append(dict(branch=parent,job=rid,path=name,sha256=ws.digest(raw)))
    return sources


def release(db,f,k):
    """Persist a handoff before enqueueing, once per attempt, never by time or screen status."""
    import development as dev
    if not f.get('team') or not assignment(f,k)['depends']:
        return False
    rid=dev.latest(f,k)
    records=f['team']['handoffs']
    if rid in records:
        return False
    files=upstream(db,f,k,live=True)
    require(files,'没有实际可交接的前置成果。')
    records[rid]=dict(files=files,at=jobs._now())
    return True


def handoff(f,k):
    if not f.get('team') or k not in workers(f) or not assignment(f,k)['depends']:
        return []
    rid=f['nodes'][k]['jobs'][-1]
    saved=f['team']['handoffs'].get(rid)
    require(saved and saved['files'],'缺少前置成果交接记录。')
    return saved['files']


def bundle(f,k):
    rid=f['nodes'][k]['jobs'][-1]
    return ws.base(f['id'])/'handoffs'/ws.location(f['id'],rid).name


def inputs(db,f,k):
    import development as dev
    sources=handoff(f,k)
    if not sources:
        return ()
    require(sources==upstream(db,f,k,live=True),'前置成果版本已变化。')
    folder=bundle(f,k)
    material={v['path']:dev.files(db,f['id'],v['job'])[v['path']] for v in sources}
    ws.materialize(folder,material,sources[0]['path'])
    return tuple((folder/v['path'],v['sha256']) for v in sources)


def check_inputs(db,f,k):
    import development as dev
    sources=handoff(f,k)
    if not sources:
        return
    actual=ws.inspect(bundle(f,k))
    require({p:ws.digest(raw) for p,raw in actual.items()}=={v['path']:v['sha256'] for v in sources}
            and all(actual[v['path']]==dev.files(db,f['id'],v['job'])[v['path']] for v in sources),
            '只读交接文件和已封存版本不一致。')


def proof(db,f,k,job,report):
    import development as dev
    rid=job['request_id']
    saved=f.get('team',{}).get('handoffs',{}).get(rid)
    if not saved:
        return
    sources=saved['files']
    require(job['receipts']['sandbox'].get('inputs_readonly')==[v['sha256'] for v in sources],
            '未收到只读交接文件的沙箱核验回执。')
    refs=report['references']
    require(len(refs)==len(sources) and {p['file'] for p in refs}=={v['path'] for v in sources},
            '下游须核对每个交接文件。')
    docs={}
    for v in sources:
        require(v['job'] in f['nodes'][v['branch']]['jobs'] and v['branch'] in assignment(f,k)['depends'],
                '交接文件来源与依赖不符。')
        raw=dev.files(db,f['id'],v['job'])[v['path']]
        require(ws.digest(raw)==v['sha256'],'只读交接的版本不符。')
        docs[v['path']]=raw.decode('utf-8-sig').splitlines()
    for ref in refs:
        contracts.proof(ref,docs)


def verify_handoffs(db,f):
    for k in workers(f):
        require(handoff(f,k)==upstream(db,f,k),'交接文件与最终分工或上游版本不一致。')
