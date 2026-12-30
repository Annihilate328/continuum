"""Read-only task projections from the in-memory console snapshot.

Only explicit display fields are returned. No filesystem, host or dispatch access.
"""
from collections import defaultdict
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
            if key == 'custom':
                profile = '自主分工'
            elif isinstance(key, str) and key in native_team.PROFILES:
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


def _relations(row, history):
    """One task only. No edges from role names, record order, paths or matching model hints."""
    initial = next((e['evidence'] for e in history if e['kind'] == 'dialogue.native'
                    and e['source'] == native_team.SOURCE and isinstance(e.get('evidence'), dict)), None)
    if not initial:
        return
    lead = row['owner']
    first = _identity(initial.get('owner'))
    origin = _identity(initial.get('origin'))
    nodes, timeline, assigned, by_round = {}, [], {}, {}
    starts = {a['id']: a for a in row['agents'] if a['nodeKey'].startswith('assignment:')
              and a['nodeKey'] == f"assignment:{row['id']}:{a['id']}"}
    # Agent paths belong to a controller. A successor can receive the same short path.
    def node(thread, kind='agent', scope=None):
        if not thread:
            return None
        key = (scope, thread) if thread.startswith('/') else (None, thread.lower())
        if key not in nodes:
            role = {'lead': '任务主控', 'previous': '历任主控', 'origin': '来源对话'}.get(kind, '执行')
            # Selection survives refresh, including a new controller or an earlier unknown identity.
            node_id = 'dialogue:' + (key[0] or '') + ':' + key[1]
            nodes[key] = dict(id=node_id, thread=thread, kind=kind, roleLabel=role,
                              collaboration='原生协作', title=role, status='unknown', rounds=[], parents=[],
                              started=None, updated=None, model=None, sessionModel=None, requested=None)
        return nodes[key]

    def edge(child, parent, kind):
        if not child or not parent or child is parent:
            return
        relation = dict(id=parent['id'], kind=kind)
        if relation not in child['parents']:
            child['parents'].append(relation)

    current = node(lead, 'lead')
    if current:
        current.update(title=row['title'], status=row['status'], model=row['ownerModel'],
                       started=row['started'], updated=row['updated'])
    parent = node(first, 'previous')
    if origin and origin != first:
        edge(parent, node(origin, 'origin'), 'origin')
    for item in row['transfers']:
        if item['task'] != row['id']:
            continue
        before = node(item['source'], 'previous')
        if item['stage'] == 'accepted':
            after = node(item['target'], 'previous')
            edge(after, before, 'handoff')
            if after:
                after['started'] = item['at']
        if before and before is not current:
            before.update(status='stopped', updated=item['at'])

    # Validate each reference against the state at dispatch. A later acceptance cannot add an edge.
    controller = first
    phases = {}
    for e in history:
        kind, aid = e['kind'], e.get('assignment_id')
        status = e.get('status')
        body = e.get('evidence')
        body = body if isinstance(body, dict) else {}
        a = starts.get(aid)
        if e['source'] != native_team.SOURCE:
            if a and kind == 'assignment.transition':
                phases[aid] = status
            continue
        if kind == 'assignment.create' and a:
            owner = _identity(body.get('owner'))
            owner = owner if owner and owner == controller else None
            a['check'] = body.get('kind') == 'check'
            if isinstance(body.get('dispatch'), dict):
                a['dispatch'] = body['dispatch']
            parent_id = body.get('parent')
            n = node(a['thread'], scope=owner)
            if n:
                assigned[aid] = n
            if owner and 'parent' in body:
                if parent_id is None and (not a['thread'] or a['thread'].count('/') <= 2):
                    edge(n, node(owner, 'previous'), 'delegate')
                    a.update(dispatcher=owner, inferred=False)
                elif (isinstance(parent_id, str) and parent_id in assigned
                      and phases.get(parent_id) == 'active' and parent_id != aid
                      and starts[parent_id].get('dispatcher') == owner):
                    edge(n, assigned[parent_id], 'delegate')
                    a.update(dispatcher=owner, parentKey=starts[parent_id]['nodeKey'], inferred=False)
                deps = body.get('depends')
                if isinstance(deps, list):
                    a['edges'] = list(dict.fromkeys(starts[k]['nodeKey'] for k in deps
                                      if isinstance(k, str) and k != aid and k in starts
                                      and phases.get(k) == 'accepted'))
                    a['depends'] = list(a['edges'])
                retry = body.get('retry_of')
                if isinstance(retry, str) and retry != aid and retry in starts and phases.get(retry) == 'rejected':
                    a['retryOf'] = starts[retry]['nodeKey']
            phases[aid] = 'issued'
            label = '重新派发' if a.get('retryOf') else '登记分工'
        elif kind == 'assignment.transition' and a:
            phases[aid] = status
            label = {'active':'开始执行', 'returned':'交回结果', 'accepted':'验收通过',
                     'rejected':'退回', 'cancelled':'取消分工'}.get(status)
        else:
            a = None
            label = {'dialogue.native':'登记主控', 'dialogue.extend':'补充分工',
                     'native.frozen':'主控停写', 'native.released':'恢复主控',
                     'native.accepted':'接任主控', 'task.correct':'重新核对'}.get(kind)
            if kind in ('native.accepted', 'native.released'):
                controller = _identity(body.get('owner'))
            elif kind == 'task.transition':
                label = {'running':'任务进行中', 'paused':'暂停任务', 'completed':'任务结案',
                         'cancelled':'取消任务'}.get(status)
        if label:
            timeline.append(dict(kind=label, at=_time(e.get('recorded_at')), status=status,
                                 title=a['title'] if a else row['title'], thread=a['thread'] if a else controller,
                                 nodeKey=a['nodeKey'] if a else None, roleLabel=a['roleLabel'] if a else '主控'))
        if kind == 'native.frozen':
            controller = None

    for a in row['agents']:
        n = assigned.get(a['id']) if starts.get(a['id']) is a else None
        n = n or node(a['thread'])
        if not n or n['kind'] != 'agent':
            continue
        a['dialogueKey'] = n['id']
        by_round[a['nodeKey']] = a
        n['rounds'].append(a['nodeKey'])
        if not n['started']:
            n['started'] = a['started']
        if (a['updated'] or '') >= (n['updated'] or ''):
            n.update({k:a[k] for k in ('updated','status','roleLabel','title','collaboration')})
    row['relations'] = dict(nodes=list(nodes.values()), events=timeline)
    import native_usage
    try:
        native_usage.project(row, initial, history, starts)
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        row['analysis'] = dict(complete=False, coverage='missing')
    _relation_models(row, by_round)


