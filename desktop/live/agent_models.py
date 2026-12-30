"""Selections for future conversations. Receipts remain facts, never preferences."""
import re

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
DEFAULT_DISPATCH = dict(model='auto', reasoning_effort='auto')
CATALOG = 'dialogue.capabilities'


def _identifier(value):
    return type(value) is str and re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9./_:+-]{0,95}', value)


def check_dispatch(value, *, partial=False):
    require(type(value) is dict and value.keys() <= DEFAULT_DISPATCH.keys()
            and (partial or value.keys() == DEFAULT_DISPATCH.keys())
            and all(map(_identifier, value.values())), '请分别核对模型标识和推理强度。')
    return value.copy()


DISPATCH = ('dispatch', 'dialogue.agent-policy', SOURCE, check_dispatch, DEFAULT_DISPATCH)


def dispatch(events, pid, *, catalog=False):
    pref = retry_policy.preferences(events, pid, DISPATCH)
    pref['preference'] = pref.pop('dispatch')
    if catalog and pid:
        event = next((e for e in reversed(events) if e['kind'] == CATALOG and e['source'] == SOURCE
                      and e['project_id'] == pid), None)
        if event:
            pref['catalog'] = dict(at=event['recorded_at'], **event['evidence'])
    return pref


def capabilities(db, pid, value):
    """Keep the last host options for the picker. Always recheck the current call."""
    require(type(value) is dict and value.keys() == {'models','allow_model','allow_effort','parent'}
            and type(value['allow_model']) is bool and type(value['allow_effort']) is bool
            and (value['parent'] is None or _identifier(value['parent']))
            and type(value['models']) is dict and len(value['models']) <= 128
            and all(_identifier(m) and type(levels) is list and len(levels) <= 32
                    and all(map(_identifier, levels)) for m, levels in value['models'].items()),
            '请按宿主本轮可用能力和限制核对模型与推理档位。')
    record = db.execute('SELECT * FROM events WHERE project_id=? AND kind=? AND source=? ORDER BY id DESC LIMIT 1',
                        (pid, CATALOG, SOURCE)).fetchone()
    if not record or store._event(record)['evidence'] != value:
        store.apply_in(db, dict(action='event.record', project_id=pid, source=SOURCE, kind=CATALOG, evidence=value))
    return value


def resolve(pref, host, request, proof=None):
    """Return host arguments only when all explicitly requested dimensions can be honored."""
    override = check_dispatch(request.get('override', {}), partial=True)
    choice = check_dispatch(request.get('choice', {}), partial=True)
    selected = pref['preference'] | override
    for key, value in selected.items():
        if value == 'auto':
            selected[key] = choice.get(key, 'inherit')
    explicit = {k:v for k,v in selected.items() if v not in ('auto','inherit')}
    fork = request.get('fork_turns', 'reuse' if 'reuse' in request else 'none')
    require(fork in ('all','none','reuse') and (fork == 'reuse') == ('reuse' in request),
            '请核对独立、继承或复用方式。')
    model, effort = explicit.get('model'), explicit.get('reasoning_effort')
    reason = ''
    budget = {k:request[k] for k in ('remaining','reserve') if k in request}
    require(not budget or len(budget) == 2 and all(type(v) is int and v >= 0 for v in budget.values()),
            '请同时给出本次派发前的可用回合和派发后复测、验收所需回合。')
    if budget and budget['remaining'] <= budget['reserve']:
        reason = '剩余回合无法同时覆盖本次派发和后续必需检查，请保留最佳稿和待办。'
    elif fork == 'reuse':
        if ((model and (proof or {}).get('model') != model)
                or (effort and (proof or {}).get('effort') != effort)):
            reason = '已有对话实报缺失或不匹配，无法确认指定设置。'
    elif fork == 'all' and explicit:
        reason = '完整继承上下文时不能覆盖模型或推理强度。'
    elif model and (not host['allow_model'] or model not in host['models']):
        reason = '宿主未授权指定模型或当前模型不可用。'
    elif effort and (not host['allow_effort'] or effort not in host['models'].get(model or host['parent'], ())):
        reason = '无法核实目标模型支持且允许指定该推理强度。'
    return dict(preference=pref['preference'], scope='global' if pref['inherited'] else 'project',
                revision=pref['revision'], choice=choice, override=override, fork_turns=fork,
                ready=not reason, reason=reason, **budget,
                spawn={} if reason or fork == 'reuse' else dict(fork_turns=fork, **explicit))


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


def context_grant(config, once, confirmed=False):
    """A preference never grants monitoring, creation, approval or message access."""
    threshold = config['at'] if once in (None, 0) else once
    require(type(threshold) is int and 1 <= threshold <= 100, '请指定本轮交接百分比。')
    if config['mode'] == 'off':
        return None
    allowed = once is not None and (config['mode'] == 'auto' or config['mode'] == 'ask' and confirmed)
    return dict(config, warn=min(config['warn'], threshold), at=threshold, permitted=allowed)


def context_reason(config, reading):
    if reading['action'] == 'unavailable':
        return 'unavailable'
    used = reading['used'] * 100
    if used < config['warn'] * reading['window']:
        return 'below'
    if config['mode'] == 'notice' or used < config['at'] * reading['window']:
        return 'notice'
    if not config['permitted']:
        return 'confirm' if config['mode'] == 'ask' else 'permission'
    return 'ready'


def selection(events, pid, kind=KIND):
    event = next((e for e in reversed(events) if e['project_id'] == pid and e['kind'] == kind
                  and e['source'] == SOURCE), None)
    key, validate, defaults = ('models', check, contract.DEFAULTS) if kind == KIND else (
        'context', check_context, DEFAULT_CONTEXT)
    return dict(revision=event['id'] if event else 0,
                **{key: validate(event['evidence'][key] if event else defaults).copy()})


def current_selection(db, pid, kind):
    rows = db.execute('SELECT * FROM events WHERE project_id=? AND kind=? AND source=? ORDER BY id DESC LIMIT 1',
                      (pid, kind, SOURCE))
    return selection([store._event(r) for r in rows], pid, kind)


def update(path, cmd):
    with jobs._transaction(path, write=True) as db:
        return apply_preference(db, cmd)


def apply_preference(db, cmd):
    pid = cmd.get('project_id')
    require(type(pid) is str, '请核对项目。')
    p = store._require(db, 'projects', id=pid)
    require(p['status'] != 'trashed' and p['created_at'] == cmd.get('created_at'), '项目已变化。', 'conflict')
    if 'repair' in cmd:
        return retry_policy.update(db, pid, cmd)
    if 'dispatch' in cmd:
        saved = retry_policy.update(db, pid, cmd, DISPATCH)
        saved['preference'] = saved.pop('dispatch')
        return saved
    key, validate, kind = ('context', check_context, CONTEXT) if 'context' in cmd else ('models', check, KIND)
    require(set(cmd) == {'project_id', 'created_at', 'revision', key} and type(cmd['revision']) is int,
            '请重新读取当前项目。')
    chosen = validate(cmd[key])
    current = current_selection(db, pid, kind)
    require(cmd['revision'] == current['revision'], '偏好已变化，请刷新后重选。', 'conflict')
    if chosen == current[key] and (key != 'context' or current['revision']):
        return current
    event = store.apply_in(db, dict(action='event.record', project_id=pid, kind=kind,
                                   source=SOURCE, evidence={key: chosen}))['event']
    return dict(revision=event['id'], **{key: chosen})
