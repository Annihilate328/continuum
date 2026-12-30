"""Validate historical team permissions, dependency edges and sealed handoffs."""
from copy import deepcopy

import contracts
import jobs
import store
import workspaces as ws
from contracts import PLANNER, WORKER
from oversight import require

MODELS=(PLANNER,WORKER)
DECISION='本机控制台 · 确认自适应分工'
DIRECTED='本机主控 · 单次定向修订'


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


def workers(f):
    return tuple(f['branches']) if f.get('team') else contracts.KEYS


def validate(rows,d,*,custom):
    import team_rules
    try:
        return team_rules.validate(rows,pool(d),custom=custom)
    except ValueError as exc:
        raise store.StoreError('invalid',str(exc)) from exc


def assignment(f,k):
    return next(r for r in f['team']['rows'] if r['key']==k)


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


def affected(f,keys):
    if not keys or not f.get('team'):
        return list(keys)
    import team_rules
    try:
        return team_rules.affected(f['team']['rows'],list(keys))
    except ValueError as exc:
        raise store.StoreError('invalid',str(exc)) from exc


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


def upstream(db,f,k):
    """Reconstruct a direct predecessor's handoff from sealed artifacts."""
    import development as dev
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
            sources.append(dict(branch=parent,job=rid,path=name,sha256=ws.digest(raw)))
    return sources


def handoff(f,k):
    if not f.get('team') or k not in workers(f) or not assignment(f,k)['depends']:
        return []
    rid=f['nodes'][k]['jobs'][-1]
    saved=f['team']['handoffs'].get(rid)
    require(saved and saved['files'],'缺少前置成果交接记录。')
    return saved['files']


def verify_handoffs(db,f):
    for k in workers(f):
        require(handoff(f,k)==upstream(db,f,k),'交接文件与最终分工或上游版本不一致。')
