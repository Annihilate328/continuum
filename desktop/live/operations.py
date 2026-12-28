"""Read-only task projections from the in-memory console snapshot.

Only explicit display fields are returned. No filesystem, host or dispatch access.
"""
from collections import Counter, defaultdict
from datetime import datetime, timezone
import re

import creation_contract
import native_team
import oversight


def _time(value):
    try:
        dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return dt.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z') if dt.tzinfo else None
    except (AttributeError, ValueError, TypeError, OverflowError):
        return None


def _text(value, fallback='', limit=100):
    # Titles are display data. Drop control characters, links and credential-like strings.
    if not isinstance(value, str):
        return fallback
    value = ' '.join(value.split())
    value = re.sub(r'\b(?:https?://|codex://)\S+|\b(?:sk-|Bearer\s+)\S+|\b[0-9a-fA-F]{40,}\b',
                   '[已隐藏]', value, flags=re.I)
    value = ''.join(c for c in value if c.isprintable())
    return value[:limit] or fallback


def _number(value):
    return value if type(value) is int and 0 <= value < 2**63 else None


def _identity(value):
    if isinstance(value, str) and re.fullmatch(
            r'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}|/root(?:/[a-zA-Z0-9_]+)+', value):
        return value
    return None


def _model(value):
    if (isinstance(value, str) and re.fullmatch(r'[a-zA-Z][a-zA-Z0-9._-]{0,79}', value)
            and not value.lower().startswith('sk-') and not re.fullmatch('[a-fA-F0-9]{40,}', value)):
        return value
    return None


def _proof(job):
    receipt = (job.get('receipts') or {}).get('thread')
    return _model(receipt.get('model')) if isinstance(receipt, dict) else None


def _collaboration(history, tid, owner, has_flow):
    """Only use a host receipt for the current owner of this root task."""
    kind = '工作流' if has_flow else '任务协作'
    profile = model = None
    file_roles = {}
    for event in history:
        body = event.get('evidence')
        if event.get('task_id') != tid or not isinstance(body, dict):
            continue
        if event.get('source') == native_team.SOURCE and event['kind'] in ('dialogue.native', 'dialogue.extend'):
            kind = '原生协作'
            plan = body.get('plan') if event['kind'] == 'dialogue.native' else body
            key = plan.get('profile') if isinstance(plan, dict) else None
            if isinstance(key, str) and key in native_team.PROFILES:
                profile = native_team.PROFILES[key][0]
        if event.get('source') != '原对话 · 文件协作':
            continue
        if event['kind'] == 'creation.start' and isinstance(body.get('uid'), str):
            for role in (*creation_contract.ROLES, 'audit'):
                file_roles[creation_contract.role_id(body['uid'], role)] = role
        if event['kind'] in ('creation.start', 'dialogue.opened', 'dialogue.accepted'):
            kind = '文件协作'
            host = body.get('host')
            if owner and body.get('owner') == owner and isinstance(host, dict):
                model = _model(host.get('model'))
    return kind, profile, model, file_roles


def _reason(body):
    # Never return receipt bodies, prompts, paths or transfer credentials.
    value = ' '.join(str(body.get(k) or '') for k in ('reason', 'action', 'detail', 'trigger')).lower()
    for needles, label in (
        (('quota', 'limitexceeded', '额度', '配额', 'budget'), '额度限制'),
        (('context', '上下文', 'threshold', 'compaction', 'limit', 'handoff', 'stage'), '上下文交接'),
        (('approval', '审批', 'confirm', '确认'), '审批确认'),
        (('fail', '失败', 'error'), '执行失败'),
        (('manual', '手动'), '手动交接'),
    ):
        if any(n in value for n in needles):
            return label
    return '交接记录'


def _signal(value):
    """Classify only explicit operational signals, never return their raw text."""
    s = str(value or '').lower()
    for words, kind, title, detail in (
        (('permission', '权限', '未授权', 'forbidden', 'denied'), 'permission', '权限受限', '核对本次操作授权'),
        (('quota', 'budget', 'limitexceeded', '额度', '配额', '使用上限', 'limit'), 'quota', '额度受限', '核对额度与可用预算'),
        (('approval', 'confirm', '审批', '确认'), 'approval', '审批待核对', '核对原审批回执'),
        (('changed', 'transfer', 'handoff', '交接', '换聊'), 'transfer', '交接受阻', '交接条件已变化，请核对接管状态'),
    ):
        if any(word in s for word in words):
            return kind, title, detail
    return None


