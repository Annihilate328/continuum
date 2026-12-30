"""Opt-in measurement of a single native task. Never run a model or ingest message bodies."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import sys

if __name__ == '__main__' and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import bridge
import jobs
import local_service
import native_context as context
import native_recovery as recovery
import native_team
import native_watch as watch
import store
import usage
from native_lineage import _ms
from oversight import require

KIND = 'dialogue.measurement'
SOURCE = '本机 · 原生计量'
_KEYS = ('input_tokens', 'cached_input_tokens', 'output_tokens', 'reasoning_output_tokens', 'total_tokens')


def _counts(raw):
    return usage.counters(dict(zip(usage.TOKENS, (raw[k] for k in _KEYS))))


def samples(stream, turns, expected):
    """Accept only a complete sequence of own turns. Replayed totals produce no extra usage."""
    total = dict.fromkeys(usage.TOKENS, 0)
    own = {item['id'] for item in turns}
    require(len(own) == len(turns) and own, '回合编号缺失或重复。')
    result = []
    for line in stream:
        header = context._HEADER.match(line)
        if not header:
            continue
        event = context._EVENT.match(line, header.end())
        require(header[1] != b'compacted', '压缩边界待核实。')
        if not event:
            continue
        require(len(line) <= 65536 and line.endswith(b'\n'), '事件不完整。')
        data = json.loads(line, object_pairs_hook=context._unique)
        body = data['payload']
        if event[1] in (b'task_started', b'turn_started'):
            n = len(result)
            if not n and body['turn_id'] not in own:
                continue
            require(n < len(turns) and turns[n]['id'] == body['turn_id'], '回合顺序不符。')
            t = turns[n]
            at = _ms(data['timestamp'])
            require(abs(at - t['startedAt']*1000) < 2000 and t['status'] in watch.ENDINGS
                    and type(t['durationMs']) is int and t['durationMs'] >= 0, '回合未结束或时间不明。')
            result.append(dict(turn=t['id'], start=at, end=at+t['durationMs'], status=t['status'],
                               events=0, tokens=dict.fromkeys(usage.TOKENS, 0)))
        elif result:
            require(event[1] == b'token_count', '压缩或回滚后不推算。')
            info = body['info']
            newer = _counts(info['total_token_usage'])
            if newer == total:
                continue
            delta = usage.counters(usage.difference(newer, total, usage.TOKENS))
            require(delta and delta['totalTokens'] and delta == _counts(info['last_token_usage']),
                    '累计、增量或归属不一致。')
            for key, value in delta.items():
                result[-1]['tokens'][key] += value
            result[-1]['events'] += 1
            total = newer
    require(len(result) == len(turns) and all(t['events'] for t in result)
            and total['totalTokens'] == expected, '缺少计量或与线程总量不符。')
    return result, total


def measure(client, host, thread):
    meta = host.execute('SELECT rollout_path,tokens_used,model,reasoning_effort,archived FROM threads WHERE id=?',
                        (thread,)).fetchone()
    require(meta and not meta[4], '对话已归档或不存在。')
    page = client.rpc('thread/turns/list', threadId=thread, itemsView='notLoaded',
                      sortDirection='asc', limit=100, _timeout=6)
    require(not page.get('nextCursor') and all(t['itemsView']=='notLoaded' and t['items']==[]
            and watch.uuid(t['id']) for t in page['data']), '回合列表不完整。')
    path, stat = context.meter._locate(thread, meta[0])
    require(stat.st_size <= 64*1024*1024, '计量文件过大。')
    with path.open('rb') as stream:
        turns, total = samples(stream, page['data'], meta[1])
        require(context._fingerprint(stat) == context._fingerprint(os.fstat(stream.fileno())), '采样期间有新变化。')
    route = None
    try:
        bill = usage.thread_usage(client.rpc('account/usage/read', threadId=thread, _timeout=5), thread)
        if usage.aligned(bill, total):
            route = usage.route_delta({'groups': []}, bill, total)
    except bridge.Blocked:
        pass
    return dict(thread=thread, turns=turns, session=meta[2], effort=meta[3], route=route)


def _latest(db, pid, task):
    row = db.execute('SELECT evidence FROM events WHERE project_id=? AND task_id=? AND kind=? AND source=? '
                     'ORDER BY id DESC LIMIT 1', (pid, task, KIND, SOURCE)).fetchone()
    return json.loads(row[0]) if row else {}


def proof(db, pid, tid, aid):
    """Only the last measured assignment of a thread with an unambiguous billing route."""
    for record in _latest(db, pid, tid).get('records', ()):
        if record['turns'][-1].get('assignment') == aid:
            return record.get('route')


def collect(path, pid, task, *, confirmed_owner=None):
    def ledger(db):
        team = native_team.read(db, pid, task, detailed=False)
        row = store._require(db, 'tasks', project_id=pid, id=task)
        active = db.execute("SELECT 1 FROM events WHERE project_id=? AND task_id=? AND kind='dialogue.native' "
                            "AND json_extract(evidence,'$.edition')=? AND source=?",
                            (pid,task,watch.ws.VERSION,native_team.SOURCE)).fetchone()
        require(active and (not confirmed_owner or row['status'] in ('completed','cancelled')), '请核对本版独立任务。')
        require(team and team['owner'] == (confirmed_owner or native_team.actor()[0]) and not native_team.relay_state(db,pid,task),
                '请由未交接的原主控核对。')
        return team, dict(row), bool(native_team.shared_owners(db, [team['owner']]))
    with jobs._transaction(path) as db:
        team, row, shared = ledger(db)
        prior = _latest(db, pid, task)
    if shared:
        return dict(records=[], missing=['主控涉及多个任务，无法分摊回合'], complete=False)
    binding = watch.project(path, pid)
    root, owner = binding[0], team['owner']
    closed = row['status'] in ('completed','cancelled')
    if closed and prior.get('complete') and prior.get('version') == row['version']:
        return prior
    start, end = _ms(row['created_at']), _ms(row['updated_at']) if closed else watch.millis()
    tree, clipped = watch.branches(watch.state_file(), owner, root, start, end)
    records, missing = [], []
    with closing(watch.state_reader(watch.state_file())) as host, closing(
            bridge.Channel(str(local_service.installed_codex()), watch.ws.ROOT)) as client:
        bridge.initialize(client)
        known = {tid: node for tid, *node in tree}
        roles, resolved = {}, {None: owner}
        members = {owner: []}
        for agent in team['agents']:
            tid = recovery.resolve(host, owner, agent['thread'], root)
            parent = resolved.get(agent.get('parent'))
            if (tid not in known or not parent or known[tid][0] != parent or agent.get('owner') != owner
                    or roles.setdefault(tid, agent['role']) != agent['role']):
                missing.append(agent['id'])
            else:
                resolved[agent['id']] = tid
                members.setdefault(tid, []).append(agent['id'])
        # branches() intentionally suppresses uncertain edges on screen. They preclude a full total.
        for parent in members:
            edges = host.execute('SELECT child_thread_id FROM thread_spawn_edges WHERE parent_thread_id=?',
                                 (parent,)).fetchall()
            if any(child not in known for child, in edges):
                clipped = True
        for tid, ids in members.items():
            try:
                item = measure(client, host, tid)
                turns = item['turns']
                if tid == owner:
                    require(turns[0]['start']-1000 <= start <= turns[0]['end']+1000
                            and turns[-1]['start'] <= end+1000, '主控存在任务外回合。')
                else:
                    require(len(turns) == len(ids) and turns[-1]['end'] <= end+1000, '分工与回合数量或边界不符。')
                    for turn, aid in zip(turns, ids):
                        turn['assignment'] = aid
                records.append(item)
            except (OSError, sqlite3.Error, ValueError, TypeError, KeyError, OverflowError, bridge.Blocked):
                missing.extend(ids or ['主控'])
        if clipped or known.keys() != members.keys() - {owner}:
            missing.append('下级归属不完整')
    result = dict(records=records, missing=missing, version=row['version'],
                  complete=bool(closed and records and not missing and not team['pending']))
    with jobs._transaction(path, write=True) as db:
        if known:
            recovery._exclusive(db, pid, task, owner, known)
        require(ledger(db) == (team,row,False) and _latest(db,pid,task) == prior
                and watch.project(path,pid) == binding, '计量时任务或项目发生变化。')
        if result != prior:
            store.apply_in(db, dict(action='event.record', project_id=pid, task_id=task,
                                    kind=KIND, source=SOURCE, evidence=result))
    return result


def timeline(intervals):
    """Count elapsed time once, regardless of how many agents ran concurrently."""
    events = sorted((t[edge], step) for t in intervals for edge, step in (('start',1), ('end',-1)))
    active = overlap = gap = 0
    previous = events[0][0] if events else 0
    for at, step in events:
        if active > 1:
            overlap += at-previous
        if not active:
            gap += at-previous
        active += step
        previous = at
    return overlap, gap


def project(row, initial, history, agents):
    """Use one latest receipt. Do not merge rows by model, title or approximate time."""
    plans = {}
    snapshot = {}
    for e in history:
        v = e['evidence']
        if e['kind'] == KIND and e['source'] == SOURCE and isinstance(v, dict):
            snapshot = v
        elif e['kind'] in ('task.correct','native.accepted','assignment.create','task.transition'):
            snapshot = {}
        if e['kind'] == 'dialogue.dispatch' and e['source'] == native_team.SOURCE and isinstance(v, dict):
            plans[v.get('assignment_id')] = v
    row['refusals'] = [p['reason'][:400] for p in plans.values() if not p.get('ready') and isinstance(p.get('reason'), str)]
    stats = row['analysis'] = dict(condition=initial.get('condition'), complete=False, coverage='missing',
        eligible=initial.get('edition') == '1.5' and not row['transfers'])
    if not snapshot.get('records'):
        return
    seen, threads, spans, links = set(), set(), {}, {}
    cost = lead = uncached = retry = 0
    owners = []
    for record in snapshot['records']:
        thread = record['thread']
        if not watch.uuid(thread) or thread in threads:
            return
        threads.add(thread)
        role = None
        for t in record['turns']:
            key = thread, t['turn']
            c = usage.counters(t.get('tokens'))
            if key in seen or not c or not watch.uuid(t['turn']) or not 0 <= t['start'] <= t['end']:
                return
            seen.add(key)
            cost += c['totalTokens']
            uncached += c['totalTokens']-c['cachedInputTokens']
            route = record.get('route') or {}
            if thread == row['owner']:
                lead += c['totalTokens']
                owners.append(t)
                row.update(ownerSessionModel=record['session'], ownerModel=route.get('model'))
                continue
            aid = t['assignment']
            if aid not in agents or aid in spans or (watch.uuid(agents[aid]['thread']) and agents[aid]['thread'] != thread):
                return
            a = agents[aid]
            if role and role != a.get('role'):
                return
            role = a.get('role')
            spans[aid] = t
            links[a['nodeKey']] = aid
            a.update(measurement=t, sessionModel=record['session'], sessionEffort=record['effort'],
                     model=route.get('model'), actualEffort=route.get('effort'))
            if a.get('retryOf'):
                retry += c['totalTokens']
    stats.update(coverage='partial', measured=len(seen))
    if not snapshot.get('complete') or not owners or agents.keys() != spans.keys() or not cost:
        return
    # Dependencies are validated against earlier accepted rounds by operations._relations.
    chains = {}
    for aid, t in sorted(spans.items(), key=lambda pair:pair[1]['start']):
        a = agents[aid]
        parents = [links[k] for k in a['edges'] + ([a['retryOf']] if a['retryOf'] else [])]
        if any(k not in chains or spans[k]['end'] > t['start'] for k in parents):
            return
        length, chain = max((chains[k] for k in parents), default=(0, []))
        chains[aid] = length+t['end']-t['start'], chain+[aid]
    overlap, gap = timeline(spans.values())
    first = min(t['start'] for t in owners)
    last = max(t['end'] for t in owners)
    if any(t['start'] < first or t['end'] > last for t in spans.values()):
        return
    nested = any(a.get('parentKey') or a.get('inferred') for a in agents.values())
    mode = ('direct' if not agents else 'other' if nested else 'reuse' if len(threads)-1 < len(agents) else
            'parallel' if overlap else 'independent' if any(a.get('check') for a in agents.values()) else 'other')
    stats.update(complete=True, coverage='complete', mode=mode, seconds=(last-first)/1000, lead=lead,
                 leadTurns=len(owners), total=cost, uncached=uncached, overlap=overlap, gap=gap,
                 retryCost=retry, slowest=max(spans, key=lambda k:spans[k]['end']-spans[k]['start'], default=None),
                 chain=max((v for v in chains.values() if len(v[1])>1), default=(0, []))[1],
                 passed=row['status']=='completed', retries=(row['acceptance'] or {}).get('retries',0))


if __name__ == '__main__':
    import argparse
    import dialogue
    import local_folder
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument('--project', required=True)
    parser.add_argument('--task', required=True)
    args = parser.parse_args()
    try:
        require(dialogue.ledger_exists(), '没有登记。')
        with jobs._transaction(dialogue.DB) as db:
            project = dialogue.local_project(db, Path(local_folder.folder(args.project)))
            require(project, '项目未登记。')
        print(json.dumps(collect(dialogue.DB, project['id'], args.task), ensure_ascii=False))
    except (ValueError, sqlite3.Error, OSError, bridge.Blocked):
        sys.exit('无法核实项目、主控或宿主计量。未确认的用量保持未知。')
