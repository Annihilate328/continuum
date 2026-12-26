"""Local global dispatch hold. This never interrupts or starts a host turn."""
from uuid import uuid4

import oversight
import store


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
