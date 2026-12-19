"""Read-only advice from live admission rules and actual, timestamped queue rows."""
from collections import Counter

import jobs
from oversight import ACTIVE
import resource_pool


def inspect(server, data, runs):
    from wait_metrics import summarize
    projects = data['projects']
    queue = data.get('queue', [])
    metrics = summarize(queue)
    used = [job for job in runs if job['status'] in ACTIVE]
    busy = Counter(job['project_id'] for job in used)
    occupied = {job['request_id'] for job in used}
    flows = {f['id']: f for f in data.get('flows', [])}
    limits = {p['id']: p['policy']['parallel'] or data['capacity']['limit'] for p in projects}
    rows = {p['id']: dict(id=p['id'], busy=busy[p['id']], ready=[]) for p in projects}
    waiting = {q['seq']: q for q in queue if q['state'] == 'waiting'}
    candidates = []
    if waiting and server.access and len(used) < data['capacity']['limit']:
        candidates = resource_pool.candidates(server, data, runs, jobs._now())
    reserved = Counter()
    for item in candidates:
        entry = waiting[item['seq']]
        f = flows[entry['workflow']]
        pid = f['project_id']
        own = sum(rid in occupied for node in f['nodes'].values() for rid in node['jobs'])
        if own + reserved[f['id']] >= f.get('development', {}).get('parallel', 2):
            continue
        if busy[pid] + len(rows[pid]['ready']) >= limits[pid]:
            continue
        rows[pid]['ready'].append({'seq': entry['seq'], 'effective': item['effective']})
        reserved[f['id']] += 1
    return dict(pressure=list(rows.values()), metrics=metrics, waiting=len(waiting),
                first=candidates[0]['seq'] if candidates else None)
