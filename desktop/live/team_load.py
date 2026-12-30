"""Read-only checks of saved planner and workload receipts."""
from oversight import require


def verify(f, data):
    plan=f['team'].get('planner_load')
    updates=[e for e in data['events'] if e['kind']=='flow.planner_load' and
             e['project_id']==f['project_id'] and e['task_id']==f['task_id']
             and e['evidence'].get('workflow')==f['id']]
    if plan or updates:
        require(updates and plan==dict(updates[-1]['evidence']['at_planning'],receipt=updates[-1]['id'])
                and updates[-1]['evidence']['request']==f['nodes']['plan']['jobs'][-1]
                and plan['configured']==f['development']['parallel'],'规划前的执行位记录不符。')
    load = f['team'].get('workload')
    matches = [e for e in data['events'] if e['kind'] == 'flow.workload' and e['project_id'] == f['project_id']
               and e['task_id'] == f['task_id'] and e['evidence'].get('workflow') == f['id']]
    if load is None and not matches:
        return
    require(len(matches) == 1 and load == dict(matches[0]['evidence']['at_start'], receipt=matches[0]['id'])
            and load['configured'] == f['development']['parallel'], '分工负载记录不符，请核对原件')


def project(f):
    """An independent cross-check of a saved proposal. Display only, never grants a seat."""
    import coordination
    import team_rules
    import team_pacing
    team=f.get('team') or {}
    rows=team.get('rows') or team.get('proposed')
    capacity=team.get('planner_load') or team.get('workload')
    if not rows or not capacity:
        return
    try:
        slots=capacity['available']
        waves=team_rules.levels(rows)
        order=coordination.rank(rows, waves[0], slots)
        value=team_pacing.describe(rows,slots)
        files={path for r in rows for path in r['files']}
        pool={path for group in f['development']['pool'].values() for path in group}
        if (files!=pool or len(files)!=sum(len(r['files']) for r in rows)
                or value!=dict(waves=waves,depth=len(waves),impact=order['unlock'],
                     front=order['front'], waiting=order['order'][slots:],files=len(files))):
            raise ValueError
        f['pacing']=dict(**value,available=slots,receipt=capacity['receipt'])
    except (KeyError, TypeError, ValueError, IndexError, RecursionError):
        f['pacing']=dict(unverified=True)
