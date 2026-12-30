"""Verify historical file deliveries from existing receipts. Never dispatch or publish."""
import creation_contract as contract
import creation_files as files
import creation_versions as versions
from oversight import require
import project_tests
import retry_policy
import workspaces as ws

SOURCE = '本机控制台 · 从零生成文件'
DIALOGUE = '原对话 · 文件协作'


def setup(server):
    server.creating = set()
    server.creation_enabled = False


def feature(server):
    return dict(enabled=False, found=False, can_review=False, active=[],
                defaults=contract.DEFAULTS, types=files.TYPES, max_files=files.MAX_FILES,
                max_bytes=files.MAX_BYTES, revisions=False, corrections=False, resume_plan=False)


def _context(data, cmd, *, latest=True, history=False):
    pid, tid = cmd['project_id'], cmd['task_id']
    project = next((p for p in data['projects'] if p['id'] == pid), None)
    require(not project or project['status'] != 'trashed', '请先从回收站恢复项目。')
    task = next((t for t in data['tasks'] if (t['project_id'], t['id']) == (pid, tid)), None)
    require(project and task and (not latest or task['version'] == cmd['version']),
            '任务已变化，请重新打开这条任务。', 'conflict')
    events = [e for e in data['events'] if (e['project_id'], e['task_id']) == (pid, tid)]
    goal = next((e['evidence'] for e in reversed(events) if e['kind'] in ('task.create', 'task.amend')), None)
    require(isinstance(goal, str) and 0 < len(goal.strip()) <= 1200 and '\0' not in goal,
            '需要一条有完整目标原文的任务。')
    # Multiple explicit attempts may belong to one task. Never mix their
    # verdicts or manifests. Only a preview may select a past attempt.
    records = [e for e in events if e['kind'].startswith('creation.') and e['source'] in (SOURCE, DIALOGUE)]
    selected = cmd['uid'] if history else next((e['evidence']['uid'] for e in reversed(records)
                                                if e['kind'] == 'creation.start'), None)
    stages = {}
    for e in records:
        if e['evidence'].get('uid') != selected:
            continue
        if e['kind'] == 'creation.continued':
            stages.pop('stop', None)
        stages[e['kind'][9:]] = e['evidence']
    return project, task, goal, stages


def _source(data, runs, project, ref, identity, *, runtime=None):
    """Bind a single saved version to its project, actual jobs and acceptance."""
    pid = project['id']
    record = next((e for e in data['events'] if e['id'] == ref and e['project_id'] == pid
                   and e['kind'] == 'creation.saved' and e['source'] in (SOURCE, DIALOGUE)), None)
    require(record, '请从本项目选择已验收并保存的版本。')
    cmd = dict(project_id=pid, task_id=record['task_id'], uid=record['evidence']['uid'])
    _, task, _, _ = _context(data, cmd, latest=False)
    cmd['version'] = task['version']
    _, _, g, steps, _ = _verified(data, runs, cmd, runtime=runtime)
    saved = record['evidence']
    picked = versions.selected(steps)
    accepted = any(e['kind'] == 'job.review' and e['source'] == record['source'] and e['id'] > ref
                   and e['project_id'] == pid and e['task_id'] == task['id']
                   and e['evidence'].get('job') == contract.role_id(g['uid'], 'review')
                   and e['evidence'].get('creation') == g['uid'] and e['evidence'].get('verdict') == 'accepted'
                   for e in data['events'])
    require(task['status'] == 'completed' and accepted and steps.get('saved') == saved
            and 'review' in steps and not set(steps).intersection(('reject', 'stop'))
            and passed(steps)
            and g['root'] == project['root'] and g['identity'] == identity
            and saved['root'] == str(versions.location(g))
            and saved['manifest'] == picked['manifest'] and saved.get('file_uid', g['uid']) == picked['uid']
            and picked['digest'] == steps['saving']['digest'] == saved['digest'],
            '原版未完成验收，或目录、文件清单与保存回执不符。')
    source_id = steps['folder']['identity'] if 'parent' in g else identity
    return dict(event=ref, task_id=task['id'], uid=g['uid'], digest=saved['digest'],
                edition=g.get('edition', 1), identity=source_id,
                files=versions.source_files(saved['manifest']))


def _job(runs, group, role):
    rid = contract.role_id(group['uid'], role)
    matches = [j for j in runs if j['request_id'] == rid]
    require(len(matches) == 1, '需要唯一的宿主回执。')
    result = matches[0]
    if contract.self_check(group, role):
        require('self_check' in result['receipts'].get('finished', {}), '缺少开发自检回执。')
    require(result['model'] == contract.model(group, role) and result['expected_version'] == group['version']
            and all(result[k] == group[k] for k in ('task_id', 'project_id')),
            '回合与本轮任务或模型不一致。')
    return result


