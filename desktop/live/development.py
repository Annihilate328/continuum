"""Check grants, sealed artifacts and independent reviews for historical workflows."""
import json

import adaptive
import contracts
import jobs
import store
import template_access
import workspaces as ws
from contracts import KEYS, PLANNER, WORKER
from copy import deepcopy
from oversight import require

OUTPUT=contracts.obj(status=contracts.enum('ready','blocked'),finding=contracts.TEXT,
                     change=contracts.TEXT,check=contracts.TEXT,handoff=contracts.enum('released','blocked'))
CONSUMER=contracts.obj(**OUTPUT['properties'],references={'type':'array','items':contracts.obj(**contracts.PROOF)})


def grants(dbfile,access,data=None):
    """Local grants are provisioned outside the web server. Invalid scopes fail closed."""
    if not access or dbfile.resolve()!=ws.DATA/'live/control.db':
        return {}
    # Never open a second reader inside a dispatch transaction. A pending
    # writer can be waiting on this reader and prevent other readers entering.
    confirmed=(template_access.database_grants(dbfile,access) if data is None else
               template_access.active(data) if template_access.trusted(dbfile,access) else {})
    try:
        path=dbfile.with_name('development-access.json')
        if not path.is_file():
            return confirmed
        value=json.loads(ws.read(path))
        entries=value['projects'] if set(value)=={'projects'} else [value]
        require(type(entries) is list and 0<len(entries)<=8,'本机开发项目清单无效')
        result={}
        for g in entries:
            pid=g['project_id']
            root=ws.project_root(g['root'])
            probe=g.get('probe',ws.PROBE)
            require(isinstance(pid,str) and pid and pid not in result and
                    not any(ws.project_root(v['root'])==root for v in result.values()) and
                    (root==ws.ROOT)==(pid==access['project_id']) and
                    type(g['rounds']) is int and 0<=g['rounds']<=2 and
                    isinstance(g['task_id'],str) and type(g['event']) is int and
                    isinstance(g['goal'],str) and 0<len(g['goal'])<=1200,'开发授权清单无效')
            validate_scope(g['inputs'],g['targets'],root,probe)
            result[pid]=g
        require(not result.keys()&confirmed.keys(),'同一项目出现重复授权')
        return {**result,**confirmed}
    except (OSError,KeyError,TypeError,ValueError,store.StoreError):
        return {}


def grant(dbfile,access,pid=None,data=None,*,tid=None):
    project=pid or access.get('project_id')
    current=grants(dbfile,access,data).get(project)
    if not current or tid is None or current['task_id']==tid:
        return current
    if data is not None and template_access.trusted(dbfile,access):
        return template_access.scopes(data).get((project,tid))
    return None


def validate_scope(inputs,targets,root=ws.ROOT,probe=ws.PROBE,*,single=False):
    require(type(inputs) is list and probe in inputs and 1<=len(inputs)<=8
            and type(targets) is dict and set(targets)==set(KEYS),'缺少签定的文件范围')
    for k in KEYS:
        lower=0 if single and k=='b' else 1
        require(type(targets[k]) is list and lower<=len(targets[k])<=4,'请指定可修改的文件，每组最多 4 个。')
    names=inputs+targets['a']+targets['b']
    for name in names:
        ws.source(name,root)
    require(len({n.casefold() for n in names})==len(names),'写入范围重叠或与共享输入冲突','conflict')
    return names


def matches(data,g):
    pid,tid=g['project_id'],g['task_id']
    return (any(p['id']==pid and ws.Path(p['root'])==ws.Path(g['root']) for p in data['projects'])
            and any((e['id'],e['project_id'],e['task_id'],e['kind'])==(g['event'],pid,tid,'permission')
                    for e in data['events']))


def options(server,data,pid=None):
    g=grant(server.db,server.access,pid,data)
    if not g or not matches(data,g):
        return None
    pid,tid=g['project_id'],g['task_id']
    if (not any((t['project_id'],t['id'],t['status'])==(pid,tid,'running') for t in data['tasks'])
            or any(f.get('development',{}).get('event')==g['event'] for f in data.get('flows',[]))):
        return None
    return {k:g[k] for k in ('task_id','project_id','targets','inputs','goal','event','rounds','root','probe')
            if k in g}


