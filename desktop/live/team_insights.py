"""Read-only, within-project comparisons. Never use a requested or registered model."""
from collections import Counter, defaultdict
from statistics import median
from pathlib import PurePath

import creation_contract as contract
import oversight

MIN_TASKS = 3
ROLES = ('build', 'test', 'review')
SOURCE = '原对话 · 文件协作'


def _integer(value):
    return type(value) is int and 0 <= value <= 2**53 - 1


def _measured(job):
    if (not job or not job.get('result') or job.get('status') != 'completed' or
            not job.get('turn_id') or not job.get('thread_id')):
        return False
    receipts = job.get('receipts', {})
    thread, finish = receipts.get('thread', {}), receipts.get('finished', {})
    return (thread.get('model') in oversight.CHANNELS and thread.get('provider') == 'openai'
            and thread.get('effort') == 'high' and finish.get('outcome') == 'completed'
            and not finish.get('reconciled') and _integer(finish.get('duration_ms'))
            and all(_integer(job.get(k)) for k in ('used', 'input_tokens', 'output_tokens', 'cached'))
            and job['used'] == job['input_tokens'] + job['output_tokens'])


def _samples(events, runs, pid):
    # A task contributes at most its first draft. Discard ambiguous turn attribution.
    jobs = {j['request_id']: j for j in runs if j['project_id'] == pid}
    requests = Counter(j['request_id'] for j in runs)
    # Host token totals accumulate at thread level. A reused thread cannot identify this call's share.
    threads = Counter(j.get('thread_id') for j in runs)
    attempts = defaultdict(dict)
    seen = set()
    for e in events:
        if e['project_id'] != pid or e.get('source') != SOURCE:
            continue
        body, kind, task = e['evidence'], e['kind'], e['task_id']
        if not isinstance(body, dict) or not isinstance(body.get('uid'), str):
            continue
        uid = body['uid']
        if kind == 'creation.start':
            if (task, uid) in attempts:
                attempts[task, uid]['invalid'] = True
            if task in seen:
                continue
            seen.add(task)
            if body.get('feedback') or body.get('draft'):
                continue
            if (body.get('contract') == contract.CURRENT and body.get('project_id') == pid and
                    body.get('task_id') == task and body.get('mode') in ('new', 'current')):
                attempts[task, uid]['group'] = body
        elif kind in ('creation.candidate', 'creation.test', 'creation.review') and (task, uid) in attempts:
            role = 'build' if kind == 'creation.candidate' else kind.split('.')[1]
            parts = attempts[task, uid]
            if role in parts or body.get('job') != contract.role_id(uid, role):
                parts['invalid'] = True
            parts[role] = body
    for (task, uid), parts in attempts.items():
        if 'invalid' in parts or not all(k in parts for k in ROLES):
            continue
        group = parts['group']
        names = group.get('brief', {}).get('names')
        if not isinstance(names, list) or not names or not all(isinstance(n, str) for n in names):
            continue
        verdicts = tuple(parts[k].get('verdict') for k in ('test', 'review'))
        if any(v not in ('pass', 'revise') for v in verdicts) or parts['build'].get('checkpoint'):
            continue
        batch = {role: jobs.get(contract.role_id(uid, role)) for role in ROLES}
        if not _integer(group.get('version')) or not group.get('owner'):
            continue
        if any(not _measured(j) or j['task_id'] != task or requests[j['request_id']] != 1 or
               j.get('expected_version') != group['version'] or j['thread_id'] == group['owner'] or
               threads[j['thread_id']] != 1 for j in batch.values()):
            continue
        shape = tuple(sorted(PurePath(n).suffix.lower() for n in names))
        scope = (group['mode'], bool(group.get('parent')), bool(group.get('run_tests')), shape)
        for role, job in batch.items():
            partners = tuple(j['receipts']['thread']['model'] for k, j in batch.items() if k != role)
            quality = verdicts == ('pass', 'pass') if role == 'build' else verdicts[0] == verdicts[1]
            yield role, (scope, partners), job['receipts']['thread']['model'], (
                quality, 'revise' in verdicts, job['receipts']['finished']['duration_ms'], job['used'])


def _winner(rows, metrics):
    """Every axis must be at least as good, with a strict advantage against each peer."""
    if len(rows) < 2 or min(r['count'] for r in rows) < MIN_TASKS:
        return None
    scores = [metrics(r) for r in rows]
    for r, score in zip(rows, scores):
        if all(score != other and all(a <= b for a, b in zip(score, other))
               for peer, other in zip(rows, scores) if peer is not r):
            return r


