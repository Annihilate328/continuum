"""Plan native collaboration. A plan cannot launch workers or certify their output."""
from contextvars import ContextVar
import json
import os
import re
from uuid import UUID

import store
import work_profile
from oversight import require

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


def decide(request):
    """The lead assesses the actual scope, not keywords in user-controlled goal text."""
    if 'profile' in request or 'reason' in request:
        key = store._text(request, 'profile')
        reason = store._text(request, 'reason')
        require(key in PROFILES and len(reason) <= 400, '请核对任务分类，并在 400 字内说明分工依据。')
    else:
        key, reason = 'complex', '未提供任务分类，先安排独立验收。'
    label, required = PROFILES[key]
    return dict(profile=key, label=label, reason=reason, required=list(required))


def instruction(plan, *, resumed=None):
    if not plan:
        return {}
    if resumed:
        note = ('该任务已结束，不再派发。' if resumed in ('completed', 'cancelled')
                else '先回读分工与回执，核对暂停状态、现有额度和实际缺口。不得重复派发。')
        return dict(plan=plan, next=note)
    todo = plan['required']
    order = '、'.join(ROLES[k] for k in todo)
    if set(todo) - CHECKS and set(todo) & CHECKS:
        order = ('、'.join(ROLES[k] for k in todo if k not in CHECKS)
                 + '，回收并固定版本后再派' + '、'.join(ROLES[k] for k in todo if k in CHECKS))
    return dict(plan=plan, next=('请用宿主的子 Agent 工具按依赖派发 ' + order
                                 + '。按真实回执登记。受限时保留待验收状态并记录原因。'
                                 if todo else '主控直接核验。范围扩大时重新评估。'))


CHECKS = {'review', 'security', 'test'}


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


def state(history, assignments):
    """Derive missing roles from the ledger. Old native tasks keep their original contract."""
    native = next((e for e in history if e['kind'] == 'dialogue.native' and e['source'] == SOURCE), None)
    if not native:
        return None
    leads = {identity(native['evidence']['owner'])}
    leads.update(identity(e['evidence']['owner']) for e in history
                 if e['kind'] == 'native.accepted' and e['source'] == SOURCE)
    plans = [native['evidence']['plan']] if 'plan' in native['evidence'] else []
    roles, starts, receipts, ended, rejected = {}, {}, {}, {}, {}
    cutoff, limit, retries = 0, '', 0
    running = False
    for event in history:
        kind, aid, status = event['kind'], event['assignment_id'], event['status']
        note = event['evidence']
        if kind == 'dialogue.extend' and event['source'] == SOURCE:
            plans.append(note)
            cutoff = event['id']
        if kind in ('task.transition','task.correct'):
            running = status == 'running'
        if kind == 'task.correct':
            cutoff = event['id']
        if kind == 'task.transition':
            limit = note if status == 'paused' and isinstance(note, str) else ''
        if kind == 'assignment.create':
            role = note.get('role') if isinstance(note, dict) and event['source'] == SOURCE else None
            roles[aid] = role if isinstance(role, str) and role in ROLES else 'work'
            starts[aid] = event['id']
        if kind == 'assignment.transition':
            if status == 'returned' and event['source'] == SOURCE and isinstance(note, dict):
                receipts[aid] = note
            if status == 'rejected':
                retries += 1
                rejected[roles.get(aid, "work")] = event["id"]
            if status == 'accepted' and event['source'] == SOURCE and isinstance(note, str) and note.strip():
                ended[aid] = event['id']
            if status == 'rejected' or roles.get(aid, 'work') not in CHECKS and status in ('accepted', 'cancelled'):
                cutoff = event['id']
    if not plans:
        return None
    required = list(dict.fromkeys(k for plan in plans for k in plan['required']))
    done, agents, identities = {}, [], {}
    for a in assignments:
        aid = a['id']
        role = roles.get(aid, 'work')
        thread = a['thread_id']
        status = a['status']
        receipt = receipts.get(aid, {})
        basis = receipt.get('basis')
        agents.append(dict(id=aid, role=role, label=ROLES[role], thread=thread, status=status,
                           version=a['version'], basis=basis))
        if not thread:
            continue
        key = identity(thread)
        identities.setdefault(key, set()).add(role)
        if ended.get(aid, 0) <= rejected.get(role, 0):
            continue
        if (status != 'accepted' or not ended.get(aid) or not isinstance(basis, str) or not basis.strip()
                or not isinstance(receipt.get('report'), str) or not receipt['report'].strip()):
            continue
        if role in CHECKS and (a['write_paths'] or starts.get(aid, 0) <= cutoff):
            continue
        if key not in leads and ended[aid] > done.get(role, (0,))[0]:
            done[role] = (ended[aid], basis, key)
    # A worker may retest the same role, but cannot sign for multiple roles.
    valid = {k: v for k, v in done.items() if len(identities[v[2]]) == 1}
    basis = max((v for k, v in valid.items() if k in CHECKS), default=(0, None))[1]
    missing = [k for k in required if k not in valid or k in CHECKS and valid[k][1] != basis]
    pending = any(a['status'] in ('issued','active','returned') for a in agents)
    extra = {}
    if agents:
        upstream = [a for a in agents if a['role'] not in CHECKS and a['status'] in ('issued','active','returned')]
        stale = [a['id'] for a in agents if a['role'] in CHECKS and a['status'] in ('accepted','active','returned')
                 and starts.get(a['id'], 0) <= cutoff]
        hint = ''
        if upstream and set(required) & CHECKS:
            hint = '先回收上游并固定版本。可准备检查条件，暂缓最终验收。'
        elif set(missing) - CHECKS:
            hint = '先核实缺失的上游成果和退回依据，固定版本后再验收。'
        elif stale and set(missing) & CHECKS:
            hint = '有检查早于最近的变更或上游裁决。核实在途回执，只补当前版本的必要缺口。'
        elif retries and missing:
            hint = '先按原条件核实退回原因和修复证据，再补独立检查。'
        extra['profile'] = dict(registered_us=work_profile.registrations(history, agents),
                                before_cutoff=stale, hint=hint if running and not limit else '')
    return dict(plans=plans, required=required, missing=missing, agents=agents, basis=basis, **extra,
                pending=pending, restriction=limit, rejections=retries,
                ready=not (missing or pending or limit))