def _build_reply(group, job, *, runtime=None):
    """A blocked, exhausted build may supply an edit base, never a successful build."""
    enabled = group.get('contract') in contract.CHECKPOINT
    body = contract.reply(job, 'build', allow_checkpoint=enabled and group.get('repair') and group.get('run_tests'))
    if body['status'] != 'blocked':
        return body
    attempts = job['receipts']['finished']['self_check']['attempts']
    if attempts and attempts[-1].get('stage') == 'environment':
        require(False, attempts[-1]['error'])
    require(len(attempts) == group['repair']['checks'], '开发提前受阻。' + body['summary'][:400])
    run = next((a['run'] for a in reversed(attempts) if 'run' in a), None)
    require(run and run.get('network') is False and run.get('sandbox') == 'readOnly'
            and run.get('digest') and run.get('evidence'), '自检耗尽，没有已实跑的底稿。' + body['summary'][:400])
    # A repeat uses the first matching run's files and has no second directory.
    index = next(i for i, a in enumerate(attempts, 1) if a.get('run') == run)
    folder = ws.archive_location(ws.base(group['uid']) / f'check-{index}', runtime)
    rows = files.checked_rows(folder, group['requested'])
    manifest = files.candidates(rows, group['requested'])
    require(run['digest'] == contract.stamp(versions.source_files(manifest)), '自检底稿与实跑内容不一致。')
    point = dict(check=index, evidence=run['evidence'], passed=run['passed'],
                 last_error=attempts[-1].get('error', ''))
    if group.get('contract') in contract.EVIDENCE:
        point['outcome'] = run.get('outcome', 'unconfirmed')
    return dict(body, files=rows, checkpoint=point)


def _assemble(group, body, runtime=None):
    if 'checkpoint' in body:
        return body['files'], None
    joins = {} if group.get('contract') in contract.JOINED else None
    rows = versions.rebuild(group, body['files'], runtime=runtime, joins=joins)
    return rows, joins or None


def _output(runs, group, stages, digest=None, *, runtime=None):
    candidate = versions.selected(stages, digest)
    if candidate is not stages['candidate']:
        group = dict(group, uid=candidate['uid'], feedback=group['feedback'].get('prior_base', {}))
    job = _job(runs, group, 'build')
    body = _build_reply(group, job, runtime=runtime)
    require(body.get('checkpoint') == candidate.get('checkpoint'), '自检状态或依据已变化。')
    rows, joins = _assemble(group, body, runtime)
    require(candidate.get('joins') == joins, '拼接位置与实际内容不符。')
    require(candidate['job'] == contract.role_id(group['uid'], 'build')
            and [v['name'] for v in candidate['manifest']] == stages['plan']['names']
            and contract.stamp(candidate['manifest']) == candidate['digest'],
            '候选内容与已登记的逐文件摘要不符。')
    files.verify_manifest(rows, candidate['manifest'])
    if group.get('contract') in contract.TESTED and group.get('run_tests') and 'checkpoint' not in body:
        proof = job['receipts']['finished']['self_check']
        require(candidate.get('test_changes') == proof.get('test_changes'), '自检期间的测试改动记录与回执不符。')
        last = proof['attempts'][-1]
        run = last.get('run', {})
        require(last['call'] == proof['call'] and run.get('passed') is True and run.get('exit_code') == 0
                and run.get('tests', 0) > 0 and run.get('sandbox') == 'readOnly' and run.get('network') is False
                and run.get('digest') == contract.stamp(versions.source_files(candidate['manifest'])),
                '未核实本稿的开发测试结果。')
    return rows


def _view_dir(group):
    return ws.base(group['uid']) / 'snapshots'


def restore_point(data, group, digest):
    match = next((h for h in reversed(group.get('history', [])) if h['digest'] == digest), None)
    require(match, '只能从同一任务已核对的历史候选开始修复。')
    _, _, _, steps = _context(data, dict(group, uid=match['uid']), latest=False, history=True)
    require(steps.get('candidate', {}).get('digest') == digest and 'superseded' in steps,
            '历史候选已变化。')
    return steps


