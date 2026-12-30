"""One immutable repair budget per task. Preferences never dispatch work."""
import json
import re
import time

import creation_contract as contract
import creation_versions as versions
import oversight
from oversight import require
import store

KIND = 'dialogue.repair'
DEFAULT = dict(checks=4, after=2, pause=3, audits=1, mode='auto', model='review',
               early=True, turns=10, minutes=0)
RANGES = dict(checks=(1, 12), after=(1, 12), pause=(1, 12), audits=(0, 12),
              turns=(2, 48), minutes=(0, 1440))


def validate(value):
    require(type(value) is dict and value.keys() == DEFAULT.keys()
            and all(type(value[k]) is int and low <= value[k] <= high for k, (low, high) in RANGES.items())
            and type(value['early']) is bool and value['mode'] in ('auto', 'agent', 'blind')
            and value['model'] in ('review', *oversight.CHANNELS), '请核对纠错策略中的范围、评审方式和模型。')
    require(not value['audits'] or value['after'] < value['pause'],
            '独立评审应早于人工暂停。只需人工审核时请关闭独立评审。')
    return value.copy()


REPAIR = ('repair', KIND, '本机 · 自主纠错', validate, DEFAULT)


def preferences(events, pid, spec=REPAIR):
    """One revision pair for a console default and an optional project override."""
    key, kind, source, check, default = spec
    revision, raw = getattr(events, 'settings', {}).get(kind, (0, None))
    shared = check(json.loads(raw) if raw else default)
    event = next((e for e in reversed(events) if e['project_id'] == pid and e['kind'] == kind
                  and e['source'] == source), None)
    local = event and event['evidence'][key]
    result = dict(shared=shared, inherited=local is None, revision=[revision, event['id'] if event else 0])
    result[key] = check(local) if local is not None else shared.copy()
    if spec == REPAIR:
        result.update(defaults=DEFAULT, ranges=RANGES)
    return result


def current_settings(db, pid, spec):
    """Saving one preference only needs the last matching row and the global revisions."""
    _, kind, source, *_ = spec
    events = store.Events(store._event(r) for r in db.execute(
        'SELECT * FROM events WHERE project_id=? AND kind=? AND source=? ORDER BY id DESC LIMIT 1',
        (pid, kind, source)))
    events.settings = store.console_settings(db)
    return preferences(events, pid, spec)


def update(db, pid, cmd, spec=REPAIR):
    key, kind, source, check, _ = spec
    require(cmd.keys() == {'project_id','created_at','revision','scope',key}
            and cmd['scope'] in ('project','global') and type(cmd['revision']) is list
            and all(type(i) is int for i in cmd['revision']), '请重新读取协作设置。')
    current = current_settings(db, pid, spec)
    require(current['revision'] == cmd['revision'], '协作设置已被更新，请刷新后再保存。', 'conflict')
    if cmd['scope'] == 'global':
        chosen = check(cmd[key])
        if chosen == current['shared']:
            return current
        db.execute('CREATE TABLE IF NOT EXISTS console_settings('
                   'key TEXT PRIMARY KEY, revision INTEGER NOT NULL, value INTEGER NOT NULL)')
        db.execute('INSERT OR REPLACE INTO console_settings VALUES (?,?,?)',
                   (kind, current['revision'][0] + 1, json.dumps(chosen)))
    else:
        chosen = None if cmd[key] is None else check(cmd[key])
        if chosen == (None if current['inherited'] else current[key]):
            return current
        store.apply_in(db, dict(action='event.record', project_id=pid, kind=kind,
                                source=source, evidence={key: chosen}))
    return current_settings(db, pid, spec)