def _relation_models(row, by_round=None):
    """Only display a model for a dialogue if every round agrees on value and origin."""
    if not row.get('relations'):
        return
    if by_round is None:
        by_round = {a['nodeKey']:a for a in row['agents']}
    for n in row['relations']['nodes']:
        if n['kind'] == 'lead':
            n.update(sessionModel=row.get('ownerSessionModel'), model=row.get('ownerModel'))
        elif n['rounds']:
            values = {tuple(by_round[k].get(name) for name in ('model','sessionModel','requested'))
                      for k in n['rounds']}
            n['model'], n['sessionModel'], n['requested'] = values.pop() if len(values) == 1 else (None,)*3


def shared_owners(data, db=None):
    # A controller's whole-session receipt cannot be apportioned across separate tasks.
    owners = defaultdict(set)
    for e in data.get('events', ()):
        if e.get('source') == native_team.SOURCE and e.get('kind') in ('dialogue.native','native.accepted'):
            body = e.get('evidence')
            if isinstance(body, dict) and isinstance(body.get('owner'), str):
                owners[body['owner']].add((e.get('project_id'), e.get('task_id')))
    if db is not None:
        return native_team.shared_owners(db, owners)
    return {key for key, tasks in owners.items() if len(tasks)>1}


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
    shared = data.get('shared')
    if shared is None:
        shared = shared_owners(data)
    by_task, histories, by_queue, members = (defaultdict(list) for _ in range(4))
    by_member, by_flow = defaultdict(list), defaultdict(list)
    by_request = {j.get('request_id'): j for j in jobs}
    waiting_requests = {q.get('request_id') for q in queue if q.get('state') == 'waiting'}
    for flow in flows:
        by_flow[rootof(flow['task_id'])].append(flow)
    for t in tasks:
        members[rootof(t['id'])].append(t)
    for j in jobs:
        by_task[rootof(j['task_id'])].append(j)
    for e in events:
        histories[rootof(e.get('task_id'))].append(e)
        by_member[e.get('task_id')].append(e)
    for q in queue:
        by_queue[rootof(q.get('task_id'))].append(q)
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
        group_flows = by_flow[tid]
        collaboration, profile, owner_model, file_roles = _collaboration(history, tid, owner, bool(group_flows))
        agents = []
        acceptance = None
        for member in members[tid]:
            assignments = member.get('assignments', ())
            team = native_team.state(by_member[member['id']], assignments)
            if team and member['id'] == tid:
                # Expose check state only. Reports and decisions stay in task view.
                unresolved = set(team.get('unresolved', ()))
                acceptance = dict(required=len(team['required']),
                                  needsCheck=bool(team.get('needs_check')),
                                  unresolved=[_text(a.get('title'), '分工') for a in assignments if a['id'] in unresolved],
                                  labels=[_text(native_team.label(k)) for k in team['required']],
                                  missing=[_text(native_team.label(k)) for k in team['missing']],
                                  retries=team['rejections'], pending=team['pending'], ready=team['ready'],
                                  limited=bool(team['restriction']),
                                  waiting=[_text(a.get('title'), '分工') for a, item in zip(assignments, team['agents'])
                                           if team['kinds'].get(item['role']) != 'check' and
                                           item['status'] in ('active', 'issued', 'returned')])
            roles = {a['id']: a['role'] for a in team['agents']} if team else {}
            for a in assignments:
                role = roles.get(a['id'], 'work')
                # A matching thread alone cannot bind an execution receipt to this assignment.
                # Keep such jobs as independent turns below, including on a reused thread.
                agents.append(dict(id=a['id'], title=_text(a.get('title'), '分工'),
                                   nodeKey=f"assignment:{member['id']}:{a['id']}",
                                   collaboration='原生协作' if team else '登记分工',
                                   roleLabel=_text(native_team.label(role)) if a['id'] in roles else '执行',
                                   thread=_identity(a.get('thread_id')), role=role, status=a.get('status'),
                                   model=None,
                                   requested=_model(a.get('model')),
                                   # Unknown until checked against the original registration event.
                                   depends=[], edges=[], inferred=True, parentKey=None, retryOf=None, dispatcher=None,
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
                last = by_request.get(current, {}) if current else {}
                if last and rootof(last['task_id']) != tid:
                    last = {}
                waiting = current in waiting_requests
                agents.append(dict(id=node['task_id'], title=_text(node.get('title'), '分工'),
                                   nodeKey=keys[key], edges=[keys[d] for d in node.get('depends', ()) if d in keys],
                                   roleLabel={'plan':'规划', 'review':'独立验收'}.get(key, '执行'),
                                   collaboration='工作流',
                                   thread=_identity(last.get('thread_id')), role='execution',
                                   status=last.get('status') or ('queued' if waiting else 'planned'),
                                   model=_proof(last),
                                   requested=_model(last.get('model')) or _model(node.get('model')), depends=deps, inferred=False,
                                   started=_time(last.get('created_at')), updated=_time(last.get('updated_at'))))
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
            role = file_roles.get(j.get('request_id'))
            agents.append(dict(id=thread, title='执行回合', thread=thread, role='turn',
                               nodeKey='turn:'+thread, collaboration='文件协作' if role else '独立线程',
                               roleLabel={'plan':'规划', 'build':'制作', 'test':'测试', 'review':'独立验收',
                                          'audit':'独立诊断'}.get(role, '执行'),
                               status=j.get('status'), model=_proof(j),
                               requested=_model(j.get('model')), depends=[], inferred=True,
                               started=_time(j.get('created_at')), updated=_time(j.get('updated_at'))))
        alerts = []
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
            rid = j.get('request_id')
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
        local_history = by_member[tid]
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
                           acceptance=acceptance,
                           registeredSince=since if status == 'registered' else None,
                           runningSince=None if status == 'registered' else since,
                           started=_time(t.get('created_at')), updated=max(filter(None, timestamps), default=None),
                           owner=_identity(owner), agents=agents, transfers=transfers, alerts=alerts, repairs=repairs))
        _relations(result[-1], by_member[tid])
        row = result[-1]
        if 'analysis' in row and row['owner'] in shared:
            stats = row['analysis']
            row['analysis'] = dict(condition=stats.get('condition'), eligible=stats.get('eligible', False),
                                   shared=True, complete=False)
    return sorted(result, key=lambda r: r['updated'] or '', reverse=True)