def _transfer(history, root):
    owner = None
    transfers = []
    contexts = {}
    for e in history:
        k, b = e['kind'], e.get('evidence')
        if not isinstance(b, dict):
            continue
        tid = e.get('task_id')
        if k == 'dialogue.context' and e.get('source') in (native_team.SOURCE, '原对话 · 文件协作'):
            contexts[tid] = b
            continue
        native = k.startswith('native.') and e.get('source') == native_team.SOURCE
        if k == 'dialogue.native' and e.get('source') == native_team.SOURCE:
            if tid == root:
                owner = b.get('owner') or owner
        elif (k == 'creation.start' and e.get('source') == '原对话 · 文件协作'
              and tid == root and owner is None and not transfers):
            owner = b.get('owner') or owner
        elif k == 'dialogue.opened' and e.get('source') == '原对话 · 文件协作' and not b.get('predecessor'):
            if tid == root:
                owner = b.get('owner') or owner
        elif (native and k in ('native.frozen', 'native.accepted', 'native.released')
              or e.get('source') == '原对话 · 文件协作'
              and k in ('dialogue.frozen', 'dialogue.accepted', 'dialogue.transferred')):
            stage = k.split('.')[1]
            if stage == 'frozen':
                source, target = b.get('owner'), b.get('target')
                if tid == root:
                    owner = None
            elif stage == 'transferred':
                source, target = b.get('owner'), b.get('target')
                if tid == root:
                    owner = target or owner
            elif stage == 'released':
                # Native release cancels an unaccepted freeze. Its owner is
                # the original controller, restored by native_team.controller.
                source = target = b.get('owner')
                if tid == root:
                    owner = target
            else:
                source = b.get('source') or b.get('predecessor')
                target = b.get('owner') or b.get('target')
                if tid == root:
                    owner = target or owner
            context = contexts.get(tid, {})
            if context.get('owner') not in (None, source, target):
                context = {}
            reading = b if _percent(b) is not None else context
            transfers.append(dict(stage=stage, at=_time(e.get('recorded_at')),
                                  task=tid, source=_identity(source), target=_identity(target),
                                  reason=_reason(dict(context, **b)),
                                  trigger={'PostToolUse':'Hook 检查', 'stage':'阶段检查'}.get(
                                      b.get('trigger') or context.get('trigger')),
                                  remaining=(0 if k.startswith('dialogue.') else
                                             _number(b.get('remaining', context.get('remaining')))),
                                  percent=_percent(reading)))
    return owner, transfers


def _percent(body):
    used, window = _number(body.get('used')), _number(body.get('window'))
    if used is not None and window and used <= window:
        return round(100 * used / window, 1)
    return None


def _file_state(history):
    start = next((e for e in reversed(history) if e.get('kind') == 'creation.start'), None)
    if not start or not isinstance(start.get('evidence'), dict):
        return None
    uid = start['evidence'].get('uid')
    if not uid:
        return None
    blocked = False
    for e in history:
        b = e.get('evidence')
        if not isinstance(b, dict) or b.get('uid') != uid:
            continue
        if e['kind'] in ('creation.stop', 'creation.partial', 'creation.reject'):
            blocked = True
        elif e['kind'] in ('creation.continued', 'creation.saved', 'creation.superseded'):
            blocked = False
    return 'blocked' if blocked else None


