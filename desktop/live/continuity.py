"""Read a single recovery snapshot. Only an explicit native resume can write.

A paused ledger entry is not execution permission. Never contact the host,
release a reservation, replay a callback or finish a handoff from this module.
"""
from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from uuid import UUID

import jobs
import native_team
import oversight
import roadmap
import store
import workspaces as ws
from oversight import require


def _approval_state(row, now):
    reply = row['reply']
    if row['kind'] != 'host.prompt':
        if not reply:
            return 'pending'
        return ('recorded' if reply['evidence'].get('decision') in ('confirmed', 'declined', 'withdrawn')
                else 'unverified')
    if reply:
        agent = row['evidence'].get('agent')
        if any(r and r['evidence'].get('agent') != agent for r in (reply, row.get('resolved'))):
            return 'unverified'
        decision = reply['evidence'].get('decision')
        if decision == 'expired':
            return 'expired_resolved' if row.get('resolved') else 'expired'
        # A local write to the pipe alone cannot prove what the host did.
        if decision in ('sent_accept', 'sent_decline') and row.get('resolved'):
            return 'resolved'
        return 'withdrawn' if decision == 'withdrawn' else 'unverified'
    try:
        expiry = datetime.fromisoformat(row['evidence']['expires'].replace('Z', '+00:00'))
        return 'expired' if expiry <= now else 'pending'
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return 'unverified'


def _jobs(db, tables, scope, args):
    """Minimize payloads. No usage, work products, approval text or prompts."""
    if 'jobs' not in tables:
        return
    delivery = 'job_delivery' in tables
    receipts = 'job_receipts' in tables
    unsent = jobs.UNSENT if delivery and receipts else '0'
    join = ' LEFT JOIN job_delivery d USING(request_id)' if delivery else ''
    finished = ("(SELECT json_extract(detail,'$.outcome')='completed' AND "
                "NOT coalesce(json_extract(detail,'$.reconciled'),0) FROM job_receipts r "
                "WHERE r.request_id=j.request_id AND r.kind='finished')" if receipts else '0')
    for row in db.execute(f"""SELECT j.project_id,j.task_id,j.request_id,j.status,
        j.turn_id IS NOT NULL AS has_turn,j.thread_id IS NOT NULL AS has_thread,
        ({unsent}) AS unsent,{finished} AS finished
        FROM jobs j {join} WHERE {scope} ORDER BY j.rowid""", args):
        if row['status'] == 'completed' and row['has_turn'] and row['has_thread'] and row['finished']:
            stage = 'completed'
        elif row['status'] == 'failed' and row['unsent']:
            stage = 'unsent'
        elif row['status'] in ('queued', 'starting') and row['unsent']:
            # A live owner may still claim this at any time.
            stage = 'reserved'
        else:
            stage = 'verify'
        yield (row['project_id'], row['task_id']), dict(
            request_id=row['request_id'], status=row['status'], stage=stage)


