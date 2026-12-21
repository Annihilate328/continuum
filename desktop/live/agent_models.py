"""Selections for future conversations. Receipts remain facts, never preferences."""
import creation_contract as contract
import jobs
import oversight
from oversight import require
import store
import retry_policy

KIND = 'dialogue.models'
SOURCE = '本机 · 协作模型'
ROLES = dict(plan='主控与规划', build='制作与修改', test='测试', review='独立验收')
CONTEXT = 'dialogue.context-policy'
DEFAULT_CONTEXT = dict(mode='off', warn=75, at=80)


def check(models):
    require(type(models) is dict and models.keys() == ROLES.keys()
            and all(m in oversight.CHANNELS for m in models.values()), '请逐人选择可用模型。')
    return models


def check_context(value):
    require(type(value) is dict and value.keys() == DEFAULT_CONTEXT.keys()
            and value['mode'] in ('off', 'notice', 'ask', 'auto')
            and type(value['warn']) is int and type(value['at']) is int
            and 1 <= value['warn'] <= value['at'] <= 100, '提醒与交接需为 1 到 100 的整数，提醒不能晚于交接。')
    return value


def selection(events, pid, kind=KIND):
    event = next((e for e in reversed(events) if e['project_id'] == pid and e['kind'] == kind
                  and e['source'] == SOURCE), None)
    key, validate, defaults = ('models', check, contract.DEFAULTS) if kind == KIND else (
        'context', check_context, DEFAULT_CONTEXT)
    return dict(revision=event['id'] if event else 0,
                **{key: validate(event['evidence'][key] if event else defaults).copy()})


def update(path, cmd):
    if 'repair' in cmd:
        with jobs._transaction(path, write=True) as db:
            pid = cmd.get('project_id')
            require(type(pid) is str, '请核对项目。')
            p = store._require(db, 'projects', id=pid)
            require(p['status'] != 'trashed' and p['created_at'] == cmd.get('created_at'), '项目已变化。')
            return retry_policy.update(db, pid, cmd)
    key, validate, kind = ('context', check_context, CONTEXT) if 'context' in cmd else ('models', check, KIND)
    require(set(cmd) == {'project_id', 'created_at', 'revision', key}
            and type(cmd['revision']) is int and type(cmd['project_id']) is str,
            '请重新读取当前项目。')
    chosen = validate(cmd[key])
    pid = cmd['project_id']
    with jobs._transaction(path, write=True) as db:
        p = store._require(db, 'projects', id=pid)
        current = selection(store.read_events(db), pid, kind)
        require(p['status'] != 'trashed' and p['created_at'] == cmd['created_at']
                and cmd['revision'] == current['revision'], '偏好或项目已变化，请刷新后重选。', 'conflict')
        if chosen == current[key]:
            return current
        event = store.apply_in(db, dict(action='event.record', project_id=pid, kind=kind,
                                       source=SOURCE, evidence={key: chosen}))['event']
        return dict(revision=event['id'], **{key: chosen})