def rows(data, runs, pid, *, file_status=None):
    """Return root task rows for exactly pid; input objects are never modified."""
    if not pid:
        return []
    tasks = [t for t in data.get('tasks', ()) if t.get('project_id') == pid]
    flows = [f for f in data.get('flows', ()) if f.get('project_id') == pid]
    events = sorted((e for e in data.get('events', ()) if e.get('project_id') == pid),
                    key=lambda e: e.get('id', 0))
    jobs = [j for j in runs if j.get('project_id') == pid]
    queue = [q for q in data.get('queue', ()) if q.get('project_id') == pid]
    parents, nodes, labels = {}, {}, {}
    for flow in flows:
        root = flow['task_id']
        for key, node in flow.get('nodes', {}).items():
            tid = node['task_id']
            if tid != root:
                parents[tid] = root
            nodes[(root, key)] = node
            for rid in node.get('jobs', ()):
                labels[rid] = node.get('title')
    def rootof(tid):
        seen = set()
        while tid in parents and tid not in seen:
            seen.add(tid)
            tid = parents[tid]
        return tid
    by_task, histories, by_queue, members = (defaultdict(list) for _ in range(4))
    for t in tasks:
        members[rootof(t['id'])].append(t)
    for j in jobs:
        by_task[rootof(j['task_id'])].append(j)
    for e in events:
        histories[rootof(e.get('task_id'))].append(e)
    for q in queue:
        by_queue[rootof(q.get('task_id'))].append(q)
    # A duplicated host turn is ambiguous even when recorded under different tasks.
    requests = Counter(j.get('request_id') for j in jobs if j.get('request_id'))
    canonical = {}
    measurements = defaultdict(set)
    attribution = defaultdict(set)
    for j in jobs:
        rid, turn = j.get('request_id'), j.get('turn_id')
        if turn:
            attribution[(j.get('thread_id'), turn)].add(rootof(j.get('task_id')))
            measurements[(j.get('thread_id'), turn)].add(
                tuple(j.get(k) for k in ('used', 'input_tokens', 'output_tokens', 'cached')))
        if rid and requests[rid] == 1:
            key = ('turn', j.get('thread_id'), turn) if turn else ('request', rid)
            canonical.setdefault(key, j)
    display_events = oversight._DisplayEvents(events)
    approvals = defaultdict(list)
    for request in oversight.requests(display_events):
        approvals[rootof(request.get('task_id'))].append(request)
    project_cap = _number(oversight.policy(display_events, pid).get('cap'))
    cap_row = max((t for t in tasks if rootof(t['id']) == t['id']),
                  key=lambda t: _time(t.get('updated_at')) or '', default={}).get('id')
    result = []
    for t in tasks:
        tid = t['id']
        if rootof(tid) != tid:
            continue
        history, work = histories[tid], by_task[tid]
        owner, transfers = _transfer(history, tid)
        group_flows = [f for f in flows if rootof(f['task_id']) == tid]
        collaboration, profile, owner_model, file_roles = _collaboration(history, tid, owner, bool(group_flows))
        agents = []
        for member in members[tid]:
            assignments = member.get('assignments', ())
            local_history = [e for e in history if e.get('task_id') == member['id']]
            team = native_team.state(local_history, assignments)
            roles = {a['id']: a['role'] for a in team['agents']} if team else {}
            thread_counts = Counter(a.get('thread_id') for a in assignments)
            for a in assignments:
                role = roles.get(a['id'], 'work')
                matching = [j for j in work if _identity(a.get('thread_id')) and j.get('thread_id') == a['thread_id']
                            and j.get('task_id') == member['id']]
                for j in matching:
                    labels.setdefault(j.get('request_id'), a.get('title'))
                unique = thread_counts[a.get('thread_id')] == 1
                latest = max(matching, key=lambda j: _time(j.get('updated_at')) or '', default={}) if unique else {}
                agents.append(dict(id=a['id'], title=_text(a.get('title'), '分工'),
                                   nodeKey=f"assignment:{member['id']}:{a['id']}",
                                   collaboration='原生协作' if team else '登记分工',
                                   roleLabel=native_team.ROLES[role] if a['id'] in roles else '执行',
                                   thread=_identity(a.get('thread_id')), role=role, status=a.get('status'),
                                   model=_proof(latest),
                                   requested=_model(a.get('model')),
                                   # Native registration has no explicit version-bound
                                   # dependency receipt. Do not infer from later work.
                                   depends=[], inferred=True,
                                   started=_time(a.get('created_at')), updated=_time(a.get('updated_at'))))
        # Plan and review can share the root task id. Edges reference steps, never task ids.
        flow_requests = set()
        for index, flow in enumerate(group_flows):
            keys = {k: f'flow:{index}:{i}' for i, k in enumerate(flow.get('nodes', {}))}
            for key, node in flow.get('nodes', {}).items():
                ids = node.get('jobs', ())
                flow_requests.update(ids)
                # A planned node is still visible when it has no execution yet.
                deps = [nodes[(flow['task_id'], dep)]['task_id'] for dep in node.get('depends', ())
                        if (flow['task_id'], dep) in nodes]
                current = ids[-1] if ids else None
                last = next((j for j in reversed(work) if current and j.get('request_id') == current), {})
                waiting = current and any(q.get('request_id') == current and q.get('state') == 'waiting' for q in queue)
                agents.append(dict(id=node['task_id'], title=_text(node.get('title'), '分工'),
                                   nodeKey=keys[key], edges=[keys[d] for d in node.get('depends', ()) if d in keys],
                                   roleLabel={'plan':'规划', 'review':'独立验收'}.get(key, '执行'),
                                   collaboration='工作流',
                                   thread=_identity(last.get('thread_id')), role='execution',
                                   status=last.get('status') or ('queued' if waiting else 'planned'),
                                   model=_proof(last),
                                   requested=_model(last.get('model')) or _model(node.get('model')), depends=deps, inferred=False,
                                   started=_time(last.get('created_at')), updated=_time(last.get('updated_at'))))
        represented = {a['thread'] for a in agents if a.get('thread')}
        latest_threads = {}
        for j in work:
            if j.get('request_id') in flow_requests:
                continue
            thread = _identity(j.get('thread_id'))
            if thread and (thread not in latest_threads or
                           (_time(j.get('updated_at')) or '') >=
                           (_time(latest_threads[thread].get('updated_at')) or '')):
                latest_threads[thread] = j
        for thread, j in latest_threads.items():
            if thread == owner:
                owner_model = _proof(j) or owner_model
                continue
            if thread in represented:
                continue
            represented.add(thread)
            role = file_roles.get(j.get('request_id'))
            agents.append(dict(id=thread, title='执行回合', thread=thread, role='turn',
                               nodeKey='turn:'+thread, collaboration='文件协作' if role else '独立线程',
                               roleLabel={'plan':'规划', 'build':'制作', 'test':'测试', 'review':'独立验收',
                                          'audit':'独立诊断'}.get(role, '执行'),
                               status=j.get('status'), model=_proof(j),
                               requested=_model(j.get('model')), depends=[], inferred=True,
                               started=_time(j.get('created_at')), updated=_time(j.get('updated_at'))))
        usage, alerts = [], []
        def alert(kind, title, detail, at, level='warn', *, job=None):
            item = dict(kind=kind, title=title, detail=detail, at=_time(at), level=level)
            if job:
                item['job'] = job
            alerts.append(item)
        obsolete_before = {}
        for item in history:
            if item.get('kind') == 'creation.superseded':
                obsolete_before[item.get('task_id')] = item.get('id')
        obsolete_jobs = {item['evidence'].get('job') for item in history
                         if item['kind'] in ('job.finding', 'job.review')
                         and item['id'] < obsolete_before.get(item.get('task_id'), 0)
                         and isinstance(item.get('evidence'), dict)}
        for j in work:
            rid, thread, turn = j.get('request_id'), j.get('thread_id'), j.get('turn_id')
            proof = j.get('receipts', {}).get('thread', {})
            actual = proof.get('model') if isinstance(proof, dict) else None
            key = ('turn', thread, turn) if turn else ('request', rid)
            if rid and canonical.get(key) is j:
                counts = {k: _number(j.get(src)) for k, src in
                          (('input', 'input_tokens'), ('output', 'output_tokens'),
                           ('cached', 'cached'), ('total', 'used'))}
                # Host reconciliation/unknown results are partial observations, not final consumption.
                partial = j.get('status') == 'unknown' or j.get('receipts', {}).get('finished', {}).get('reconciled')
                if partial or (turn and (len(measurements[(thread, turn)]) > 1
                                         or len(attribution[(thread, turn)]) > 1)):
                    counts = dict.fromkeys(counts)
                usage.append(dict(id=rid, request=rid, hasTurn=bool(turn),
                                  agent=_text(labels.get(rid), '执行回合'),
                                  model=_model(actual), requested=_model(j.get('model')), thread=_identity(thread),
                                  at=_time(j.get('updated_at')), **counts))
            state = j.get('status')
            if state in ('failed', 'unknown'):
                out = oversight.outcome(j, display_events)
                if not out['resolved'] and rid not in obsolete_jobs:
                    signal = _signal(j.get('progress')) if state == 'failed' else None
                    if signal:
                        alert(*signal, j.get('updated_at'), 'error', job=rid)
                    else:
                        alert('execution', '执行状态待核对' if state == 'unknown' else '执行失败',
                              '宿主回执未确认，请核对后处理' if state == 'unknown' else '执行回合失败',
                              j.get('updated_at'), 'error', job=rid)
        for e in approvals[tid]:
            if not e['reply'] and not e.get('resolved'):
                body = e.get('evidence') or {}
                signal = _signal(body.get('reason')) if isinstance(body, dict) else None
                if signal and signal[0] in ('permission', 'quota'):
                    alert(*signal, e.get('recorded_at'))
                else:
                    alert('approval', '审批待核对', '核对原审批回执', e.get('recorded_at'))
        # Only the latest reading for each actual task can describe a current
        # restriction. A subsequent freeze/acceptance supersedes that reading.
        context_pending = {}
        for e in history:
            k, b, task_id = e.get('kind'), e.get('evidence'), e.get('task_id')
            if not isinstance(b, dict):
                continue
            if k == 'dialogue.context' and e.get('source') in (native_team.SOURCE, '原对话 · 文件协作'):
                context_pending[task_id] = e
            elif (k in ('native.frozen', 'native.accepted', 'native.released')
                  and e.get('source') == native_team.SOURCE or
                  k in ('dialogue.frozen', 'dialogue.accepted', 'dialogue.transferred')
                  and e.get('source') == '原对话 · 文件协作'):
                context_pending.pop(task_id, None)
        for e in context_pending.values():
            reason = e['evidence'].get('reason')
            if t.get('status') in ('completed', 'cancelled'):
                continue
            if e.get('task_id') == tid and owner and e['evidence'].get('owner') not in (None, owner):
                continue
            if reason in ('permission', 'limit', 'approval', 'confirm', 'changed'):
                signal = (('quota', '交接次数已用完', '核对剩余交接授权') if reason == 'limit'
                          else _signal(reason))
                if signal:
                    alert(*signal, e.get('recorded_at'))
        latest_reviews = {}
        latest_transition = {}
        for e in history:
            if e.get('kind') in ('task.transition', 'task.correct'):
                latest_transition[e.get('task_id')] = e
        for e in history:
            b = e.get('evidence')
            if e.get('kind') in ('job.finding', 'job.review', 'job.resolved') and isinstance(b, dict) and b.get('job'):
                latest_reviews[b['job']] = e
        for e in history:
            kind, b = e.get('kind'), e.get('evidence')
            if kind == 'task.transition' and e.get('status') in ('paused', 'blocked'):
                if latest_transition.get(e.get('task_id')) is e:
                    alert('blocked', '任务暂停或阻塞', '请核对恢复条件', e.get('recorded_at'))
            if kind in ('job.finding', 'job.review') and isinstance(b, dict) and (
                    b.get('status') == 'blocked' or b.get('verdict') == 'blocked'):
                if (latest_reviews.get(b.get('job')) is e and not b.get('resolved')
                        and e['id'] >= obsolete_before.get(e.get('task_id'), 0)):
                    alert('review', '成果检查受阻', '需要核对修复与复验', e.get('recorded_at'), job=b.get('job'))
        if t.get('status') in ('paused', 'blocked') and not any(a['kind'] == 'blocked' for a in alerts):
            alert('blocked', '任务暂停或阻塞', '请核对恢复条件', t.get('updated_at'))
        latest_handoff = {x['task']: x for x in transfers}
        for x in latest_handoff.values():
            if x['stage'] == 'frozen':
                alert('transfer', '主控已停写', '等待接管回执', x['at'])
        # Caps use billable tokens, excluding cached input, just as oversight does.
        scopes = [tid] + ([None] if tid == cap_row else [])
        for scope in scopes:
            policy = oversight.policy(display_events, pid, scope)
            cap = project_cap if scope is None else _number(policy.get('cap'))
            if cap is None:
                continue
            measured = [j for j in (jobs if scope is None else work)
                        if j.get('status') != 'unknown'
                        and not j.get('receipts', {}).get('finished', {}).get('reconciled')]
            # Count each host turn once, including across task boundaries.
            # Ambiguous duplicates cannot establish a budget breach.
            seen = {}
            known = 0
            ambiguous = False
            for j in measured:
                rid, turn = j.get('request_id'), j.get('turn_id')
                identity = ('turn', j.get('thread_id'), turn) if turn else ('request', rid)
                count = _number(j.get('used'))
                if not rid:
                    ambiguous = True
                    continue
                if identity in seen:
                    ambiguous |= seen[identity] != count
                    continue
                seen[identity] = count
                known += count or 0
            if known >= cap and not ambiguous:
                alert('quota', '项目额度已达上限' if scope is None else '任务额度已达上限',
                      '核对额度后再继续派发', t.get('updated_at'))
        timestamps = [_time(t.get('updated_at'))] + [_time(j.get('updated_at')) for j in work] + [
            _time(e.get('recorded_at')) for e in history]
        status = t.get('status')
        local_history = [e for e in history if e.get('task_id') == tid]
        if file_status is not None:
            file_state = file_status(local_history)
        else:
            file_state = _file_state(local_history)
        if status not in ('completed', 'cancelled', 'paused') and file_state:
            status = file_state
        if status not in ('completed', 'cancelled') and file_state == 'blocked':
            if not any(a['kind'] == 'blocked' for a in alerts):
                alert('blocked', '文件协作受阻', '核对当前版本的恢复条件', t.get('updated_at'))
        if status not in ('completed', 'cancelled'):
            if any(j.get('status') == 'unknown' for j in work):
                status = 'unknown'
            elif any(not e['reply'] and not e.get('resolved') for e in approvals[tid]):
                status = 'approval'
            elif any(j.get('status') == 'running' for j in work):
                status = 'executing'
            elif any(j.get('status') in oversight.ACTIVE for j in work) or any(
                    q.get('state') == 'waiting' for q in by_queue[tid]):
                status = 'queued'
            elif latest_handoff.get(tid, {}).get('stage') == 'frozen':
                status = 'handoff'
            elif status == 'running' and any(a['level'] == 'error' for a in alerts):
                status = 'failed'
        since = None
        if status == 'executing':
            since = min(filter(None, (_time(j.get('created_at')) for j in work
                                      if j.get('status') == 'running')), default=None)
        elif status == 'running':
            transition = latest_transition.get(tid, {})
            if transition.get('status') == 'running':
                since = _time(transition.get('recorded_at'))
        if status == 'running':
            status = 'registered'
        repairs = []
        for index, old in enumerate(work):
            outcome = oversight.outcome(old, display_events)
            if outcome['resolved'] or not (old.get('status') == 'failed' or outcome['stage'] == 'blocked'):
                continue
            choices = [dict(id=j['request_id'], label=_text(labels.get(j['request_id']), '修复回合') + ' · ' +
                            _text(j['request_id'], limit=40)) for j in work[index+1:]
                       if j['task_id'] == old['task_id'] and j.get('status') == 'completed' and j.get('turn_id')
                       and oversight.outcome(j, display_events)['stage'] == 'accepted'
                       and oversight.repair_started_after(old, j, display_events)]
            if choices:
                repairs.append(dict(job=old['request_id'], task=old['task_id'], choices=choices))
        result.append(dict(id=tid, title=_text(t.get('title'), '任务'), status=status,
                           collaboration=collaboration, profileLabel=profile, ownerModel=owner_model,
                           registeredSince=since if status == 'registered' else None,
                           runningSince=None if status == 'registered' else since,
                           started=_time(t.get('created_at')), updated=max(filter(None, timestamps), default=None),
                           owner=_identity(owner), agents=agents, transfers=transfers, usage=usage, alerts=alerts, repairs=repairs))
    return sorted(result, key=lambda r: r['updated'] or '', reverse=True)