def _classify(db, task, events, held, paused, now):
    pid, tid = task['project_id'], task['task_id']
    requests = oversight.requests(oversight._DisplayEvents(events))
    approvals = [dict(ref=row['id'], state=_approval_state(row, now)) for row in requests]
    task.update(approvals=approvals, can_resume=False)

    def decision(state, reason, hint):
        task.update(state=state, reason=reason, next=hint)

    kinds = set()
    uid = None
    for event in events:
        kind = event['kind']
        if kind.startswith('creation.'):
            # The same task can have several editions. A discarded draft
            # must not make its interrupted replacement appear resumable.
            if kind == 'creation.start':
                uid = event['uid']
                kinds = {k for k in kinds if not k.startswith('creation.')}
            if event['uid'] != uid:
                continue
            if kind == 'creation.continued':
                kinds.discard('creation.stop')
        kinds.add(kind)
    if task['status'] in ('completed', 'cancelled'):
        # Preserve cancelled as a distinct outcome. Never suggest reopening it.
        if task['status'] == 'completed':
            return decision('completed', '任务已结案', '核对原交付回执，无需重做。')
        return decision('cancelled', '任务已取消', '保留原记录，不可续办。')
    if any(a['state'] in ('expired', 'pending', 'unverified') for a in approvals):
        return decision('pending', '审批超时或送达未确认', '按原请求核对宿主，超时不代表同意或拒绝，不重发。')
    if any(j['stage'] in ('verify', 'reserved') for j in task['jobs']):
        return decision('pending', '执行在途或结果未核实', '核对原请求和宿主回合，不重派或释放占位。')
    finished = {j['request_id'] for j in task['jobs'] if j['stage'] == 'completed'}
    if any(r['kind'] == 'host.prompt' and r['evidence'].get('agent') not in finished for r in requests):
        return decision('pending', '审批缺少对应的执行结果', '宿主已结束请求，仍须核对原回合执行回执。')
    if task['assignments']:
        return decision('pending', '分工仍待回收或裁决', '按原分工编号核实实际停写和结果，不另行派发。')
    if held:
        return decision('pending', '队列或写入仍在途', '核对原队列和写入凭据，不重复执行。')
    transfer = next((e['kind'] for e in reversed(events) if e['kind'] in (
        'native.frozen', 'native.accepted', 'native.released', 'dialogue.frozen', 'dialogue.accepted')), '')
    if transfer.endswith('.frozen'):
        return decision('pending', '主控已停写', '核对原交接票据和接收回执。')
    if any(e['kind'] == 'creation.saving' for e in events):
        return decision('pending', '保存已有意图记录', '按原清单核对目标和回读结果，禁止重复写入。')
    if paused or task['project_status'] != 'active':
        return decision('pending', '全局或项目暂停', '先核对暂停依据和权限。')
    try:
        if 'roadmap.step' in kinds:
            roadmap.guard(db, pid, tid, 'running')
    except store.StoreError:
        return decision('pending', '依赖未核实', '检查计划与前置任务验收。')
    if 'creation.start' in kinds:
        if 'creation.stop' in kinds or 'creation.reject' in kinds:
            return decision('pending', '文件任务已停写或退回', '核对原稿与返工条件，不重新制作。')
        if 'creation.candidate' in kinds:
            return decision('pending', '旧文件候选仅供核对', '核对候选、验收与保存回执。未结案的工作留在 1.4 原环境按原编号收尾。')
        return decision('pending', '制作结果未完整登记', '核对原工具及回合回执，不重新发起制作。')
    if task['jobs']:
        if all(j['stage'] == 'unsent' for j in task['jobs']):
            return decision('resumable', '预留终止且没有发送记录', '原主控先核对停写及剩余额度，再按原任务处理。')
        return decision('resumable', '回合已结束，任务未结案', '回读已有结果并核实验收，无需重做。')
    native = [e for e in events if e['kind'] == 'dialogue.native' and e['source'] == native_team.SOURCE]
    if len(native) == 1 and task['status'] in ('paused', 'running'):
        if task['status'] == 'paused':
            task['can_resume'] = True
            return decision('resumable', '原生任务暂停', '核实暂停原因已解除后，当前主控可按此版本显式恢复。')
        return decision('resumable', '原生任务尚未结案', '当前主控按原编号核实已有成果，只补未完成项。')
    return decision('pending', '待核对原流程', '检查原计划与授权，勿凭状态重新下达。')


