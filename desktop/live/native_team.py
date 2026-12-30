"""Plan native collaboration. A plan cannot launch workers or certify their output."""
from contextlib import closing
from contextvars import ContextVar
import json
import os
import re
import sqlite3
from uuid import UUID

import store
import agent_models
import work_profile
from oversight import global_hold, require

SOURCE = '原对话 · 原生分工'
# Bound only for a synchronous ledger operation on a verified App Server turn.
# No process-wide impersonation and no caller-controlled identity in a command.
_server = ContextVar('native_server', default=None)


def actor():
    server = _server.get()
    return server.identity() if server else (os.environ.get('CODEX_THREAD_ID'), None)


ROLES = dict(work='执行', research='分项研究', analysis='独立分析', test='独立测试',
             security='安全复核', review='独立验收', diagnosis='独立诊断')
PROFILES = {
    'simple': ('简单', ()),
    'research': ('多来源研究', ('research', 'review')),
    'analysis': ('数据分析', ('analysis', 'review')),
    'development': ('功能开发', ('test',)),
    'sensitive': ('高风险开发', ('test', 'security')),
    'decision': ('重大决策', ('analysis', 'review')),
    'diagnosis': ('反复失败', ('diagnosis', 'review')),
    'complex': ('综合任务', ('review',)),
}


CHECKS = {'review', 'security', 'test'}
PENDING = {'issued', 'active', 'returned'}
RESERVED = {'__proto__', 'constructor', 'prototype', 'turn', 'execution', 'lead', 'previous',
            'origin', 'owner', '主控', '任务主控', '历任主控', '原主控', '来源对话', '独立线程', '执行回合'}


def label(role):
    return ROLES.get(role, role)


def role_kind(role):
    return 'work' if role in ROLES and role not in CHECKS else 'check'


def _role(name):
    require(type(name) is str and 0 < len(name) <= 64 and name.strip() == name and name.isprintable()
            and name.casefold() not in RESERVED and name not in ROLES.values()
            and (name in ROLES or name.casefold() not in ROLES), '请使用清晰、唯一的职责名称。')
    return name


def _kind(role, kind, known):
    prior = role_kind(role) if role in ROLES else known.get(role)
    require(kind in ('work', 'check') and (not prior or kind == prior),
            '请指定 work 或 check，同一职责不可更换类型。')
    return kind


def decide(request, *, team=None):
    """Explicit duties override a suggested profile. Preserve legacy plans for exact replay."""
    if 'required' not in request:
        if 'profile' in request or 'reason' in request:
            key = store._text(request, 'profile')
            reason = store._text(request, 'reason')
            require(key in PROFILES and len(reason) <= 400, '请核对任务分类，并在 400 字内说明分工依据。')
        else:
            key, reason = 'complex', '未提供任务分类，先安排独立验收。'
        title, required = PROFILES[key]
        return dict(profile=key, label=title, reason=reason, required=list(required))

    reason = store._text(request, 'reason')
    key = store._text(request, 'profile') if 'profile' in request else None
    require((not key or key in PROFILES) and len(reason) <= 400, '请核对参考分类与分工依据。')
    require(type(request['required']) is list, '必需职责须为数组。')
    known = team['kinds'] if team else {}
    kinds = {}
    for entry in request['required']:
        if type(entry) is str:
            role = _role(entry)
            kind = known.get(role, role_kind(role))
        else:
            require(type(entry) is dict and set(entry) == {'role', 'kind'}, '每项职责须指定名称和类型。')
            role = _role(entry['role'])
            kind = _kind(role, entry['kind'], known)
        require(role not in kinds, '必需职责不能重复。')
        kinds[role] = kind
    required = list(kinds)
    prior_check = team and any(team['kinds'][k] == 'check' for k in team['required'])
    require(not required or prior_check or 'check' in kinds.values(), '有必需执行职责时还需独立检查。')
    plan = dict(profile='custom', label='自主分工', reason=reason, required=required, kinds=kinds)
    if key:
        plan['suggestion'] = key
    return plan