def read(db, pid, tid, events=None):
    args = (pid, tid)
    if events is None:
        events = [store._event(r) for r in db.execute(
            'SELECT * FROM events WHERE project_id=? AND task_id=? ORDER BY id', args)]
    rows = [store._assignment(r) for r in db.execute(
        'SELECT * FROM assignments WHERE project_id=? AND task_id=? ORDER BY rowid', args)]
    return state(events, rows)


def closure(db, command, events):
    if not any(e['kind']=='dialogue.native' for e in events):
        return
    team = read(db, command['project_id'], command['task_id'], events)
    if team is None:
        return
    owner = next(e['evidence']['owner'] for e in events
                 if e['kind'] == 'dialogue.native' and e['source'] == SOURCE)
    owner = controller(db, command['project_id'], command['task_id'], owner)
    require(owner and actor()[0] == owner, '原生任务需由当前主控结案。')
    require(team['ready'], '尚未完成独立验收，请核对分工、版本、退回和暂停原因。'
            + '、'.join(ROLES[k] for k in team['missing']))
    if team['required']:
        evidence = command.get('evidence')
        require(command['source'] == SOURCE and type(evidence) is dict and team['basis']
                and evidence.get('basis') == team['basis'] and store._text(evidence, 'report'),
                '请由原对话按独立检查通过的版本结案。')


def change(db, scope, owner, request, paused):
    """Two atomic receipts wrap the existing assignment lifecycle. No synthetic host usage."""
    pid, tid = scope['project_id'], scope['task_id']
    task = store._require(db, 'tasks', project_id=pid, id=tid)
    team = read(db, pid, tid)
    action = request['action']
    if 'status' in request:
        request = dict(request, status=store._text(request, 'status'))
    if action == 'task.extend':
        require(task['status'] == 'running' and type(request['expected_version']) is int and
                task['version'] == request['expected_version'], '仅可为当前运行中的任务补充分工。')
        plan = decide(request)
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
    if relay_state(db, pid, tid):
        leads.update(identity(json.loads(row[0])['owner']) for row in db.execute(
            "SELECT evidence FROM events WHERE project_id=? AND task_id=? "
            "AND kind IN ('dialogue.native','native.accepted') AND source=?",
            (pid, tid, SOURCE)))
    require(identity(thread) not in leads, '请使用真实子分工的标识。')
    if action in ('assignment.create','agent.start') or request.get('status') == 'active':
        require(not paused, '已全局暂停，不开始新分工。')
    if action in ('assignment.create','assignment.transition'):
        # Older clients can report work but untyped entries cannot certify independent checks.
        return store.apply_in(db, dict(scope, **request))['entity']
    require(team, '旧任务请先按当前范围补充分工计划。')
    thread = child_id(thread, owner)
    common = dict(scope, assignment_id=store._text(request, 'assignment_id'), thread_id=thread)
    if action == 'agent.start':
        role = store._text(request, 'role')
        require(role in ROLES and (role == 'work' or not request.get('write_paths')),
                '仅执行角色可申请写入范围。')
        require(not any(a['thread'] and identity(a['thread']) == thread and a['role'] != role
                        for a in team['agents']), '同一执行者不能兼任不同角色。')
        require(not any(a['id'] == common['assignment_id'] for a in team['agents']),
                '分工编号已使用，请回读原分工。')
        store.apply_in(db, dict(common, action='assignment.create', title=store._text(request, 'title'),
                                model=request.get('model'), reasoning=request.get('reasoning'),
                                write_paths=request.get('write_paths', []), evidence=dict(role=role)))
        return store.apply_in(db, dict(common, action='assignment.transition', status='active',
                                      expected_version=1, evidence='已核对原生分工标识。'))['entity']
    require(request['status'] in ('accepted','rejected'), '请按主控裁决验收或退回。')
    basis = store._text(request, 'basis')
    require(len(basis) <= 200, '检查版本标识过长。')
    returned = store.apply_in(db, dict(common, action='assignment.transition', status='returned',
        expected_version=request['expected_version'], evidence=dict(
            basis=basis, report=store._text(request, 'report'))))['entity']
    return store.apply_in(db, dict(common, action='assignment.transition', status=request['status'],
        expected_version=returned['version'], evidence=store._text(request, 'evidence')))['entity']
