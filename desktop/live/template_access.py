"""Read template settings and validate the scope of existing grants."""
from pathlib import Path

import jobs
import store
import workspaces as ws
from oversight import require, MAX_PARALLEL

CONFIG='local.project.templates.v1'
ISSUE='local.development.once.v1'
MODELS=('gpt-6.3-astra','gpt-6.2-sol')


def trusted(dbfile,access):
    return bool(access and dbfile.resolve()==ws.DATA/'live/control.db' and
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