def _snapshot(db, project_id, task_id):
    """Same check under a read snapshot or under the resume write lock."""
    clauses, args = [], []
    for key, value in (('project_id', project_id), ('task_id', task_id)):
        if value is not None:
            clauses.append(key + '=?')
            args.append(value)
    scope = ' AND '.join(clauses) or '1'
    tasks = {(r['project_id'], r['task_id']): dict(r, assignments=[], jobs=[])
             for r in db.execute(f"""SELECT * FROM (
                 SELECT t.project_id,t.id AS task_id,t.status,t.version,p.status AS project_status
                 FROM tasks t JOIN projects p ON p.id=t.project_id WHERE p.status!='trashed'
                 ORDER BY t.rowid DESC) WHERE {scope}""", args)}
    if not tasks:
        return []
    for row in db.execute(f"""SELECT project_id,task_id,id FROM assignments WHERE {scope}
                              AND status IN ('issued','active','returned')""", args):
        task = tasks.get((row['project_id'], row['task_id']))
        if task:
            task['assignments'].append(row['id'])
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for pair, job in _jobs(db, tables, scope, args):
        if pair in tasks:
            tasks[pair]['jobs'].append(job)
    held = set()
    for table, state in (('publications', 'held'), ('dispatch_queue', 'waiting')):
        if table in tables:
            held.update(tuple(row) for row in db.execute(
                f'SELECT project_id,task_id FROM {table} WHERE state=? AND {scope}', [state, *args]))
    # Avoid loading file manifests, chat transcripts or unrelated event evidence.
    history = defaultdict(list)
    for row in db.execute(f"""SELECT id,project_id,task_id,kind,source,
            CASE WHEN kind LIKE 'creation.%' THEN json_extract(evidence,'$.uid') END AS uid,
            CASE WHEN kind IN ('host.prompt','host.reply','host.resolved','approval.receipt')
                 THEN evidence END AS evidence
            FROM events WHERE {scope} AND kind IN (
              'host.prompt','host.reply','host.resolved','approval.open','approval.receipt','host.request',
              'native.frozen','native.accepted','native.released','dialogue.native',
              'dialogue.frozen','dialogue.accepted','roadmap.step','creation.saving',
              'creation.start','creation.stop','creation.reject','creation.continued','creation.candidate') ORDER BY id""", args):
        pair = (row['project_id'], row['task_id'])
        if pair in tasks:
            history[pair].append(dict(row, evidence=json.loads(row['evidence'] or '{}')))
    events = store.Events(store._event(r) for r in db.execute(
        "SELECT * FROM events WHERE kind='control.global' ORDER BY id DESC LIMIT 1"))
    events.settings = store.console_settings(db)
    paused = oversight.global_hold(events)['paused']
    now = datetime.now(timezone.utc)
    for pair, task in tasks.items():
        _classify(db, task, history[pair], pair in held, paused, now)
    return list(tasks.values())


def _ledger(path):
    path = Path(path).absolute()
    require(path.resolve() == path, '登记库不可经由链接访问。')
    ws.safe(path, limit=1024**3)


def report(path, *, project_id=None, task_id=None):
    """Read-only even when there are abandoned reservations or no ledger."""
    require(task_id is None or project_id, '任务编号须与项目编号一起指定。', 'invalid')
    items = []
    if os.path.lexists(path):
        _ledger(path)
        with jobs._transaction(path) as db:
            if store._schema(db):
                items = _snapshot(db, project_id, task_id)
    counts = Counter(item['state'] for item in items)
    return dict(counts={s: counts[s] for s in ('completed', 'pending', 'resumable', 'cancelled')},
                items=items)


def resume(path, project_id, task_id, expected_version):
    """Explicit native-only transition. No new task, host call or activation."""
    for value in (project_id, task_id):
        require(type(value) is str and value and value.strip() == value and '\0' not in value,
                '请按原记录指定项目和任务。', 'invalid')
    owner, server_project = native_team.actor()
    require(owner and str(UUID(owner)) == owner, '请在当前主控对话内恢复。')
    require(type(expected_version) is int and expected_version >= 1, '请指定原任务版本。', 'invalid')
    _ledger(path)
    with jobs._transaction(path, write=True) as db:
        scope = dict(project_id=project_id, task_id=task_id)
        task = store._require(db, 'tasks', project_id=project_id, id=task_id)
        rows = db.execute("""SELECT evidence FROM events WHERE project_id=? AND task_id=?
                            AND kind='dialogue.native' AND source=? LIMIT 2""",
                          (project_id, task_id, native_team.SOURCE)).fetchall()
        origin = json.loads(rows[0][0]) if len(rows) == 1 else {}
        require(origin.get('owner') and origin.get('server_project') == server_project and
                native_team.controller(db, project_id, task_id, origin['owner']) == owner,
                '只有当前原生主控能恢复任务，冻结时必须先核实接管回执。')
        require(task['version'] == expected_version, '版本已变化，请回读原任务，未重复恢复。', 'conflict')
        current = _snapshot(db, project_id, task_id)
        require(len(current) == 1 and current[0]['can_resume'], '存在未决事项或任务未暂停，请重新核对。')
        result = store.apply_in(db, dict(scope, source=native_team.SOURCE, action='task.transition',
                                expected_version=expected_version, status='running',
                                evidence='当前主控显式恢复原任务，未派发或重放操作。'))
        return dict(scope, status='running', version=result['entity']['version'], receipt=result['event']['id'])
