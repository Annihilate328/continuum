"""Capacity snapshots are advisory. Admission and grants always use the current transaction."""
import dispatch_queue
import jobs
import resource_pool
from oversight import ACTIVE, require


def snapshot(data, runs, f):
    seats = resource_pool.capacity(data['events'])
    active = [j for j in runs if j['status'] in ACTIVE]
    # Raw ledger jobs are not yet decorated with UI flow IDs.
    members = {rid for node in f['nodes'].values() for rid in node['jobs']}
    own = sum(j['request_id'] in members for j in active)
    cap = min(f['development']['parallel'], seats['limit'])
    return dict(limit=seats['limit'], configured=f['development']['parallel'], occupied=len(active),
                available=max(0, min(seats['limit'] - len(active), cap - own)),
                waiting=sum(item['state'] == 'waiting' for item in data['queue']),
                revision=seats['revision'], checked=jobs._now())


def register(db, data, runs, f):
    import orchestrator
    value = snapshot(data, runs, f)
    receipt = orchestrator.event(db, f, f['task_id'], 'flow.workload', {'workflow': f['id'], 'at_start': value})
    f['team']['workload'] = dict(value, receipt=receipt['id'])


def verify(f, data):
    load = f['team'].get('workload')
    matches = [e for e in data['events'] if e['kind'] == 'flow.workload' and e['project_id'] == f['project_id']
               and e['task_id'] == f['task_id'] and e['evidence'].get('workflow') == f['id']]
    if load is None and not matches:
        return
    require(len(matches) == 1 and load == dict(matches[0]['evidence']['at_start'], receipt=matches[0]['id'])
            and load['configured'] == f['development']['parallel'], '分工负载记录不符，请核对原件')


def ready_order(db, f, keys, runs):
    if not keys or f['phase'] != 'working' or not (f.get('team') or {}).get('workload'):
        return keys
    import coordination
    import orchestrator
    waiting = dispatch_queue.read(db, waiting=True)
    existing = {row['request_id'] for row in waiting}
    fresh = [k for k in keys if orchestrator.latest(f['nodes'][k]) not in existing]
    if not fresh:
        return keys
    data = orchestrator.data_in(db)
    load = snapshot(data, runs, f)
    batch = coordination.rank(f['team']['rows'], fresh, load['available'])
    order = batch['order']
    require(sorted(order) == sorted(fresh) and batch['front'] == order[:load['available']],
            '待入队集合与实际就绪分支不一致')
    receipts = [orchestrator.latest(f['nodes'][k]) for k in order]
    orchestrator.event(db, f, f['task_id'], 'flow.ready_order',
                       dict(workflow=f['id'], load=load, requests=receipts, **batch))
    return [k for k in keys if k not in fresh] + order