def instruction(plan, *, resumed=None):
    if not plan:
        return {}
    if resumed:
        note = ('该任务已结束，不再派发。' if resumed in ('completed', 'cancelled')
                else '先回读分工与回执，核对暂停状态、现有额度和实际缺口。不得重复派发。')
        return dict(plan=plan, next=note)
    todo = plan['required']
    if not todo:
        return dict(plan=plan, next='主控直接核验。范围扩大时重新评估。')
    work, checks = [], []
    for k in todo:
        group = checks if plan.get('kinds', {}).get(k, role_kind(k)) == 'check' else work
        group.append(label(k))
    order = '，回收并固定版本后再派'.join('、'.join(group) for group in (work, checks) if group)
    when = '按依赖' if work else '主控完成并固定候选后'
    return dict(plan=plan, next=when + '用宿主子 Agent 派发' + order
                + '。按真实回执登记。受限时保留待验收状态并记录原因。')


def identity(value):
    value = value.strip().casefold()
    try:
        return str(UUID(value))
    except ValueError:
        return value


def child_id(value, owner):
    value = identity(value)
    require(value not in (identity(owner), str(UUID(int=0))), '不能以主控身份登记子分工。')
    require(re.fullmatch(r'/root(?:/[a-z0-9_]+)+|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', value),
            '需要真实子线程 UUID 或宿主返回的子 Agent 路径。')
    return value


def relay_state(db, pid, tid):
    row = db.execute("SELECT kind,evidence FROM events WHERE project_id=? AND task_id=? "
                     "AND source=? AND kind IN ('native.frozen','native.accepted','native.released') "
                     "ORDER BY id DESC LIMIT 1", (pid, tid, SOURCE)).fetchone()
    return dict(json.loads(row['evidence']), stage=row['kind'].split('.')[1]) if row else None


def controller(db, pid, tid, initial):
    state = relay_state(db, pid, tid)
    if not state:
        return initial
    if state['stage'] == 'frozen':
        return None
    return state['owner']


def guard_writer(db, pid, tid):
    state = relay_state(db, pid, tid)
    owner, project = actor()
    if state:
        require(state['stage'] != 'frozen' and owner == state['owner'] and state.get('server_project') == project,
                '已停写或主控已变更，请核对接管回执。')
    else:
        row = db.execute("SELECT evidence FROM events WHERE project_id=? AND task_id=? AND source=? "
                         "AND kind='dialogue.native' ORDER BY id LIMIT 1", (pid, tid, SOURCE)).fetchone()
        if row:
            original = json.loads(row[0])
            require(original.get('server_project') == project and (not project or original['owner'] == owner),
                    '请核对原生任务的宿主和项目。')


def shared_owners(db, owners):
    """Only return supplied controller IDs with more than one registered task."""
    if not owners:
        return set()
    return {r[0] for r in db.execute("""SELECT owner FROM (
        SELECT DISTINCT json_extract(evidence,'$.owner') AS owner, project_id, task_id FROM events
        WHERE kind IN ('dialogue.native','native.accepted') AND source=?
        AND json_extract(evidence,'$.owner') IN (SELECT value FROM json_each(?))
        ) GROUP BY owner HAVING count(*)>1""", (SOURCE, json.dumps(list(owners))))}


def _worker(thread, owner):
    # UUIDs are global. Agent paths are names within the controller's tree.
    key = identity(thread)
    return (owner, key) if key.startswith('/') else key


def _unresolved(agents, accepted):
    """A successful retry can close its own chain, never unrelated rejections."""
    outstanding = {a['id']: a.get('retry_of') for a in agents
                   if a['kind'] == 'work' and a['status'] == 'rejected'}
    for a in agents:
        if a['kind'] == 'work' and a['id'] in accepted:
            retry = a.get('retry_of')
            while retry in outstanding:
                retry = outstanding.pop(retry)
    return list(outstanding)


def _dispatch(awaiting, event):
    if event['kind'] == 'assignment.create':
        awaiting.discard(event['assignment_id'])
    elif event['source'] == SOURCE:
        note = event['evidence']
        (awaiting.add if note['ready'] else awaiting.discard)(note['assignment_id'])


