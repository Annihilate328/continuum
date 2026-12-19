"""Project configuration is reusable. Only a fresh review of a specific task can issue a scope."""
import secrets
import time
from pathlib import Path

import jobs
import store
import workspaces as ws
from oversight import require, MAX_PARALLEL

CONFIG='local.project.templates.v1'
ISSUE='local.development.once.v1'
ACTIONS=('template.save','template.remove','template.preview')
MODELS=('gpt-6.3-astra','gpt-6.2-sol')
EXPIRY=300


def trusted(dbfile,access):
    return bool(access and dbfile.resolve()==ws.ROOT/'records/live/control.db' and
                Path(access.get('root',''))==ws.ROOT)


def policies(data):
    """Project enrolment is out of band. No browser action can create an enrolment."""
    result={}
    for e in data['events']:
        v=e['evidence']
        if e['kind']!='permission' or e['task_id'] is not None or not isinstance(v,dict) or v.get('type')!=CONFIG:
            continue
        pid=e['project_id']
        result.pop(pid,None)
        if v.get('disabled'):
            continue
        try:
            p=next(p for p in data['projects'] if p['id']==pid)
            root=ws.project_root(v['root'])
            probe=v['probe']
            if (root==Path(p['root']) and probe.startswith(v['prefix']) and
                    v['prefix']==('desktop/live/' if root==ws.ROOT else probe.split('/')[0]+'/') and
                    (v['planner'],v['writer'])==MODELS and v['effort']=='high'
                    and type(v['rounds']) is int and 0<=v['rounds']<=2
                    and type(v['max_slots']) is int and 1<=v['max_slots']<=MAX_PARALLEL):
                ws.source(probe,root)
                result[pid]=dict(v,event=e['id'])
        except (StopIteration,KeyError,OSError,TypeError,AttributeError,ValueError,store.StoreError):
            continue
    return result


def template(data,pid):
    e=next((e for e in reversed(data['events']) if e['project_id']==pid and e['task_id'] is None
            and e['kind'] in ('template.save','template.remove')),None)
    return dict(revision=e['id'] if e else 0,
                value=e['evidence'] if e and e['kind']=='template.save' else None)


def check_template(t,policy):
    import development
    require(type(t) is dict and set(t)=={'inputs','targets','rounds','parallel'},
            '配置字段不完整','invalid')
    require(type(t['rounds']) is int and 0<=t['rounds']<=policy['rounds'] and
            type(t['parallel']) is int and 1<=t['parallel']<=policy['max_slots'],
            '修订或执行位超出项目范围','invalid')
    root=ws.project_root(policy['root'])
    paths=development.validate_scope(t['inputs'],t['targets'],root,policy['probe'],single=root==ws.ROOT)
    require(all(p.startswith(policy['prefix']) for p in paths),'文件不在允许的项目路径内')
    return paths


def baselines(t,policy):
    root=ws.project_root(policy['root'])
    return {p:ws.digest(ws.read(ws.source(p,root),optional=p not in t['inputs']))
            for p in check_template(t,policy)}


def scopes(data,enabled=None):
    """Active grants are immutable and expire with the original task. Reopening cannot revive one."""
    enabled=policies(data) if enabled is None else enabled
    out={}
    live={(t['project_id'],t['id']) for t in data['tasks'] if t['status'] in ('running','paused','blocked')}
    for e in data['events']:
        pid=e['project_id']
        if pid not in enabled:
            continue
        if e['kind']=='task.transition' and e.get('status') in ('cancelled','completed'):
            out.pop((pid,e['task_id']),None)
            continue
        v=e['evidence']
        if (e['kind']!='permission' or (pid,e['task_id']) not in live or type(v) is not dict or
                v.get('type')!=ISSUE or v.get('enrolment')!=enabled[pid]['event']):
            continue
        value=v['scope']
        require(value['project_id']==pid and value['task_id']==e['task_id'] and
                value['root']==enabled[pid]['root'] and value['probe']==enabled[pid]['probe'],
                '授权与项目登记不匹配')
        key=(pid,e['task_id'])
        require(key not in out,'同一任务出现重复的单次授权')
        out[key]=dict(value,event=e['id'])
    return out


