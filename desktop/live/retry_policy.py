"""One immutable repair budget per task. Preferences never dispatch work."""
import json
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


def preferences(events, pid):
    revision, raw = getattr(events, 'settings', {}).get(KIND, (0, None))
    shared = validate(json.loads(raw) if raw else DEFAULT)
    event = next((e for e in reversed(events) if e['project_id'] == pid and e['kind'] == KIND
                  and e['source'] == '本机 · 自主纠错'), None)
    local = event and event['evidence']['repair']
    return dict(shared=shared, repair=validate(local) if local else shared.copy(), inherited=local is None,
                revision=[revision, event['id'] if event else 0], defaults=DEFAULT, ranges=RANGES)


def update(db, pid, cmd):
    require(cmd.keys() == {'project_id','created_at','revision','scope','repair'}
            and cmd['scope'] in ('project','global') and type(cmd['revision']) is list
            and all(type(i) is int for i in cmd['revision']), '请重新读取纠错策略。')
    current = preferences(store.read_events(db), pid)
    require(current['revision'] == cmd['revision'], '纠错策略已被更新，请刷新后再保存。', 'conflict')
    if cmd['scope'] == 'global':
        chosen = validate(cmd['repair'])
        if chosen == current['shared']:
            return current
        db.execute('CREATE TABLE IF NOT EXISTS console_settings('
                   'key TEXT PRIMARY KEY, revision INTEGER NOT NULL, value INTEGER NOT NULL)')
        db.execute('INSERT OR REPLACE INTO console_settings VALUES (?,?,?)',
                   (KIND, current['revision'][0] + 1, json.dumps(chosen)))
    else:
        chosen = None if cmd['repair'] is None else validate(cmd['repair'])
        if chosen == (None if current['inherited'] else current['repair']):
            return current
        store.apply_in(db, dict(action='event.record', project_id=pid, kind=KIND,
                                source='本机 · 自主纠错', evidence=dict(repair=chosen)))
    return preferences(store.read_events(db), pid)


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


def reassess(steps):
    """Compare reported facts only. Text overlap never authorizes a retry or a diagnosis."""
    group = steps['start']
    if group.get('contract') not in contract.RETEST:
        return {}
    current = contract.observations(steps)
    if not current:
        return {}
    prior = group.get('history', [])
    matches = []
    for h in prior:
        for earlier in h.get('observations', []):
            for observation in current:
                if all(earlier[k] == observation[k] for k in ('trigger', 'expected')):
                    matches.append(dict(uid=h['uid'], same_result=earlier['observed'] == observation['observed']))
    hypothesis = group.get('feedback', {}).get('investigation', {}).get('hypothesis')
    same = bool(hypothesis and any(
        h.get('investigation', {}).get('hypothesis') == hypothesis for h in prior))
    return dict(matched=matches, same_hypothesis=same,
                previous_check=group.get('feedback', {}).get('investigation'))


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