def history(steps):
    """Keep only the digest, outcome and short explanation. Full reports stay in the ledger."""
    group = steps['start']
    check = steps.get('review') or steps.get('test') or {}
    point = steps['candidate'].get('checkpoint', {})
    run = steps.get('verification', {})
    audit = steps.get('audit')
    rejected = failed(steps)
    if group.get('contract') not in contract.EVIDENCE:
        # Earlier ledgers hashed every unsuccessful run/checkpoint as a failure.
        rejected = rejected or bool(point) or run.get('passed') is False
    extra = {}
    if group.get('contract') in contract.RETEST:
        extra['observations'] = contract.observations(steps)
        if group.get('feedback', {}).get('investigation'):
            extra['investigation'] = group['feedback']['investigation']
    return group.get('history', []) + [dict(uid=group['uid'], digest=steps['candidate']['digest'], **extra,
        summary=steps['candidate'].get('summary', '')[:180], issue=check.get('summary', point.get('evidence', ''))[:240],
        failed=rejected, passed=run.get('passed'), audit=audit and audit['summary'][:180])]


def check_outcome(steps):
    candidate = steps['candidate']
    point = candidate.get('checkpoint')
    run = point or steps.get('verification')
    if not run or (not point and run.get('passed') is True):
        return None
    if not point and run.get('digest') != candidate['digest']:
        return 'unconfirmed'
    # A trusted custom verifier returns a boolean, without a suite runner.
    custom = not point and not steps['start'].get('run_tests') and not run.get('runner')
    if run.get('passed') is False and (custom or run.get('outcome') == 'failed') and run.get('evidence', '').strip():
        return 'failed'
    return 'unconfirmed'


def failed(steps):
    return (check_outcome(steps) == 'failed' or
            any(steps.get(k, {}).get('verdict') == 'revise' for k in ('test', 'review')))


def repair_cost(steps):
    return 3 if steps['start'].get('run_tests') or steps.get('test', {}).get('verdict') == 'revise' else 2


TRACKING = ('issue_id', 'progress', 'finding', 'exclusion', 'reopen')


def attempts(group):
    # The investigation sent with a build belongs to the resulting candidate.
    for item in group.get('history', []):
        check = item.get('investigation', {})
        if check.get('issue_id'):
            yield item['uid'], check
    current = group.get('feedback', {}).get('investigation', {})
    if current.get('issue_id'):
        yield group['uid'], current


def investigation(group, args):
    """Require an explicit link. Never infer cause or progress from a renamed observation."""
    check = {key: args.get(key, '').strip() for key in ('hypothesis', 'probe')}
    require(group.get('contract') in contract.RETEST and all(0 < len(v) <= 600 for v in check.values()),
            '请同时说明可证伪的假设与区分原因的检查，各不超过 600 字。')
    if not any(k in args for k in TRACKING):
        return check
    extra = {k: args[k].strip() for k in TRACKING if k in args}
    key = extra.get('issue_id', '')
    require(re.fullmatch(r'[\w.-]{1,64}', key) and all(0 < len(v) <= 600 for v in extra.values()),
            '请提供本任务内的固定问题编号，限 64 个字母、数字、点、横线或下划线。各说明最多 600 字。')
    previous = [(uid, c) for uid, c in attempts(group) if c['issue_id'] == key]
    if not previous:
        require(set(extra) == {'issue_id'}, '本任务内尚无该编号的尝试，不能附加上轮判断。')
    else:
        uid = previous[-1][0]
        require(extra.get('progress') in ('same', 'partial', 'regression', 'unknown') and extra.get('finding'),
                '请用 progress 和 finding 说明上次尝试的实际变化与依据。')
        require('exclusion' not in extra or extra['progress'] != 'unknown', '证据不足不能排除假设。')
        extra['compares'] = uid
        # An exclusion applies to the *previous* hypothesis, never the proposed replacement.
        excluded = set()
        prior = None
        for _, item in previous:
            if item.get('exclusion'):
                excluded.add(prior)
            if item.get('reopen'):
                excluded.discard(item['hypothesis'])
            prior = item['hypothesis']
        if extra.get('exclusion'):
            excluded.add(prior)
        if check['hypothesis'] in excluded:
            require(extra.get('reopen'), '该编号下此假设已明确排除。请换方向或用 reopen 给出新依据。')
    return dict(check, **extra)