def active(data,enabled=None):
    """Project-level compatibility view. Execution always looks up the exact task."""
    out={}
    for (project,_),item in scopes(data,enabled).items():
        out.setdefault(project,item)
    return out


def output_names(scope):
    return [path for key in ('a','b') for path in scope['targets'][key]]


def selected(config,team):
    """A click can narrow a template, never edit it or add a path."""
    if not team or 'files' not in team:
        return config
    value=config['value']
    names=team['files']
    require(value and [p for p in output_names(value) if p in names]==names,
            '本次文件与模板不一致，请重新选择。','conflict')
    targets={k:[name for name in value['targets'][k] if name in names] for k in ('a','b')}
    if not targets['a']:
        targets={'a':targets['b'],'b':[]}
    return dict(config,value=dict(value,targets=targets))


def compatible(data,pid,scope,*,adaptive):
    """Multiple grants require the same live template and separate task-bound clicks."""
    existing=[g for (p,_),g in scopes(data).items() if p==pid]
    pending=[f for f in data.get('flows',[]) if f['project_id']==pid and
             f['phase'] not in ('accepted','stopped') and f.get('development')]
    if not existing and not pending:
        return
    require(adaptive and len(existing)==len(pending)==1 and pending[0].get('team')
            and existing[0]['task_id']==pending[0]['task_id']
            and existing[0]['event']==pending[0]['development']['event']
            and existing[0]['template_event']==scope['template_event'],
            '同项目最多两项独立的自适应任务。请先查看已有任务。','conflict')
    other=existing[0]
    writes={p.casefold() for p in output_names(scope)}
    held={p.casefold() for p in output_names(other)}
    require(not (writes & (held | {p.casefold() for p in other['inputs']}) or
                 held & {p.casefold() for p in scope['inputs']}),
            '文件与任务 '+other['task_id']+' 的范围冲突，须选择未占用的文件。','conflict')


def database_grants(dbfile,access):
    if not trusted(dbfile,access) or not dbfile.is_file():
        return {}
    with jobs._transaction(dbfile) as db:
        if not store._schema(db):
            return {}
        return active(store.read(db))


def project(server,data):
    if not trusted(server.db,server.access):
        return []
    enabled=policies(data)
    current=scopes(data,enabled)
    result=[]
    for pid,p in enabled.items():
        t=template(data,pid)
        claims=[dict(task_id=g['task_id'],event=g['event'],files=output_names(g),
                     adaptive=any(f['project_id']==pid and f['task_id']==g['task_id'] and f.get('team')
                                  and f['phase'] not in ('accepted','stopped') for f in data.get('flows',[])))
                for (project,_),g in current.items() if project==pid]
        grant=claims[0] if claims else None
        result.append(dict(project_id=pid,policy=p,claims=claims,**t,
             bound=grant['task_id'] if grant else None,scope_event=grant['event'] if grant else None))
    return result


def preview(data,cmd,p,template_info,*,confirming=False,adaptive=False):
    import orchestrator
    pid=cmd['project_id']
    tid=store._text(cmd,'task_id')
    task=next((t for t in data['tasks'] if t['project_id']==pid and t['id']==tid),None)
    goal=store._text(cmd,'goal')
    require(type(cmd['expected_version']) is int and len(goal)<=1200,'任务版本或目标无效')
    new = 'title' in cmd
    if new:
        title=store._text(cmd,'title')
        require(cmd['expected_version']==0 and len(title)<=80 and tid==cmd['task_id'] and
                title==cmd['title'] and len(tid)<=80,'新任务编号或标题无效','invalid')
        if confirming:
            # The task has just been inserted in this same launch transaction.
            require(task and task['version']==2 and task['title']==title and task['status']=='running',
                    '确认的任务和实际创建的任务不一致','conflict')
        else:
            require(not task,'任务编号已存在，请选择空闲任务或更换编号','conflict')
        require(any(v['id']==pid and v['status']=='active' for v in data['projects']),'项目未启用')
    else:
        require(task and task['status']=='running' and task['version']==cmd['expected_version'],
                '任务版本或状态有变化')
    require(not orchestrator.owner(data,pid,tid),'这项任务已有协作，请先核对。')
    require(not any(f['project_id']==pid and f['task_id']==tid and 'development' in f for f in data['flows']),
            '此任务已经发起过隔离开发，请使用原协作或新建任务')
    value=template_info['value']
    require(value,'请先保存项目配置')
    scope=dict(project_id=pid,task_id=tid,goal=goal,root=p['root'],probe=p['probe'],
               template_event=template_info['revision'],**value)
    compatible(data,pid,scope,adaptive=adaptive)
    files=baselines(value,p)
    return dict(type=ISSUE,scope=scope,enrolment=p['event'],baselines=files,
                expected_version=cmd['expected_version'],models=list(MODELS),effort='high',
                **({'title':title} if new else {}))