def unsettled(events, assignments=()):
    """Before registration and during handoff there may be no active assignment."""
    if any(a['status'] in PENDING for a in assignments):
        return True
    awaiting, frozen = {}, set()
    for event in events:
        kind = event['kind']
        if kind in ('dialogue.dispatch', 'assignment.create'):
            key = event['project_id'], event['task_id']
            _dispatch(awaiting.setdefault(key, set()), event)
        elif event['source'] == SOURCE and kind in ('native.frozen', 'native.accepted', 'native.released'):
            key = event['project_id'], event['task_id']
            (frozen.add if kind == 'native.frozen' else frozen.discard)(key)
    return bool(frozen) or any(awaiting.values())


def state(history, assignments, *, detailed=True):
    """Derive missing roles from the ledger. Old native tasks keep their original contract."""
    native = next((e for e in history if e['kind'] == 'dialogue.native' and e['source'] == SOURCE), None)
    if not native:
        return None
    owner = native['evidence']['owner']
    leads = {identity(owner)}
    plans = [native['evidence']['plan']] if 'plan' in native['evidence'] else []
    roles, starts, receipts, ended, rejected = {}, {}, {}, {}, {}
    awaiting = set()
    kinds, relations = {}, {}
    cutoff, limit, retries = 0, '', 0
    running = False
    for event in history:
        kind, aid, status = event['kind'], event['assignment_id'], event['status']
        note = event['evidence']
        if event['source'] == SOURCE and kind in ('native.frozen', 'native.accepted', 'native.released'):
            owner = None if kind == 'native.frozen' else note['owner']
            if kind == 'native.accepted':
                leads.add(identity(owner))
        if kind == 'dialogue.extend' and event['source'] == SOURCE:
            plans.append(note)
            cutoff = event['id']
        if kind in ('dialogue.dispatch', 'assignment.create'):
            _dispatch(awaiting, event)
        if kind in ('task.transition','task.correct'):
            running = status == 'running'
        if kind == 'task.correct':
            cutoff = event['id']
        if kind == 'task.transition':
            limit = note if status == 'paused' and isinstance(note, str) else ''
        if kind == 'assignment.create':
            role = note.get('role') if isinstance(note, dict) and event['source'] == SOURCE else None
            if isinstance(role, str) and (role in ROLES or note.get('kind') in ('work', 'check')):
                if 'owner' in note:
                    relations[aid] = {k: note[k] for k in ('owner','parent','depends','retry_of') if k in note}
                kinds[role] = role_kind(role) if role in ROLES else note['kind']
            else:
                role = 'work'
            roles[aid] = role
            starts[aid] = event['id']
        if kind == 'assignment.transition':
            if status == 'returned' and event['source'] == SOURCE and isinstance(note, dict):
                receipts[aid] = note
            if status == 'rejected':
                retries += 1
                rejected[roles.get(aid, "work")] = event["id"]
            if status == 'accepted' and event['source'] == SOURCE and isinstance(note, str) and note.strip():
                ended[aid] = event['id']
            if status == 'rejected' or kinds.get(roles.get(aid), 'work') != 'check' and status in ('accepted', 'cancelled'):
                cutoff = event['id']
    if not plans:
        return None
    duties = {k: plan.get('kinds', {}).get(k, role_kind(k)) for plan in plans for k in plan['required']}
    kinds.update(duties)
    required = list(duties)
    checks = {role for role, kind in kinds.items() if kind == 'check'}
    done, agents, identities, accepted = {}, [], {}, set()
    for a in assignments:
        aid = a['id']
        role = roles.get(aid, 'work')
        thread = a['thread_id']
        status = a['status']
        receipt = receipts.get(aid, {})
        basis = receipt.get('basis')
        agents.append(dict(id=aid, role=role, label=label(role), thread=thread, status=status,
                           version=a['version'], basis=basis, kind=kinds.setdefault(role, role_kind(role)),
                           **relations.get(aid, {})))
        if not thread:
            continue
        key = _worker(thread, relations.get(aid, {}).get('owner'))
        identities.setdefault(key, set()).add(role)
        if (status != 'accepted' or not ended.get(aid) or not isinstance(basis, str) or not basis.strip()
                or not isinstance(receipt.get('report'), str) or not receipt['report'].strip()):
            continue
        if role in checks and (a['write_paths'] or starts.get(aid, 0) <= cutoff):
            continue
        if key in leads:
            continue
        accepted.add(aid)
        if ended[aid] > rejected.get(role, 0) and ended[aid] > done.get(role, (0,))[0]:
            done[role] = (ended[aid], basis, key)
    # A worker may retest the same role, but cannot sign for multiple roles.
    valid = {k: v for k, v in done.items() if len(identities[v[2]]) == 1}
    basis = max((v for k, v in valid.items() if k in checks), default=(0, None))[1]
    missing = [k for k in required if k not in valid or k in checks and valid[k][1] != basis]
    pending = bool(awaiting) or any(a['status'] in PENDING for a in agents)
    dynamic = native['evidence'].get('edition') == '1.5' or any(plan.get('profile') == 'custom' for plan in plans)
    needs_check = bool(dynamic and agents and not set(required) & checks)
    unresolved = _unresolved(agents, accepted) if dynamic else []
    extra = dict(owner=owner, kinds=kinds, needs_check=needs_check, unresolved=unresolved)
    if awaiting:
        extra['awaiting'] = sorted(awaiting)
    if 'origin' in native['evidence']:
        extra['origin'] = native['evidence']['origin']
    stale = [a['id'] for a in agents if a['role'] in checks and a['status'] in ('accepted','active','returned')
             and starts.get(a['id'], 0) <= cutoff]
    if agents and detailed:
        upstream = any(a['role'] not in checks and a['status'] in PENDING for a in agents)
        hint = ''
        if needs_check:
            hint = '已有真实分工，请先用 task.extend 补充必需的独立检查。'
        elif unresolved:
            hint = '执行分工已退回，须按原编号用 retry_of 关联返工，验收修复后再独立检查。'
        elif upstream and set(required) & checks:
            hint = '先回收上游并固定版本。可准备检查条件，暂缓最终验收。'
        elif set(missing) - checks:
            hint = '先核实缺失的上游成果和退回依据，固定版本后再验收。'
        elif stale and set(missing) & checks:
            hint = '有检查早于最近的变更或上游裁决。核实在途回执，只补当前版本的必要缺口。'
        elif retries and missing:
            hint = '先按原条件核实退回原因和修复证据，再补独立检查。'
        extra['profile'] = dict(registered_us=work_profile.registrations(history, agents),
                                before_cutoff=stale, hint=hint if running and not limit else '')
    elif stale:
        extra['profile'] = dict(before_cutoff=stale)
    return dict(plans=plans, required=required, missing=missing, agents=agents, basis=basis, **extra,
                pending=pending, restriction=limit, rejections=retries,
                ready=not (missing or pending or limit or needs_check or unresolved))