def reassess(steps):
    """Compare reported facts only. Text overlap never authorizes a retry or a diagnosis."""
    group = steps['start']
    if group.get('contract') not in contract.RETEST:
        return {}
    current = contract.observations(steps)
    links = [dict(issue_id=c['issue_id'], uid=uid, **{k: c[k] for k in ('compares', 'progress') if k in c})
             for uid, c in attempts(group)]
    if not current and not links and not group.get('feedback', {}).get('investigation'):
        return {}
    prior = group.get('history', [])
    matches = []
    for h in prior:
        for earlier in h.get('observations', []):
            for observation in current:
                if all(earlier[k] == observation[k] for k in ('trigger', 'expected')):
                    matches.append(dict(uid=h['uid'], same_result=earlier['observed'] == observation['observed']))
    last = group.get('feedback', {}).get('investigation')
    same = bool(last and any(
        c.get('hypothesis') == last.get('hypothesis') and c.get('issue_id') == last.get('issue_id')
        for c in (h.get('investigation', {}) for h in prior)))
    return dict(matched=matches, same_hypothesis=same, previous_check=last, links=links)


def decision(steps, left):
    group = steps['start']
    rule = group.get('repair')
    if not rule or 'candidate' not in steps:
        return {}
    prior = group.get('history', [])
    rejected = failed(steps)
    audits = sum(bool(a['audit']) for a in prior) + int('audit' in steps)
    failures = sum(a['failed'] for a in prior[1:]) + int(bool(prior) and rejected)
    streak = int(bool(prior) and rejected and 'audit' not in steps)
    if streak:
        for item in reversed(prior[1:]):
            if item['audit'] or not item['failed']:
                break
            streak += 1
    result = dict(revisions=len(prior), failures=failures, streak=streak, audits=audits, remaining=left,
                  pause=rule['pause'], after=rule['after'], max_audits=rule['audits'])
    if 'saving' in steps or 'saved' in steps or 'reviewed' in versions.checks(steps).values():
        return result
    if group.get('deadline') and time.time() >= group['deadline']:
        return dict(result, manual='已达任务时限，保留本轮结果。')
    if any(steps.get(k, {}).get('verdict') == 'blocked' for k in ('test', 'review')):
        return dict(result, manual='检查受阻，需要人工核实。')
    checkpoint = bool(steps['candidate'].get('checkpoint'))
    if checkpoint and not group.get('fix'):
        return dict(result, manual='自检耗尽，保留修复底稿。本轮未授权返工。')
    if check_outcome(steps) == 'unconfirmed':
        result['unconfirmed'] = True
    if not group.get('fix') or not (rejected or result.get('unconfirmed')):
        return result
    cost = result['repair_cost'] = repair_cost(steps)
    if failures >= rule['pause'] or len(prior) >= rule['pause']:
        return dict(result, manual='返工已达人工审核阈值。')
    if 'audit' in steps and steps['audit']['verdict'] != 'revise':
        return dict(result, manual='独立评审未确认可继续的修复方向。')
    repeated = rejected and rule['early'] and any(
        a['failed'] and a['digest'] == steps['candidate']['digest'] for a in prior)
    audit_left = 'audit' not in steps and audits < rule['audits']
    due = rejected and audit_left and (checkpoint or streak >= rule['after'] or repeated)
    if rejected and audit_left:
        result['audit_repair_cost'] = cost + 1
        # Compare another rejection at the same stage, never grant an early audit.
        # A tester rejection happens before the final acceptance turn.
        same_stage = 1 + int('test' in steps) + int('review' in steps)
        if (not due and len(prior) + 1 < rule['pause'] and streak + 1 >= rule['after']
                and left >= cost + 1 and left - same_stage < cost + 1):
            result['audit_at_risk'] = True
    if repeated and not due and 'audit' not in steps:
        return dict(result, manual='重复提交未通过的版本，已暂停以避免空转。')
    if left < cost + int(due):
        if left >= 1 and versions.reviewable_previous(steps):
            return dict(result, review_only=True)
        return dict(result, manual='剩余回合不足以完成修复、必要复测和验收。')
    return dict(result, needs_audit=due, repeated=repeated)