def configure(server,cmd):
    import orchestrator
    require(trusted(server.db,server.access),'未启用本机项目配置')
    pid=store._text(cmd,'project_id')
    action=store._text(cmd,'action')
    require(action in ACTIONS and type(cmd.get('revision')) is int,'未知配置决定','invalid')
    keys={'project_id','action','revision','request_id'}
    if action=='template.save':
        keys.add('value')
    if action=='template.preview':
        keys.update(('task_id','expected_version','goal'))
        if 'title' in cmd:
            keys.add('title')
    require(set(cmd)==keys and len(store._text(cmd,'request_id'))<=100,'配置请求字段不符','invalid')
    with server.gate,jobs._transaction(server.db,write=action!='template.preview') as db:
        data=orchestrator.data_in(db)
        policy=policies(data).get(pid)
        require(policy,'该项目没有模板配置权限')
        t=template(data,pid)
        if action=='template.preview':
            require(t['revision']==cmd['revision'],'配置版本已变化，请刷新','conflict')
            view=preview(data,cmd,policy,t)
            require(view['scope']['targets']['b'],'当前只配置了一组文件，请从首页使用自适应分工。')
            now=time.monotonic()
            server.tickets={k:v for k,v in server.tickets.items() if v[0]>now}
            require(len(server.tickets)<64,'待确认的范围过多，请稍后重新核对')
            ticket=secrets.token_urlsafe(32)
            server.tickets[ticket]=(now+EXPIRY,view)
            return dict(view,ticket=ticket,ttl=EXPIRY)
        def validate(_):
            require(t['revision']==cmd['revision'],'配置版本已变化，请刷新','conflict')
            require(not active(data).get(pid),'已发起的范围不允许改动，请先完成或取消任务')
            if action=='template.save':
                baselines(cmd['value'],policy)
            else:
                require(t['value'],'没有待移除的配置')
        return store.apply_in(db,dict(action='event.record',kind=action,project_id=pid,task_id=None,
             source='控制台 · 项目配置',request_id=cmd['request_id'],evidence=cmd.get('value',{'removed':True})),
             validate=validate)['event']


def confirm(db,server,cmd,data):
    """Consume an opaque single-use nonce, compare all files, then bind inside the workflow transaction."""
    require(trusted(server.db,server.access),'本机未授权')
    ticket=cmd['ticket']
    require(isinstance(ticket,str) and len(ticket)<=100,'请重新预览范围','invalid')
    automatic=cmd.get('automatic') is True
    decision=(server.goal_tickets if automatic else server.tickets).pop(ticket,None)
    require(decision and decision[0]>time.monotonic(),'预览已失效，请重新确认','conflict')
    pid=cmd['project_id']
    p=policies(data).get(pid)
    require(p,'请核对当前项目授权。')
    team=cmd.get('team') if automatic else None
    config=selected(template(data,pid),team)
    current=preview(data,cmd,p,config,confirming=True,adaptive=bool(team))
    source='本机控制台 · 逐次确认'
    if automatic:
        import goals
        goals.bind(server,cmd,p,config,current,data)
        source=goals.CHOICE
    else:
        require(current['scope']['targets']['b'],'当前只配置了一组文件，请从首页使用自适应分工。')
    require(decision[1]==current and cmd['files']==current['scope']['inputs'] and cmd['confirm_plan'] is True,
            '配置、目标或文件已变化，请重新核对','conflict')
    issued=store.apply_in(db,dict(action='event.record',kind='permission',project_id=pid,task_id=cmd['task_id'],
              source=source,evidence=current))['event']
    return dict(current['scope'],event=issued['id']),current['baselines']