def files(db,uid,rid=''):
    result={}
    for path,sha,body in db.execute('SELECT path,sha256,content FROM code_artifacts '
                                   'WHERE workflow=? AND request_id=? ORDER BY path',(uid,rid)):
        require(sha==ws.digest(body),'候选文件摘要验证失败')
        result[path]=body
    return result


def grant_digest(g):
    keys=('task_id','project_id','targets','inputs','goal','event','rounds','root','probe','template_event','parallel')
    return ws.digest(store._json({k:g[k] for k in keys if k in g}).encode())


def authorized(server,f,data=None):
    if (f['development'].get('correction') or f.get('team')) and data is None:
        import orchestrator
        with jobs._transaction(server.db) as db:
            data=orchestrator.data_in(db)
    g=grant(server.db,server.access,f['project_id'],data,tid=f['task_id'])
    dev=f['development']
    correction=dev.get('correction',{})
    chained=bool(correction.get('previous_event'))
    team=f.get('team')
    turns=sum(len(n['jobs']) for n in f['nodes'].values())
    if team:
        adaptive.verify(f,data)
        if correction:
            adaptive.verify_directed(data,f)
    require(g and grant_digest(g)==dev['grant'] and g['targets']==(dev['pool'] if team else dev['targets'])
            and g.get('parallel')==dev.get('parallel') and g.get('template_event')==dev.get('template_event')
            and ws.root_of(f)==ws.project_root(g['root']) and g['task_id']==f['task_id']
            and g.get('probe',ws.PROBE)==dev.get('probe',ws.PROBE)
            and dev['rounds']==g['rounds']+int(bool(correction))+int(chained)
            and dev['used_rounds']<=dev['rounds']
            and turns<=
                (adaptive.approved_turns(f) if team else 4+3*g['rounds']+2*(int(bool(correction))+int(chained))),
            '开发授权或批准的轮次已变化，停止新派发')
    if dev.get('correction') and not team:
        validate_correction(data,f)
    if not team and f.get('autonomy'):
        require(turns<=adaptive.approved_turns(f),
                '超出本次自动执行确认的回合数量。')


def validate_correction(data,f):
    """Only a separately recorded local permission may reopen one rejected branch.

    Neither the browser nor the reusable template can issue this permission.
    All original request IDs remain part of the immutable authorization.
    """
    d=f['development']
    ext=d['correction']
    k=ext['branch']
    references=([ext['previous_event']] if 'previous_event' in ext else [])+[ext['event']]
    require(k in KEYS and d.get('template_event') and d['rounds']==1+len(references)
            and d['used_rounds'] in (d['rounds']-1,d['rounds']),'定向追加次数或范围与登记不符')
    expected=None
    previous=None
    for index,ref in enumerate(references):
        event=next((e for e in data['events'] if e['id']==ref and e['kind']=='permission'
                    and e['project_id']==f['project_id'] and e['task_id']==f['task_id']),None)
        require(event and ref>(previous or d['event']),'未找到本组定向追加授权')
        v=event['evidence']
        require(v['type']=='local.development.correct-once.v1' and v['workflow']==f['id']
                and v['original_grant']==d['grant'] and v['source_event']==d['event']
                and v['branch']==k and v['files']==d['targets'][k] and v['models']==[WORKER,PLANNER]
                and v['effort']=='high' and v['extra_turns']==2 and v.get('previous_event')==previous,
                '定向修订与原始任务或授权不符')
        original=v['requests']
        if not index:
            # Older first corrections had a seven-turn ceiling. A larger one must be explicit
            # and may add only the named writer and reviewer to the sealed request set.
            total=sum(map(len,original.values()))
            require(total<=7 and total+2<=v.get('max_project_turns',7)<=9 and
                    (total+2<=7 or v['max_project_turns']==total+2),
                    '定向修订缺少与原回合清单对应的上限')
        require(set(original)==set(f['nodes']) and (expected is None or original==expected)
                and any(r['sha256']==v['reviewed_sha256'] and r['job']==original['review'][-1]
                    and all(r['pair'][b]==original[b][-1] for b in KEYS) for r in d['reviews']),
                '定向追加授权未绑定已验收的原版本')
        if index:
            require(v.get('max_project_turns')==9 and v.get('max_pair_turns')==15
                    and sum(map(len,original.values()))==7,'未批准本次额外回合')
        previous=ref
        expected=deepcopy(original)
        if d['used_rounds']>=index+2:
            for key in (k,'review'):
                expected[key].append(f"wf-{f['id']}-{key}-{len(original[key])+1}")
    require({key:n['jobs'] for key,n in f['nodes'].items()}==expected,
            '追加范围只允许指定分支和一次独立重验')


