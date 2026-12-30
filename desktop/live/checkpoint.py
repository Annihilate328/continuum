"""Read historical continuation evidence without resuming work or changing permissions."""
import native_team
import oversight
import restart_guard

SOURCE='Continuum · 安全续跑'
SAVED='flow.checkpoint'
RESUMED='flow.continued'
HELD='flow.continuation_held'


def enabled(f):
    return f.get('autonomy',{}).get('policy',{}).get('team',{}).get('continuation') is True


def last(data,f):
    return next((e for e in reversed(data['events']) if e['kind'] in (SAVED,RESUMED,HELD)
                 and e['source']==SOURCE and e['project_id']==f['project_id'] and e['task_id']==f['task_id']
                 and isinstance(e['evidence'],dict) and e['evidence'].get('workflow')==f['id']),None)


def work(f,runs,queue):
    ids={r for n in f['nodes'].values() for r in n['jobs']}
    done=[j for j in runs if j['request_id'] in ids]
    waiting=[q for q in queue if q['workflow']==f['id'] and q['state']=='waiting']
    return done,waiting


def global_readiness(data,runs,*,busy=False):
    """All projects, independent of the current view. This snapshot cannot enable dispatch."""
    import orchestrator as flow
    pending=sum(not row['reply'] for row in oversight.requests(data['events']))
    assignments = (a for task in data.get('tasks', ()) for a in task['assignments'])
    writing=bool(busy or data.get('host_actions') or any(row['state']=='held' for row in data['resources'])
                 or native_team.unsettled(data['events'], assignments))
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


def project(server,data,runs):
    """Read model only. Never capture, consume or activate a checkpoint here."""
    for f in data.get('flows',[]):
        if not enabled(f):
            continue
        uid=f['id']
        prior=last(data,f)
        snap=prior['evidence'] if prior and prior['kind']==SAVED else None
        completed,waiting=work(f,runs,data['queue'])
        current=bool(snap and uid in server.permits and f['revision']==snap.get('revision') and
                     not any(j['status'] in oversight.ACTIVE for j in completed) and
                     [r['request_id'] for r in waiting]==[r['request_id'] for r in snap['queue']])
        error=server.continuation_errors.get(uid)
        if not error and prior and prior['kind']==HELD and f.get('restart'):
            error=prior['evidence']['reason']
        f['continuation']=dict(standby=uid in server.standby,ready=current,
            checkpoint=prior['id'] if current else None,refusal=error or '',
            restored=len(f['autonomy'].get('continuations',[])))