def read(db, pid, tid, events=None, *, detailed=True):
    args = (pid, tid)
    if events is None:
        events = [store._event(r) for r in db.execute(
            'SELECT * FROM events WHERE project_id=? AND task_id=? ORDER BY id', args)]
    rows = [store._assignment(r) for r in db.execute(
        'SELECT * FROM assignments WHERE project_id=? AND task_id=? ORDER BY rowid', args)]
    return state(events, rows, detailed=detailed)


def workload(db_path, pid, owner):
    """Advisory counts for this lead only. Absence of an active plan means unknown."""
    from dialogue import connection_events
    try:
        uid = UUID(owner)
        if not uid.int or str(uid) != owner:
            return None
        with closing(store._connect(db_path, readonly=True)) as db:
            db.execute('PRAGMA trusted_schema=OFF')
            db.execute('PRAGMA busy_timeout=400')
            db.execute('BEGIN')
            if (not store._schema(db) or store._require(db, 'projects', id=pid)['status'] != 'active'
                    or global_hold(connection_events(db))['paused']):
                return None
            # Filter candidates before replaying any task. A transfer may have
            # changed the original owner or frozen the task without a successor.
            rows = db.execute("""SELECT DISTINCT t.id FROM tasks t JOIN events e
                                 ON e.project_id=t.project_id AND e.task_id=t.id
                                 WHERE t.project_id=? AND t.status='running' AND e.source=?
                                 AND e.kind IN ('dialogue.native','native.accepted')
                                 AND json_extract(e.evidence,'$.owner')=?
                                 AND json_type(e.evidence,'$.server_project') IS NULL""", (pid, SOURCE, owner))
            counts = dict(tasks=0, remaining=0, pending=0, ready=0)
            for tid, in rows:
                if controller(db, pid, tid, owner) != owner:
                    continue
                team = read(db, pid, tid, detailed=False)
                if not team or team['owner'] != owner:
                    return None
                counts['tasks'] += 1
                counts['remaining'] += len(team['missing'])
                counts['pending'] += sum(a['status'] in PENDING for a in team['agents'])
                counts['pending'] += len(team.get('awaiting', ()))
                counts['ready'] += int(team['ready'])
            return counts if counts['tasks'] else None
    except (sqlite3.Error, OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return None


def closure(db, command, events):
    if not any(e['kind']=='dialogue.native' for e in events):
        return
    team = read(db, command['project_id'], command['task_id'], events, detailed=False)
    if team is None:
        return
    owner = team['owner']
    require(owner and actor()[0] == owner, '原生任务需由当前主控结案。')
    require(not team.get('awaiting'), '有派发决策缺少调用结果，请核对原编号和宿主回执。')
    require(not team['needs_check'], '已有真实分工，请用 task.extend 补充独立检查职责。')
    require(not team['unresolved'], '仍有退回的执行分工未核对修复结果。')
    require(team['ready'], '尚未完成独立验收，请核对分工、版本、退回和暂停原因。'
            + '、'.join(label(k) for k in team['missing']))
    if team['required']:
        evidence = command.get('evidence')
        require(command['source'] == SOURCE and type(evidence) is dict and team['basis']
                and evidence.get('basis') == team['basis'] and store._text(evidence, 'report'),
                '请由原对话按独立检查通过的版本结案。')


def _relations(request, agents, aid, thread, owner):
    """Only earlier, same-task assignments may be referenced. No inferred links."""
    by_id = {a['id']: a for a in agents}
    parent = request.get('parent')
    depends = request.get('depends', [])
    retry = request.get('retry_of')
    require(aid not in by_id, '分工编号已使用，请回读原分工。')
    if parent is None and thread.startswith('/'):
        require(thread.count('/') == 2, '多级路径须核对直属上级并提供 parent 分工编号。')
    if parent is not None:
        require(not request.get('write_paths'), '尚无独立让权凭据，写入分工请由主控直接派发。')
        lead = by_id.get(parent) if type(parent) is str else None
        require(lead and lead['status'] == 'active' and lead['thread']
                and lead.get('owner') == owner, '上级须为同一任务当前仍在执行的分工。')
        lead_thread = identity(lead['thread'])
        require(lead_thread != thread and (not thread.startswith('/') or not lead_thread.startswith('/')
                or thread.rsplit('/', 1)[0] == lead_thread), '子线程与上级分工不符。')
        # Thread IDs can be reused across rounds. Reject a reversed chain
        # even when all assignment IDs in the new round are fresh.
        parents = {}
        for agent in agents:
            ancestor = by_id.get(agent.get('parent'))
            if ancestor and agent.get('owner') == owner and ancestor.get('owner') == owner:
                parents.setdefault(identity(agent['thread']), set()).add(identity(ancestor['thread']))
        stack, seen = [lead_thread], set()
        while stack:
            current = stack.pop()
            require(current != thread, '同一执行链不能形成循环。')
            if current not in seen:
                seen.add(current)
                stack.extend(parents.get(current, ()))
    require(type(depends) is list and all(type(k) is str and k in by_id and
            by_id[k]['status'] == 'accepted' for k in depends) and len(set(depends)) == len(depends),
            '前置分工须属于当前任务、已验收且不重复。')
    if retry is not None:
        require(type(retry) is str and retry in by_id and by_id[retry]['status'] == 'rejected',
                '返工来源须为当前任务已退回的分工。')
    return dict(owner=owner, parent=parent, depends=depends, retry_of=retry)


def _decision(db, scope, aid):
    event = db.execute("""SELECT evidence FROM events WHERE project_id=? AND task_id=? AND source=?
                       AND kind='dialogue.dispatch' AND json_extract(evidence,'$.assignment_id')=?
                       ORDER BY id DESC LIMIT 1""", (scope['project_id'], scope['task_id'], SOURCE, aid)).fetchone()
    return json.loads(event[0]) if event else None


def prepare(db, scope, owner, request, pref, paused):
    """Record an intended call or a confirmed refusal. Neither creates an assignment."""
    pid, tid = scope['project_id'], scope['task_id']
    aid = store._text(request, 'assignment_id')
    task = store._require(db, 'tasks', project_id=pid, id=tid)
    require(not store._find(db, 'assignments', project_id=pid, task_id=tid, id=aid),
            '此分工已有派发回执，请回读原分工。')
    prior = _decision(db, scope, aid)
    if request['action'] == 'agent.failed':
        reason = store._text(request, 'reason')
        require(prior and prior['ready'] and prior['owner'] == owner and len(reason) <= 400,
                '请核对本轮派发编号和未派出的依据。')
        plan = dict(prior, ready=False, reason=reason, failed=True)
    else:
        require(not paused and task['status'] == 'running', '请先核对暂停状态和任务。')
        require(not prior, '此编号已有派发决策，先核实原调用和回执，勿重复派发。')
        team = read(db, pid, tid, detailed=False)
        require(team, '旧任务请先按当前范围补充分工计划。')
        host = agent_models.capabilities(db, pid, request['capabilities'])
        reuse, proof = {}, None
        if 'reuse' in request:
            from native_usage import proof as measured
            previous = store._text(request, 'reuse')
            agents = team['agents']
            worker = next((a for a in agents if a['id'] == previous), None)
            require(worker and worker.get('owner') == owner and worker['status'] in ('accepted','rejected')
                    and worker['thread'] and next(a for a in reversed(agents) if a['thread'] == worker['thread']) == worker
                    and not any(_decision(db, scope, key).get('thread') == worker['thread']
                                for key in team.get('awaiting', ())), '请核对同一主控下该对话已交回、空闲的最近一轮分工。')
            reuse = dict(reuse=previous, thread=worker['thread'])
            proof = measured(db, pid, tid, previous)
        plan = dict(agent_models.resolve(pref, host, request, proof), assignment_id=aid, owner=owner, **reuse)
    store.apply_in(db, dict(scope, action='event.record', kind='dialogue.dispatch', evidence=plan))
    return dict(task=tid, dispatch=plan)


def change(db, scope, owner, request, paused, pref=None):
    """Two atomic receipts wrap the existing assignment lifecycle. No synthetic host usage."""
    pid, tid = scope['project_id'], scope['task_id']
    task = store._require(db, 'tasks', project_id=pid, id=tid)
    team = read(db, pid, tid, detailed=False)
    action = request['action']
    if 'status' in request:
        request = dict(request, status=store._text(request, 'status'))
    if action == 'task.extend':
        require(task['status'] == 'running' and type(request['expected_version']) is int and
                task['version'] == request['expected_version'], '仅可为当前运行中的任务补充分工。')
        plan = decide(request, team=team)
        require(plan['required'] and (not team or set(plan['required']) - set(team['required'])),
                '仅能增加尚未要求的角色。')
        store.apply_in(db, dict(scope, action='event.record', kind='dialogue.extend', evidence=plan))
        return task
    if action == 'task.transition':
        if request['status'] == 'paused' and team:
            store._text(request, 'evidence')
        if request['status'] == 'completed' and team and team['required']:
            request = dict(request, evidence=dict(report=store._text(request, 'evidence'),
                                                  basis=store._text(request, 'basis')))
        request.pop('basis', None)
        return store.apply_in(db, dict(scope, **request))['entity']
    thread = store._text(request, 'thread_id')
    leads = {identity(owner)}
    if team and team.get('origin'):
        leads.add(identity(team['origin']))
    if relay_state(db, pid, tid):
        leads.update(identity(json.loads(row[0])['owner']) for row in db.execute(
            "SELECT evidence FROM events WHERE project_id=? AND task_id=? "
            "AND kind IN ('dialogue.native','native.accepted') AND source=?",
            (pid, tid, SOURCE)))
    require(identity(thread) not in leads, '请使用真实子分工的标识。')
    if action in ('assignment.create','agent.start') or request.get('status') == 'active':
        require(not paused, '已全局暂停，不开始新分工。')
    if action in ('assignment.create','agent.start'):
        if team:
            require(all(not a['thread'] or a.get('owner', owner) != owner or
                        a['role'] == request.get('role', 'work') or a['thread'].startswith('/') == thread.startswith('/') for a in team['agents']),
                    '同一主控在本任务内请统一用路径或 UUID 登记，避免同一执行者重复署名。')
        plan = _decision(db, scope, store._text(request, 'assignment_id'))
        if plan:
            require(action == 'agent.start' and plan['owner'] == owner and plan['ready']
                    and plan['fork_turns'] == request.get('fork_turns')
                    and plan['spawn'].get('model') == request.get('model')
                    and plan['spawn'].get('reasoning_effort') == request.get('reasoning')
                    and ('thread' not in plan or plan['thread'] == identity(thread)),
                    '核对同一主控的派发决策与实际请求，受阻或不一致不能确认生效。')
        else:
            require('fork_turns' not in request and (not pref or pref['preference'] == agent_models.DEFAULT_DISPATCH),
                    '请先通过 agent.plan 核对原生派发偏好。')
    if team and (action == 'agent.finish' or action == 'assignment.transition' and request['status'] != 'active'):
        aid = store._text(request, 'assignment_id')
        require(not any(a.get('parent') == aid and a['status'] in PENDING for a in team['agents']),
                '请先回收并裁决全部下级分工。')
    if action in ('assignment.create','assignment.transition'):
        # Legacy receipts have no parent field. Nested dispatch requires agent.start.
        if thread.startswith('/') and thread.count('/') != 2:
            require(action != 'assignment.create', '多级路径须通过 agent.start 提供上级分工编号。')
            if request.get('status') == 'active':
                issued = store._require(db, 'assignments', project_id=pid, task_id=tid,
                                        id=store._text(request, 'assignment_id'))
                require(not store._assignment(issued)['write_paths'], '写入分工须由主控直接派发。')
        # Older clients can report work but untyped entries cannot certify independent checks.
        return store.apply_in(db, dict(scope, **request))['entity']
    require(team, '旧任务请先按当前范围补充分工计划。')
    thread = child_id(thread, owner)
    common = dict(scope, assignment_id=store._text(request, 'assignment_id'), thread_id=thread)
    if action == 'agent.start':
        role = _role(request['role'])
        known = team['kinds']
        default = role_kind(role) if role in ROLES else known.get(role)
        kind = _kind(role, request.get('kind', default), known)
        require(not request.get('write_paths') or role == 'work' or role not in ROLES and kind == 'work',
                '仅执行角色可申请写入范围。')
        require(not request.get('write_paths') or not thread.startswith('/') or thread.count('/') == 2,
                '写入分工须由主控直接派发。')
        worker = _worker(thread, owner)
        require(not any(a['role'] != role and a['thread'] and _worker(a['thread'], a.get('owner', owner)) == worker
                        for a in team['agents']), '同一执行者不能兼任不同角色。')
        links = _relations(request, team['agents'], common['assignment_id'], thread, owner)
        if plan:
            links['dispatch'] = plan
            if 'reuse' in plan:
                previous = store._require(db, 'assignments', project_id=pid, task_id=tid, id=plan['reuse'])
                paths, _ = store._write_paths(dict(write_paths=request.get('write_paths', [])),
                                              store._require(db, 'projects', id=pid))
                require(set(paths) == set(json.loads(previous['write_paths'])), '写入范围已变化，请另行派发。')
        store.apply_in(db, dict(common, action='assignment.create', title=store._text(request, 'title'),
                                model=request.get('model'), reasoning=request.get('reasoning'),
                                write_paths=request.get('write_paths', []), evidence=dict(role=role, kind=kind, **links)))
        status, version, evidence = 'active', 1, '已核对原生分工标识。'
    else:
        status = request['status']
        require(status in ('accepted','rejected'), '请按主控裁决验收或退回。')
        basis = store._text(request, 'basis')
        require(len(basis) <= 200, '检查版本标识过长。')
        version = store.apply_in(db, dict(common, action='assignment.transition', status='returned',
            expected_version=request['expected_version'], evidence=dict(
                basis=basis, report=store._text(request, 'report'))))['entity']['version']
        evidence = store._text(request, 'evidence')
    result = store.apply_in(db, dict(common, action='assignment.transition', status=status,
                           expected_version=version, evidence=evidence))['entity']
    return dict(result, task_version=task['version'])