def _compare(samples):
    rows = []
    for model, values in sorted(samples.items()):
        quality, revise, ms, tokens = zip(*values)
        rows.append(dict(model=model, count=len(values), good=sum(quality), revise=sum(revise),
                         ms=median(ms), tokens=median(tokens)))
    best = _winner(rows, lambda r: (-r['good'] / r['count'], r['ms'], r['tokens']))
    return rows, best and best['model']


def recommend(rows):
    """One matched native cohort. Include unsuccessful attempts in every denominator."""
    costs = ('retries', 'seconds', 'lead', 'total', 'uncached')
    groups = defaultdict(lambda: defaultdict(list))
    invalid = set()
    seen = {}
    for row in rows or ():
        a = row.get('analysis') if isinstance(row, dict) else None
        condition = a.get('condition') if isinstance(a, dict) else None
        if not (isinstance(condition, str) and 0 < len(condition) <= 100 and
                condition.isprintable() and condition.strip() == condition):
            continue
        task, status, mode = row.get('id'), row.get('status'), a.get('mode')
        if not isinstance(task, str) or not task.strip():
            invalid.add(condition)
            continue
        if task in seen:
            invalid.update((condition, seen[task]))
        seen[task] = condition
        seconds = a.get('seconds')
        if (a.get('complete') is not True or a.get('eligible', True) is not True
                or mode not in ('direct', 'independent', 'parallel', 'reuse')
                or status not in ('completed', 'failed', 'cancelled')
                or a.get('passed') is not (status == 'completed')
                or type(seconds) not in (int, float) or not 0 < seconds <= 2**53 - 1
                or not all(_integer(a.get(k)) for k in ('lead', 'total', 'uncached', 'retries'))
                or not 0 < a['lead'] <= a['total'] or a['uncached'] > a['total']):
            invalid.add(condition)
            continue
        groups[condition][mode].append((task, a))

    def score(r):
        return (r['failed']/r['count'], -r['firstPass']/r['count'],
                *(r[k]/d for d in (r['count'], r['passed']) for k in costs))

    options = []
    for condition, modes in sorted(groups.items()):
        if condition in invalid:
            continue
        stats = []
        for mode, items in sorted(modes.items()):
            passed = sum(a['passed'] for _, a in items)
            stats.append(dict(mode=mode, ids=sorted(t for t, _ in items), count=len(items),
                              passed=passed, failed=len(items)-passed,
                              firstPass=sum(a['passed'] and not a['retries'] for _, a in items),
                              **{k: sum(a[k] for _, a in items) for k in costs}))
        winner = _winner(stats, score) if all(r["passed"] for r in stats) else None
        options.append(dict(condition=condition, rows=stats,
                            winner=winner['mode'] if winner else None))
    if not options:
        return dict(reason='同条件记录有缺测或冲突。' if invalid else '尚无标明相同条件的完整记录。',
                    recommendation=None, samples=0, evidence=dict(condition=None, rows=[]))

    def coverage(o):
        counts = [r['count'] for r in o['rows']]
        return len(counts) >= 2 and min(counts) >= MIN_TASKS, len(counts), min(counts), sum(counts)
    best = max(options, key=coverage)
    enough, _, _, n = coverage(best)
    choice = best['winner']
    if not enough:
        reason = f'同一条件需至少两种方式，每种至少 {MIN_TASKS} 项完整记录。'
    elif not choice:
        reason = '结果相同、存在取舍，或某种方式没有成功交付。'
    elif any(coverage(o)[0] and o['winner'] != choice for o in options):
        choice, reason = None, '不同条件下结论不一致，请按条件单独核对。'
    else:
        reason = '仅限所列条件。比较通过率、一次通过率和每次尝试与每次成功交付分摊的返工、耗时、主控、总量及非缓存用量，计入失败。'
    return dict(reason=reason, recommendation=choice, samples=n,
                evidence=dict(condition=best['condition'], rows=best['rows']))


def advice(events, runs, pid):
    groups = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
    for role, scope, model, result in _samples(events, runs, pid):
        groups[role][scope][model].append(result)
    result = {}
    for role, cohorts in groups.items():
        options = []
        for ((mode, edit, tests, shape), _), samples in cohorts.items():
            rows, suggestion = _compare(samples)
            options.append(dict(edit=edit, testing=tests, files=len(shape), mode=mode,
                                rows=rows, suggestion=suggestion))
        # Show the best covered matched cohort. Avoid picking a winner across conflicting comparisons.
        def coverage(item):
            counts = [r['count'] for r in item['rows']]
            return len(counts), min(counts), sum(counts)
        best = max(options, key=coverage)
        if any(coverage(o)[0] > 1 and coverage(o)[1] >= MIN_TASKS and
               o['suggestion'] != best['suggestion'] for o in options):
            best['suggestion'] = None
            best['conflict'] = True
        result[role] = best
    return result
