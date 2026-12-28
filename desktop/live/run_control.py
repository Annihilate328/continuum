"""Global and project dispatch controls. Neither starts nor interrupts a host turn."""
from pathlib import Path
from uuid import uuid4

import oversight
import store


def project_state(events, project):
    """Project version and global revision are separate optimistic locks."""
    hold = oversight.global_hold(events)
    history = []
    for event in oversight.relevant(events, 'project.transition', project['id']):
        body = event.get('evidence')
        if event.get('status') not in ('active', 'paused'):
            continue
        reason = body.get('reason') if isinstance(body, dict) else body
        history.append(dict(paused=event['status']=='paused', at=event['recorded_at'],
                            reason=reason[:1200] if isinstance(reason, str) else ''))
    return dict(scope='project', paused=project['status']=='paused', revision=project['version'],
                globalPaused=hold['paused'], globalRevision=hold['revision'], history=history)


def change_project(path, command):
    """Use the same versioned project transition checked by the dispatcher."""
    require = oversight.require
    fields = {'action','project_id','created_at','revision','global_revision','reason'}
    require(type(command) is dict and set(command)==fields, '项目控制字段无效', 'invalid')
    pid, reason, action = (command[k] for k in ('project_id','reason','action'))
    for field in ('project_id', 'created_at'):
        value = command[field]
        require(type(value) is str and value and value.strip()==value and '\0' not in value,
                '项目标识无效', 'invalid')
    require(action in ('pause','resume'), '项目操作无效', 'invalid')
    require(type(reason) is str and 0 < len(reason.strip()) <= 1200 and '\0' not in reason,
            '请填写不超过 1200 字的原因', 'invalid')
    for field, minimum in (('revision',1),('global_revision',0)):
        require(type(command[field]) is int and command[field] >= minimum, '控制版本无效', 'invalid')
    require(Path(path).is_file(), '请先登记本机项目')

    def validate(db):
        project = db.execute('SELECT status,created_at FROM projects WHERE id=?', (pid,)).fetchone()
        require(project and project['status'] in ('active','paused'), '只能控制本机项目')
        require(project['created_at']==command['created_at'], '项目已变化，请重新打开', 'conflict')
        hold = oversight.global_hold(store.read_events(db))
        require(hold['revision']==command['global_revision'], '全局派发已变化，请刷新后重试', 'conflict')
        require(action!='resume' or not hold['paused'], '全局派发已暂停，请先在运行总览恢复')

    result = store.apply(path, dict(action='project.transition', project_id=pid,
        expected_version=command['revision'], status='paused' if action=='pause' else 'active',
        evidence=dict(reason=reason.strip()), source='工作台 · 项目派发'), validate=validate)
    return dict(scope='project', project=pid, paused=result['entity']['status']=='paused',
                revision=result['entity']['version'], at=result['event']['recorded_at'])


def state(data):
    """Read raw observer.snapshot data; retained settings may outlive event history."""
    events = data['events']
    hold = oversight.global_hold(events)
    history = []
    for event in events:
        if event['kind'] != 'control.global':
            continue
        body = event['evidence']
        history.append(dict(paused=body['paused'], revision=event['id'],
                            at=event['recorded_at'], reason=body.get('reason', '')))
    latest = next((item for item in reversed(history) if item['revision'] == hold['revision']), None)
    return dict(hold, scope='global', at=latest['at'] if latest else None, history=history)


def change(path, command):
    """Versioned local hold only. Caller must authenticate the viewer request."""
    def require(test, message, code='invalid'):
        if not test:
            raise store.StoreError(code, message)

    require(type(command) is dict and set(command) == {'action', 'project_id', 'revision', 'reason'},
            '控制字段无效')
    action, pid, revision, reason = (command[k] for k in ('action', 'project_id', 'revision', 'reason'))
    require(type(action) is str and action in ('pause', 'resume'), '控制操作无效')
    require(type(pid) is str and pid == pid.strip() and bool(pid) and '\0' not in pid, '项目编号无效')
    require(type(revision) is int and revision >= 0, '控制版本无效')
    require(type(reason) is str and bool(reason.strip()) and '\0' not in reason
            and len(reason) <= 1200, '请填写不超过 1200 字的原因')
    # Do not create a database or accept a linked read-only project as a write target.
    data = store.snapshot(path)
    require(any(p['id'] == pid and p['status'] in ('active', 'paused') for p in data['projects']),
            '只能操作本机登记的项目', 'blocked')
    current = state(data)
    require(current['revision'] == revision, '控制记录已变化，请刷新后核对', 'conflict')
    paused = action == 'pause'
    require(current['paused'] != paused, '控制状态已变化，请刷新后核对', 'conflict')
    # record() checks the revision again inside its write transaction. The project
    # can be paused independently. No task or host state is changed here.
    result = oversight.record(path, dict(project_id=pid, task_id=None, kind='control.global',
        request_id=str(uuid4()), revision=revision, evidence=dict(paused=paused, reason=reason.strip())))
    return dict(paused=paused, revision=result['event']['id'], at=result['event']['recorded_at'])