def _previous(data, runs, group, *, task=None, runtime=None):
    ref = group['feedback']
    require(ref['uid'] != group['uid'], '不能与自身比较。')
    cmd = dict(group, uid=ref['uid'])
    # Completion advances the task. Reuse the checked version for the lookup
    # only. Both attempts and all job receipts keep their execution version.
    if task and task['status'] == 'completed':
        cmd['version'] = task['version']
    _, _, old, previous = _scope_data(data, cmd, history=True)
    expected = dict(old, uid=group['uid'], feedback=ref, brief=dict(old['brief'], uid=group['uid']))
    if 'repair' in old:
        expected['history'] = retry_policy.history(previous)
        require(ref.get('prior_base', {}).get('base') == old.get('feedback', {}).get('base'),
                '上一稿的拼接来源已变化。')
    require(('repair' in old or 'feedback' not in old) and old.get('owner') and old.get('fix')
            and expected == group,
            '返工前后的任务、原件或授权不一致。')
    _, _, _, before, rows = _verified(data, runs, cmd, history=True, runtime=runtime)
    source = restore_point(data, old, ref['restore']) if ref.get('restore') else before
    if group.get('contract') in contract.RETEST:
        require(ref.get('rejected_files') == versions.source_files(before['candidate']['manifest']),
                '退回文件的版本依据已变化。')
    if 'base' in ref:
        require(ref['base'] == versions.source_files(source['candidate']['manifest']),
                '返工来源与上一份候选不一致。')
    require(before['candidate']['digest'] == ref['digest']
            and before.get('superseded', {}).get('next_uid') == group['uid']
            and not {'saving', 'saved', 'partial', 'stop', 'reject'}.intersection(before)
            and all(before.get(k) == ref.get(k) for k in ('test', 'review', 'verification', 'audit'))
            and before['candidate'].get('checkpoint') == ref.get('checkpoint')
            and ref.get('candidate') == (before['candidate'] if contract.keep_previous(group, ref) else None),
            '退回的版本或修改范围已变化。')
    return rows


def _scope_data(data, cmd, *, history=False):
    project, task, _, steps = _context(data, cmd, history=history)
    group = steps.get('start')
    require(group and group['uid'] == cmd['uid'] and all(s.get('uid') == group['uid'] for s in steps.values()),
            '所选文件与任务不匹配。')
    return project, task, group, steps


def passed(steps, digest=None):
    return versions.check_state(steps, versions.selected(steps, digest)) == 'reviewed'


def eligible(steps):
    return [key for key, status in versions.checks(steps).items() if status == 'reviewed']


def _verified(data, runs, cmd, *, history=False, runtime=None):
    p, t, group, stages = _scope_data(data, cmd, history=history)
    require('candidate' in stages, '还没有可核对的文件。')
    compare = bool(group.get('feedback', {}).get('candidate'))
    if compare or group.get('contract') in contract.EDITIONS and group.get('feedback'):
        _previous(data, runs, group, task=t, runtime=runtime)
    if group.get('contract') in contract.VERIFIED:
        feedback = group.get('feedback')
        require(compare == bool(feedback and contract.keep_previous(group, feedback)),
                '返工的复核范围与测试记录不符。')
        require(all(('previous' in stages[k]) == compare for k in ('test', 'review') if k in stages),
                '两份候选的检查回执不完整。')
    rows = _output(runs, group, stages, runtime=runtime)
    if group.get('owner') or 'review' in stages:
        # Re-bind all judgements to actual host jobs. A conversational brief
        # comes from the initiating thread and must never count as another job.
        threads = set()
        roles = tuple(contract.ROLES)
        if group.get('owner'):
            roles = ('build',) + tuple(k for k in ('test', 'review', 'audit') if k in stages)
            require(stages.get('plan') == group['brief'], '制作约定有变化。')
            require({j['request_id'] for j in runs if j['request_id'].startswith('create-' + group['uid'] + '-')}
                    == {contract.role_id(group['uid'], k) for k in roles},
                    '子回合与核对记录不完整，不能略过先前的检查。')
            threads.add(group['owner'])
            previous_ids = {a['uid'] for a in group.get('history', [])}
            if compare:
                previous_ids.add(group['feedback']['uid'])
            threads.update(j['thread_id'] for j in runs if any(
                j['request_id'].startswith('create-' + uid + '-') for uid in previous_ids))
        for role in roles:
            job = _job(runs, group, role)
            require(job['thread_id'] not in threads, '制作、检查和原对话必须相互独立。')
            threads.add(job['thread_id'])
            if group.get('contract') in contract.VERIFIED:
                receipts = job['receipts']
                require(receipts['thread'].get('workspace') == job['request_id']
                        and receipts['sandbox'].get('sha256') == group['goal_sha256'],
                        '请求或只读工作副本与本轮不一致。')
            if role != 'build':
                reply = contract.reply(job, role, version=group.get('contract'))
                require(dict(reply, job=job['request_id'], uid=group['uid']) == stages[role],
                        '验收依据与原始回执不符。')
            if role == 'test' and group.get('run_tests'):
                project_tests.verify(stages, job)
    return p, t, group, stages, rows