def conflicts(f,*,after=False):
    dev=f['development']
    expected=dict(dev['base'])
    if after:
        expected.update({item['path']:item['after'] for batch in dev['changes'].values() for item in batch})
    return [p for p,sha in expected.items() if ws.digest(ws.read(ws.source(p,ws.root_of(f)),optional=True))!=sha]


def latest(f,k):
    return f['nodes'][k]['jobs'][-1]


def baseline(db,f):
    contents=files(db,f['id'])
    require({p:ws.digest(raw) for p,raw in contents.items()}==f['development']['base'],
            '起始版本不完整')
    return {k:v for k,v in contents.items() if v is not None}


def proposal(db,f):
    """Rebuild the joint version strictly from sealed, disjoint contributions."""
    merged=baseline(db,f)
    dev=f['development']
    seen=set()
    for key in adaptive.workers(f):
        values=files(db,f['id'],latest(f,key))
        entries=dev['changes'].get(key)
        require(values and entries and len(values)==len(entries),'缺少已封存的开发成果')
        for item in entries:
            name=item['path']
            require(name in dev['targets'][key] and name in values and name.casefold() not in seen
                    and ws.digest(values[name])==item['after'] and ws.digest(merged.get(name))==item['before'],
                    '候选内容冲突或版本变化','conflict')
            seen.add(name.casefold())
            merged[name]=values[name]
    return merged


def fingerprint(contents):
    return ws.digest(store._json({p:ws.digest(raw) for p,raw in contents.items()}).encode())


def ensure_job(j,writer,model=None):
    r=j['receipts']
    sandbox=r.get('sandbox',{})
    thread=r.get('thread',{})
    require(j['model']==(model or (WORKER if writer else PLANNER)) and j['model'] in adaptive.MODELS
            and r.get('finished',{}).get('process_closed')
            and thread.get('workspace')==j['request_id'] and thread.get('network') is False
            and thread.get('reviewer')=='user' and thread.get('provider')=='openai'
            and sandbox.get('engine')=='MXC','缺少隔离或进程退出证据')
    if writer:
        require(sandbox.get('workspace')==j['request_id'] and sandbox.get('own_write') and
                sandbox.get('peer_denied') and sandbox.get('main_denied') and sandbox.get('network') is False,
                '未获双向隔离回执')


def writer_result(j,f=None,k=None):
    ensure_job(j,True,f['nodes'][k]['model'] if f else None)
    received=f and j['request_id'] in f.get('team',{}).get('handoffs',{})
    report=contracts.parse(j,CONSUMER if received else OUTPUT,access='workspaceWrite')
    require(report['handoff']=='released' and report['status']=='ready' and
            all(report[k].strip() for k in ('finding','check','change')),report['finding'] or '缺少开发或停写回执')
    return report


def bytes_check(raw,path):
    if path.endswith('.py'):
        try:
            compile(raw,path,'exec',dont_inherit=True)
        except (ValueError,SyntaxError):
            require(False,'Python 语法核对未通过 · '+path)


def review_artifacts(db,f,j):
    """Verify durable evidence, also after temporary copies have been removed."""
    ensure_job(j,False,f['nodes']['review']['model'])
    require(j['request_id']==latest(f,'review'),'验收线程与核对版本不符')
    candidate=proposal(db,f)
    require(fingerprint(candidate)==f['development']['reviewed_sha256'],'复验版本已变化')
    verdict=contracts.review(j,{p:body.decode('utf-8-sig').splitlines() for p,body in candidate.items()},adaptive.workers(f))
    for k in adaptive.workers(f):
        if verdict[k]['verdict']=='pass':
            require(verdict[k]['file'] in {e['path'] for e in f['development']['changes'][k]},
                    '验收依据未指向本支交付文件')
    return verdict
