"""Shared read-only workspaces, review and exclusive file delivery.

The normal job ledger owns slot admission, host acknowledgements and recovery.
The creating set is process-local. A restart never confers permission to send.
Only the accepting transaction can create files in the project.
"""
from base64 import b64encode
import os
import secrets
import time

import bridge
import creation_contract as contract
import creation_files as files
import creation_render as render
import creation_versions as versions
import jobs
import local_service
import dispatch_queue
import oversight
from oversight import require
import project_tests
import node_runtime
import retry_policy
import store
import workspaces as ws

SOURCE = '本机控制台 · 从零生成文件'
DIALOGUE = '原对话 · 文件协作'
BASE = {'action', 'project_id', 'task_id', 'version'}
KEYS = {'preview': {'uid'}, 'prepare_correction': {'uid'}, 'prepare_resume': {'uid'},
        'accept': {'uid', 'ticket', 'digest'}, 'reject': {'uid', 'ticket', 'reason'}}


def setup(server, *, enabled=False, review_only=False):
    server.creating = set()
    server.creation_tickets = {}
    local = server.db.resolve() == ws.ROOT / 'records/live/control.db'
    server.creation_enabled = bool(local and enabled and not review_only)
    server.creation_review = bool(local and (enabled or review_only))
    server.creation_exe = local_service.installed_codex() if server.creation_enabled else None


def feature(server):
    return dict(enabled=server.creation_enabled, found=bool(server.creation_exe), can_review=server.creation_review,
                active=sorted(server.creating), defaults=contract.DEFAULTS,
                types=files.TYPES, max_files=files.MAX_FILES, max_bytes=files.MAX_BYTES,
                revisions=True, corrections=True, resume_plan=True)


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


def _event(db, cmd, kind, body):
    return store.apply_in(db, dict(action='event.record', project_id=cmd['project_id'],
                                   task_id=cmd['task_id'], kind=kind, source=DIALOGUE if cmd.get('owner') else SOURCE,
                                   evidence=body))['event']


def _ticket(server, body, seconds=600):
    now = time.monotonic()
    records = server.creation_tickets
    for key in list(records):
        if records[key][0] < now:
            del records[key]
    while len(records) >= 96:
        del records[next(iter(records))]
    key = secrets.token_urlsafe()
    records[key] = (now + seconds, body)
    return key


def _consume(server, key, expected):
    ticket = server.creation_tickets.pop(key, None) if isinstance(key, str) else None
    require(ticket and ticket[0] >= time.monotonic() and ticket[1] == expected,
            '确认已过期或内容变化，请重新核对。', 'conflict')


def _binding(project, task, goal, identity):
    return dict(project_id=project['id'], task_id=task['id'], version=task['version'],
                project_version=project['version'], root=project['root'], identity=identity,
                project_created=project['created_at'], task_created=task['created_at'],
                goal_sha256=ws.digest(goal.encode('utf-8')))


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


def _correction(server, data, runs, cmd, project, task, goal, steps):
    """Bind the two independently reported findings, never the unapproved files."""
    previous = steps.get('start')
    require(previous and previous['uid'] == cmd['uid'] and 'review' in steps and
            not {'saving', 'saved', 'partial', 'stop', 'superseded'}.intersection(steps)
            and previous['uid'] not in server.creating and task['status'] == 'running'
            and task['version'] == previous['version'] and not task['assignments']
            and previous['goal_sha256'] == ws.digest(goal.encode('utf8'))
            and previous['root'] == project['root'] and project['id'] != server.access.get('project_id')
            and not dispatch_queue.owner(data, project['id'], task['id']),
            '请在原任务的最新候选上核对检查意见。不能重复派发、替换任务或改写已验收成果。')
    _verified(data, runs, cmd)
    require(any(steps[k]['verdict'] != 'pass' for k in ('test', 'review')),
            '两项检查已通过，请直接核对候选。')
    related = oversight.task_rows(data, runs, project['id'], task['id'])
    require(related and related[-1]['request_id'] == steps['review']['job']
            and all(j['status'] not in oversight.ACTIVE for j in related)
            and not any(not a['reply'] and a['project_id'] == project['id']
                        and a['task_id'] == task['id'] for a in oversight.requests(data['events'])),
            '还有回合或待办未核对，请先检查原任务。')
    _, identity = files.directory(project['root'], previous['identity'], empty='parent' not in previous)
    binding = _binding(project, task, goal, identity)
    if 'parent' in previous:
        source = _source(data, runs, project, previous['parent']['event'], identity)
        require(source == previous['parent'], '原件清单与上次派发不一致。')
        binding.update(parent=source, edition=previous['edition'])
        if os.path.lexists(versions.location(binding)):
            binding['edition'] = versions.next_edition(data, project)
    versions.verify_target(binding)
    feedback = {k: {field: steps[k][field] for field in ('summary', 'verdict', 'evidence')}
                for k in ('test', 'review')}
    binding['feedback'] = dict(feedback, uid=previous['uid'], digest=steps['candidate']['digest'],
                               attempt=previous.get('feedback', {}).get('attempt', 1) + 1)
    return binding, goal, task


def _unfinished_test(data, runs, group, steps):
    """Recover the completed maker's bytes only. A failed tester supplies no verdict."""
    require(group.get('run_tests') and set(steps) == {'start','plan','candidate','stop'},
            '缺少已停止的独立测试记录。')
    job = _job(runs, group, 'test')
    receipts = contract.verify_terminal(job, 'failed')
    task = oversight.task_rows(data, runs, group['project_id'], group['task_id'])
    require(task and task[-1]['request_id'] == job['request_id'] and not job.get('result')
            and all(j['status'] == 'completed' and j['thread_id'] != job['thread_id'] for j in task[:-1])
            and job['thread_id'] != group['owner'] and 'sending' in receipts
            and receipts['thread'].get('workspace') == job['request_id']
            and receipts['sandbox'].get('sha256') == group['goal_sha256'],
            '测试未确认结束或与原任务不符。')
    run = receipts['finished'].get('test_run')
    project_tests.verify(dict(steps, verification=run), job)
    expected = {m['name']: m['sha256'] for m in steps['candidate']['manifest']}
    py, js = project_tests.entries(list(expected))
    require(bool(py) != bool(js) and run.get('files') == (py or js)
            and run.get('runner') == ('unittest' if py else 'node:test')
            and run.get('probe_sha256') == expected[run['files'][0]]
            and run.get('output_sha256'), '缺少与候选一致的项目测试回执。')
    # Verify the complete chain as it stood immediately before the terminal failure.
    _verified(data, task[:-1], group)
    return dict(summary='独立测试回合失败，未给出结论。此稿仅供新需求修改，须重新测试和验收。',
                evidence=contract.encode(contract.findings(dict(verification=run))))


def _draft(data, runs, project, ref, identity, *, event=None):
    """Only a stopped, never-saved draft with complete host receipts may supply a new request."""
    pid = project['id']
    current = 'paused' in ref
    end = next((e for e in reversed(data['events']) if e['project_id'] == pid and e['source'] == DIALOGUE
                and (e['kind'] == 'creation.stop' and e['task_id'] == ref['paused'] if current else
                     e['kind'] == 'dialogue.returned' and e['evidence'].get('owner') == ref['owner'])
                and (event is None or event == e['id'])), None)
    require(end and (current or end['evidence']['turn'] == ref['turn'] and end['evidence']['outcome'] == 'completed'
            and end['evidence']['receipt'] is None), '草稿与最近结束的原对话不符。')
    cmd = dict(project_id=pid, task_id=end['task_id'])
    _, task, goal, steps = _context(data, cmd, latest=False)
    group = steps.get('start', {})
    role = 'review' if 'review' in steps else 'test'
    if current:
        require(steps.get('stop') == end['evidence'] and steps['stop'].get('manual') is True
                and group.get('mode') == 'current' and group.get('owner') == ref['owner']
                and not any(e['kind'] == 'dialogue.frozen' and e['task_id'] == task['id']
                            and e['project_id'] == pid for e in data['events']), '仅原主控可接续人工暂停的任务。')
    else:
        require(group.get('mode') == 'new' and all(group[k] == ref[k] for k in ('owner','turn'))
                and group['goal_sha256'] == end['evidence']['goal_sha256'], '草稿不属于原回合。')
    require(task['status'] == 'running' and 'stop' in steps
            and not {'saving','saved','partial','retry','folder','reject','superseded'}.intersection(steps)
            and group['root'] == project['root'] and group['identity'] == identity
            and group['goal_sha256'] == ws.digest(goal.encode()),
            '只可接续已确认停写且未尝试保存的同一对话草稿。')
    if 'candidate' not in steps or steps['candidate'].get('checkpoint'):
        # Older blocked builds retained their immutable test directories but no candidate.
        job = _job(runs, group, 'build')
        body = _build_reply(group, job, recovering=True)
        point = body.get('checkpoint')
        require(point and steps.get('plan') == group['brief'] and job['thread_id'] != group['owner']
                and job['receipts']['thread'].get('workspace') == job['request_id']
                and job['receipts']['sandbox'].get('sha256') == group['goal_sha256'], '自检来源与本轮不符。')
        if 'candidate' in steps:
            _verified(data, runs, group)
        else:
            require(set(steps) == {'start', 'plan', 'stop'} and 'feedback' not in group
                    and [j['request_id'] for j in runs if j['task_id'] == task['id'] and j['project_id'] == pid]
                    == [job['request_id']], '上轮还有其他执行记录，不能作为首稿接续。')
        manifest = files.candidates(body['files'], group['requested'])
        return dict(event=end['id'], task_id=task['id'], uid=group['uid'], digest=contract.stamp(manifest),
                    files=versions.source_files(manifest), goal=goal, role='build', check=point['check'],
                    issue=f"第 {point['check']} 次实跑底稿，仅供修复。最终答复另指末次提交。" + body['summary'][:400],
                    evidence=point['evidence'], run_tests=True), group.get('parent')
    if not current and role == 'test' and 'test' not in steps:
        report = _unfinished_test(data, runs, group, steps)
    else:
        report = steps.get(role, {})
        require(report.get('verdict') == 'revise', '草稿缺少具体修改意见。')
        _verified(data, runs, group)
    candidate = steps['candidate']
    draft = dict(event=end['id'], task_id=task['id'], uid=group['uid'], digest=candidate['digest'],
                 files=versions.source_files(candidate['manifest']), goal=goal, role=role,
                 issue=report['summary'], evidence=report['evidence'], run_tests=group.get('run_tests', False))
    if group.get('contract') in contract.RETEST:
        draft['observations'] = contract.regression(group)
        for item in contract.observations(steps):
            if item not in draft['observations']:
                draft['observations'].append(item)
    if 'verdict' not in report:
        draft['unreviewed'] = True
    versions.materials(dict(draft=draft))
    return draft, group.get('parent')


def selection(data, runs, project, source, inputs=None):
    root, identity = files.directory(project['root'], empty=False)
    result = dict(root=project['root'], identity=identity)
    if inputs:
        require(source is None, '本轮只能选择一种来源。')
        parent = versions.inputs(root, identity, inputs)
    elif type(source) is dict:
        result['draft'], parent = _draft(data, runs, project, source, identity)
    else:
        require(type(source) is int and source > 0, '请选择已保存版本。')
        parent = _source(data, runs, project, source, identity)
    if parent:
        result.update(parent=parent, edition=versions.next_edition(data, project))
    versions.verify_target(result)
    return result


def _eligible(server, data, runs, cmd, *, inputs=None):
    require(server.creation_enabled and server.creation_exe,
            '此服务没有可用的创作入口。请核对已安装的 Codex 桌面应用，或继续手动记录。')
    p, t, goal, steps = _context(data, cmd)
    require(p['status'] == 'active' and not oversight.global_hold(data['events'])['paused'],
            '当前已暂停，未派发。')
    if cmd['action'] == 'prepare_correction':
        return _correction(server, data, runs, cmd, p, t, goal, steps)
    require(not steps and not t['assignments'] and t['status'] in ('open', 'running')
            and server.access.get('project_id') != p['id']
            and not oversight.task_rows(data, runs, p['id'], t['id'])
            and not dispatch_queue.owner(data, p['id'], t['id']),
            '此入口仅用于未派发的独立任务。已运行的任务可查看原回执。')
    require(not any(e['kind'] in ('roadmap.step', 'roadmap.link', 'roadmap.verified')
                    and (e['project_id'], e['task_id']) == (p['id'], t['id']) for e in data['events']),
            '请回到所属计划核对任务。')
    if inputs or 'source' in cmd:
        basis = selection(data, runs, p, cmd.get('source'), inputs)
        group = _binding(p, t, goal, basis['identity']) | basis
        require(t['id'] != (group.get('draft') or group['parent'])['task_id'], '请使用未派发的修改要求。')
        return group, goal, t
    _, identity = files.directory(p['root'])
    return _binding(p, t, goal, identity), goal, t


def _gate(server, data, runs, group, model):
    require(not getattr(server, 'organizing', False), '正在整理想法，请稍后再试。')
    pid, tid = group['project_id'], group['task_id']
    cfg = dict(server.access, project_id=pid, exe=str(server.creation_exe), flow_parallel=1)
    # A new one-off consent may use an existing subscription. Never relax a configured cap.
    if not server.access:
        cfg['limit'] = None
    usage = bridge.totals(server.db, runs, server.access) if server.access else None
    limits = oversight.budget(usage, runs, cfg)
    reason = oversight.gate(data, runs, oversight.allocations(data, usage, cfg, runs),
                            limits, pid, tid, model, cfg)
    require(not reason, reason)
    require(not dispatch_queue.owner(data, pid, tid), '任务已加入另一组协作。')
    return cfg


def check_control(server, data, group):
    if not group.get('owner'):
        return
    event = next((e for e in reversed(data['events']) if e['project_id'] == group['project_id']
                  and e['task_id'] == group['task_id'] and e['source'] == DIALOGUE
                  and e['kind'] in ('dialogue.frozen', 'dialogue.accepted')), None)
    target = getattr(server, 'successor', None)
    require((not event and not target) or (event and event['kind'] == 'dialogue.accepted'
            and target and event['evidence']['owner'] == target), '主控已停写，请由验票接管的主控继续。')


def _live(server, data, group):
    check_control(server, data, group)
    p, task, goal, steps = _context(data, group)
    require(group['uid'] in server.creating and steps.get('start') == group
            and not set(steps).intersection(('stop', 'reject', 'saving', 'saved', 'partial'))
            and p['version'] == group['project_version'] and p['root'] == group['root']
            and task['status'] == 'running' and ws.digest(goal.encode()) == group['goal_sha256'],
            '本轮已停止，或任务、目录、授权发生变化。')
    versions.verify_target(group)
    return goal, steps


def _prepare(server, cmd):
    with jobs._transaction(server.db) as db:
        binding, goal, _ = _eligible(server, dispatch_queue.data_in(db), jobs.read(db), cmd)
    return dict(ticket=_ticket(server, binding), goal=goal, root=binding['root'],
                destination=str(versions.location(binding)), parent=binding.get('parent'),
                edition=binding.get('edition', 1), feedback=binding.get('feedback'))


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


def _plan(group, body):
    planned = files.names(body['names'])
    require(not group['requested'] or planned == group['requested'],
            '规划的输出文件与指定清单不一致，未生成。')
    return body


def _resume_scope(server, db, cmd):
    """Revalidate one completed plan. Never turn a manual stop or an ambiguous send into a retry."""
    data, runs = dispatch_queue.data_in(db), jobs.read(db)
    p, t, goal, stages = _context(data, cmd)
    uid, group = cmd['uid'], stages.get('start')
    require(server.creation_enabled and server.creation_exe and not oversight.global_hold(data['events'])['paused']
            and p['status'] == 'active' and p['id'] != server.access.get('project_id')
            and t['status'] == 'running' and not t['assignments'] and group and group['uid'] == uid
            and uid not in server.creating and set(stages) == {'start', 'stop'}
            and stages['stop'].get('role') == 'plan' and group['limit'] == 4 and group['effort'] == 'high'
            and set(group['models']) == set(contract.ROLES)
            and all(m in oversight.CHANNELS for m in group['models'].values()),
            '只能核对由系统中断且尚未继续的原规划。不会重发或重开手动停止的任务。')
    _, identity = files.directory(p['root'], group['identity'], empty='parent' not in group)
    require(all(group.get(k) == v for k, v in _binding(p, t, goal, identity).items()),
            '项目、任务或原话有变化，请保留原回执。')
    if 'parent' in group:
        require(_source(data, runs, p, group['parent']['event'], identity) == group['parent'],
                '原件与本轮选择的版本不一致。')
    versions.verify_target(group)
    job = _job(runs, group, 'plan')
    body = _plan(group, contract.reply(job, 'plan'))
    rid = job['request_id']
    related = oversight.task_rows(data, runs, p['id'], t['id'])
    remaining = ('build', 'test', 'review')
    reserved = {j['request_id'] for j in runs}
    require(related[-1]['request_id'] == rid and all(j['status'] not in oversight.ACTIVE for j in related)
            and not any(contract.role_id(uid, role) in reserved for role in remaining)
            and not any(not r.get('reply') and r['project_id'] == p['id'] and r['task_id'] == t['id']
                        for r in oversight.requests(data['events'])),
            '后续回合已登记，或还有在途操作。不会重复派发。')
    prompt = contract.instruction('plan', goal, group['requested'], dict(start=group))
    request = dict(request_id=rid, project_id=p['id'], task_id=t['id'], expected_version=t['version'],
                   model=group['models']['plan'], instruction=prompt)
    stored = db.execute('SELECT request_hash FROM jobs WHERE request_id=?', (rid,)).fetchone()[0]
    require(ws.digest(store._json(request).encode()) == stored
            and job['receipts']['sandbox']['sha256'] == group['goal_sha256']
            and job['receipts']['thread']['workspace'] == rid,
            '原分工、原话或检查意见与规划回合不符。')
    try:
        base = ws.directory(ws.base(uid))
        folder = ws.directory(base / rid)
        require(ws.read(folder / 'request.txt') == goal.encode() and
                not any(os.path.lexists(base / contract.role_id(uid, r)) for r in remaining),
                '规划副本或后续回合目录已变化，不能继续。')
        if 'parent' in group:
            original = ws.directory(folder / 'original')
            require(all(ws.read(original / name) == raw for name, raw in versions.originals(group).items()),
                    '规划时的原件副本与验收记录不符。')
    except OSError as exc:
        raise store.StoreError('blocked', '无法核对原规划的只读副本。不会重新执行。') from exc
    for role in remaining:
        _gate(server, data, runs, group, group['models'][role])
    proof = dict(uid=uid, job=rid, request=stored, response=ws.digest(job['result'].encode()),
                 thread=job['thread_id'], turn=job['turn_id'], remaining=list(remaining))
    return group, goal, body, proof


def _adopt_plan(server, db, cmd):
    group, _, body, proof = _resume_scope(server, db, cmd)
    _consume(server, cmd['ticket'], dict(resume=proof, group=group))
    _event(db, group, 'creation.continued', proof)
    _event(db, group, 'creation.plan', dict(body, uid=group['uid'], job=proof['job']))
    _finding(db, group, 'plan', 'reported', body['summary'])
    return group, tuple(proof['remaining'])


def _build_reply(group, job, *, runtime=None, recovering=False):
    """A blocked, exhausted build may supply an edit base, never a successful build."""
    enabled = group.get('contract') in contract.CHECKPOINT or recovering and group.get('contract') in contract.TESTED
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


def _workspace(group, role, goal, rows, stages, previous=()):
    rid = contract.role_id(group['uid'], role)
    folder = ws.directory(ws.base(group['uid']), create=True) / rid
    folder.mkdir()
    probe = 'request.txt'
    contents = {folder / probe: goal.encode('utf8')}
    images = []
    if 'parent' in group or 'draft' in group:
        original = ws.directory(folder / 'original', create=True)
        contents.update({original / k: v for k, v in versions.materials(group).items()})
    if previous:
        prior = ws.directory(folder / 'previous', create=True)
        contents.update({prior / row['name']: row['text'].encode('utf8') for row in previous})
    if role in ('test', 'review', 'audit'):
        target = ws.directory(folder / 'candidate', create=True)
        contents.update({target / v['name']: v['text'].encode('utf8') for v in rows})
        for prefix, item in [('', stages['candidate']), ('previous-', previous and group['feedback']['candidate'])]:
            if item:
                for i, _, raw in render.pictures(_view_dir(item), item['manifest']):
                    image = folder / f'{prefix}preview-{i}.png'
                    contents[image] = raw
                    images.append(image)
    for path, raw in contents.items():
        ws.directory(path.parent, create=True)
        with path.open('xb') as f:
            f.write(raw)

    def verify():
        ws.directory(folder)
        for path, raw in contents.items():
            ws.directory(path.parent)
            ws.safe(path)
            require(path.read_bytes() == raw, '只读工作副本发生变化，已停止。')
    verify()
    # A long document can take more than ten minutes. Only real activity on this
    # same turn renews the silence deadline. No resume, retry or extra turn.
    return ws.Environment(folder, probe=probe, continuation=True), images, verify


def _finding(db, group, role, status, reason):
    _event(db, group, 'job.finding', dict(job=contract.role_id(group['uid'], role),
           status=status, reason=reason, summary=reason, role=role, creation=group['uid']))


def restore_point(data, group, digest):
    match = next((h for h in reversed(group.get('history', [])) if h['digest'] == digest), None)
    require(match, '只能从同一任务已核对的历史候选开始修复。')
    _, _, _, steps = _context(data, dict(group, uid=match['uid']), latest=False, history=True)
    require(steps.get('candidate', {}).get('digest') == digest and 'superseded' in steps,
            '历史候选已变化。')
    return steps


def _previous(data, runs, group, *, task=None, runtime=None, building=False):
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
    return _output(runs, source['start'], source, runtime=runtime) if building and source is not before else rows


def _request(group, role, goal, stages, *, rows=(), previous=()):
    # Transient navigation hints only. Do not attach derived text to persisted evidence.
    if (group.get('contract') in contract.DELTA and role in ('test', 'review')
            and rows and previous and group.get('feedback', {}).get('candidate')):
        stages = dict(stages, line_changes=versions.revision_changes(previous, rows))
    return dict(request_id=contract.role_id(group['uid'], role), project_id=group['project_id'],
                task_id=group['task_id'], expected_version=group['version'], model=contract.model(group, role),
                instruction=contract.instruction(role, goal, group['requested'], stages))


def _build(group, stages, body, *, preview=True):
    rows, joins = _assemble(group, body)
    manifest = files.candidates(rows, stages['plan']['names'])
    if 'parent' in group and 'checkpoint' not in body:
        require(any(item['change'] != 'same' for item in versions.changes(group, manifest)),
                '文件与原版完全相同，未生成新版。')
    if preview:
        render.make(_view_dir(group), rows, manifest)
    result = dict(summary=body['summary'], manifest=manifest, digest=contract.stamp(manifest))
    if joins:
        result['joins'] = joins
    if 'checkpoint' in body:
        result['checkpoint'] = body['checkpoint']
    return result


def _turn(server, group, role):
    rid = contract.role_id(group['uid'], role)
    with server.gate, jobs._transaction(server.db) as db:
        data = dispatch_queue.data_in(db)
        goal, stages = _live(server, data, group)
        config = _gate(server, data, jobs.read(db, include_results=False), group, contract.model(group, role))
        runs = _task_jobs(db, group)
        previous = ()
        compare = role != 'audit' and bool(group.get('feedback', {}).get('candidate'))
        if group.get('owner') and group.get('feedback') and (role == 'build' or compare):
            previous = _previous(data, runs, group, building=role == 'build')
    rows = _output(runs, group, stages) if role in ('test', 'review', 'audit') else ()
    env, pictures, verify = _workspace(group, role, goal, rows, stages, previous)
    cmd = _request(group, role, goal, stages, rows=rows, previous=previous)

    def check(db, pending=False):
        current = dispatch_queue.data_in(db)
        _, now = _live(server, current, group)
        others = [j for j in jobs.read(db, include_results=False) if j['request_id'] != rid]
        if group.get('owner'):
            local = oversight.task_rows(current, others, group['project_id'], group['task_id'])
            if group.get('repair') and role != 'build':
                decision = retry_policy.decision(now, group['limit'] - len(local))
                require(not now['candidate'].get('checkpoint') or role == 'audit', '自检底稿只能用于诊断和返工。')
                require(not decision.get('manual') and (not decision.get('review_only') or role == 'review')
                        and bool(decision.get('needs_audit')) == (role == 'audit'),
                        '本轮已暂停或独立评审条件有变化。')
            require(not group.get('deadline') or time.time() < group['deadline'], '已达到本轮时限。')
            require(now == stages and len(local) < group['limit']
                    and all(j['status'] == 'completed' for j in local),
                    '分工进度或剩余回合已变化，未重发。')
        _gate(server, current, others, group, cmd['model'])
        if pending:
            verify()

    def recheck():
        with jobs._transaction(server.db) as db:
            check(db, True)

    with server.gate:
        _, fresh = jobs.reserve(server.db, cmd, admit=check)
        require(fresh, '此回合已登记，禁止重复派发。')
    schema = (contract.EDIT if role == 'build' and versions.editing(group)
              else contract.schema_for(role, group.get('contract')))
    if compare and role in ('test', 'review'):
        schema = contract.schema_for(role, group.get('contract'), compare=True)
    testing = role == 'test' and group.get('run_tests')
    checker = None
    if contract.self_check(group, role):
        from creation_check import Check
        checker = Check(group, schema, config['exe'])

    def run_suite():
        item = stages['candidate']
        try:
            proof = project_tests.run(config['exe'], env.folder / 'candidate', item['manifest'], root=group['root'])
        except node_runtime.Unavailable as exc:
            proof = dict(passed=False, blocked=True, evidence=str(exc))
        return dict(proof, uid=group['uid'], job=rid, digest=item['digest'])

    bridge.execute(server.db, config, cmd, server.gate, recheck, schema,
                   env, creating=True, pictures=pictures, testing=run_suite if testing else None, checker=checker)
    with server.gate, jobs._transaction(server.db) as db:
        job = _job(_task_jobs(db, group), group, role)
        require(job['status'] == 'completed', job.get('progress') or '未收到宿主完成回执。')
        if testing:
            run = job['receipts']['finished']['test_run']
            if run.get('blocked'):
                require(False, run['evidence'])
        body = (_build_reply(group, job) if role == 'build'
                else contract.reply(job, role, version=group.get('contract')))
        if role in ('test', 'review'):
            require(('previous' in body) == compare, '检查对象与本轮候选数量不符。')
    verify()
    kind = role
    if role == 'plan':
        _plan(group, body)
    elif role == 'build':
        body = _build(group, stages, body)
        changes = job['receipts']['finished'].get('self_check', {}).get('test_changes')
        if changes:
            body['test_changes'] = changes
        kind = 'candidate'
    with server.gate, jobs._transaction(server.db, write=True) as db:
        _live(server, dispatch_queue.data_in(db), group)
        _event(db, group, 'creation.' + kind, dict(body, uid=group['uid'], job=rid))
        if testing:
            _event(db, group, 'creation.verification', job['receipts']['finished']['test_run'])
        status = 'blocked' if body.get('checkpoint') else 'reported'
        if role == 'review':
            status = 'pending' if eligible(dict(stages, review=body)) else 'blocked'
        _finding(db, group, role, status, body['summary'])
    if checker and not body.get('checkpoint') and checker.proof == job['receipts']['finished']['self_check']:
        checker.release()
    return body


def _scope(db, cmd):
    return _scope_data(dispatch_queue.data_in(db), cmd)


def _scope_data(data, cmd, *, history=False):
    project, task, _, steps = _context(data, cmd, history=history)
    group = steps.get('start')
    require(group and group['uid'] == cmd['uid'] and all(s.get('uid') == group['uid'] for s in steps.values()),
            '所选文件与任务不匹配。')
    return project, task, group, steps


def _task_jobs(db, group):
    return jobs.read(db, project_id=group['project_id'], task_id=group['task_id'])


def _candidate(db, cmd):
    return _verified(dispatch_queue.data_in(db), _task_jobs(db, cmd), cmd)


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


def _target(group, task, steps, recovery, digest=None):
    return dict(uid=group['uid'], version=task['version'], digest=versions.selected(steps, digest)['digest'],
                snapshot=contract.stamp(steps), recovery=recovery)


def _recovery(group, stages):
    if 'saving' not in stages:
        require('partial' not in stages and 'retry' not in stages, '未找到原保存确认，请保留现场。')
        return None
    candidate = versions.selected(stages)
    require(stages['saving']['digest'] == candidate['digest']
            and passed(stages),
            '原保存确认与候选不一致，请保留现场。')
    return versions.state(group, stages)


def _preview(server, cmd):
    with jobs._transaction(server.db) as db:
        p, t, group, stages, rows = _verified(dispatch_queue.data_in(db), _task_jobs(db, cmd), cmd, history=True)
    candidate = versions.selected(stages)
    manifest = candidate['manifest']
    result = [dict(meta, text=row['text']) for meta, row in zip(manifest, rows)]
    for item in result:
        if item.get('motion'):
            item['playback'] = b64encode(item['text'].encode('utf8')).decode('ascii')
    decision = 'review' in stages and not set(stages).intersection(('stop', 'reject', 'saved', 'superseded'))
    interactive = (server.creation_review and decision and t['status'] == 'running'
                   and t['version'] == group['version'] and p['status'] == 'active'
                   and p['root'] == group['root'] and p['version'] == group['project_version'])
    issue, recovery = '', None
    try:
        for i, _, raw in render.pictures(_view_dir(candidate), manifest):
            result[i]['png'] = b64encode(raw).decode('ascii')
        if interactive:
            if 'parent' in group and 'saving' not in stages:
                versions.verify_target(group)
            recovery = _recovery(group, stages)
    except (OSError, store.StoreError) as exc:
        interactive = False
        issue = str(exc) if isinstance(exc, store.StoreError) else '无法核对原目录或静态预览，请保留现场。'
    token = _ticket(server, _target(group, t, stages, recovery), 1800) if interactive else None
    allowed = interactive and passed(stages)
    return dict(uid=group['uid'], root=str(versions.location(group)), project_root=group['root'],
                version=t['version'], files=result, parent=group.get('parent'),
                changes=versions.changes(group, manifest), edition=group.get('edition', 1),
                ticket=token, allowed=bool(allowed), digest=candidate['digest'],
                recovery=recovery, issue=issue, waiting=group['uid'] in server.creating and 'review' not in stages,
                test=stages.get('test'), review=stages.get('review'), saved=stages.get('saved'),
                superseded='superseded' in stages, attempt=group.get('feedback', {}).get('attempt', 1))


def _record_review(db, group, passed, reason):
    return _event(db, group, 'job.review', dict(job=contract.role_id(group['uid'], 'review'),
                  verdict='accepted' if passed else 'blocked', reason=reason,
                  creation=group['uid']))


def _decide(server, cmd):
    with jobs._transaction(server.db, write=True) as db:
        p, t, group, stages, rows = _candidate(db, cmd)
        data = dispatch_queue.data_in(db)
        check_control(server, data, group)
        uid = group['uid']
        require(server.creation_review and 'review' in stages and not set(stages).intersection(('stop', 'reject', 'saved'))
                and t['status'] == 'running' and t['version'] == group['version'],
                '验收状态已变化，不能再次决定。')
        require(p['status'] == 'active' and p['root'] == group['root']
                and p['version'] == group['project_version'], '项目已变化，请核对。')
        recovery = _recovery(group, stages)
        _consume(server, cmd['ticket'], _target(group, t, stages, recovery, cmd.get('digest')))
        if cmd['action'] == 'reject':
            require(not recovery, '已经确认过保存，请先核对原件。')
            reason = store._text(cmd, 'reason')
            require(len(reason) <= 600, '请简要说明退回原因。')
            _record_review(db, group, False, reason)
            _event(db, group, 'creation.reject', dict(uid=uid, reason=reason))
            return dict(rejected=True)
        candidate = versions.selected(stages, cmd['digest'])
        require(passed(stages, cmd['digest']), '请先核对本版全部检查和独立验收。')
        if candidate is not stages['candidate']:
            rows = _output(_task_jobs(db, group), group, stages, cmd['digest'])
        # Recheck the same snapshots the operator saw, including on recovery.
        for _ in render.pictures(_view_dir(candidate), candidate['manifest']):
            pass
        require(not any(j['status'] in oversight.ACTIVE for j in jobs.read(db, include_results=False, project_id=p['id']))
                and not any(a['write_paths'] and a['status'] in ('issued', 'active', 'returned')
                    for task in data['tasks'] if task['project_id'] == p['id'] for a in task['assignments'])
                and not any(not v['reply'] and v['task_id'] == t['id'] and v['project_id'] == p['id']
                            for v in oversight.requests(data['events'])),
                '请先核对项目在途工作和未完成审批。')
        if recovery:
            attempt = stages.get('retry', {}).get('attempt', 1) + 1
            _event(db, group, 'creation.retry', dict(uid=uid, digest=candidate['digest'],
                                                     state=recovery, attempt=attempt))
        else:
            versions.verify_target(group)
            _event(db, group, 'creation.saving', dict(uid=uid, digest=candidate['digest']))
            stages['saving'] = dict(uid=uid, digest=candidate['digest'])
    # Persist intent before touching the filesystem. On interruption no implicit retry.
    try:
        destination = str(versions.location(group))
        if 'parent' in group and 'folder' not in stages:
            ident = versions.create_folder(group)
            with jobs._transaction(server.db, write=True) as db:
                _scope(db, cmd)
                folder = dict(uid=uid, identity=ident, edition=group['edition'])
                _event(db, group, 'creation.folder', folder)
                stages['folder'] = folder
        ident = stages['folder']['identity'] if 'parent' in group else group['identity']
        if recovery != 'identical':
            files.save(destination, ident, rows, candidate['manifest'])
        require(versions.state(group, stages) == 'identical',
                '未能回读全部文件。')
        with jobs._transaction(server.db, write=True) as db:
            _scope(db, cmd)
            proof = dict(uid=uid, root=destination, manifest=candidate['manifest'], digest=candidate['digest'])
            if candidate['uid'] != uid:
                proof['file_uid'] = candidate['uid']
            if 'parent' in group:
                proof.update(edition=group['edition'], parent_event=group['parent']['event'])
            event = _event(db, group, 'creation.saved', proof)
            action = '确认已存在且一致的 ' if recovery == 'identical' else '验收并保存 '
            note = '已核对预览，' + action + str(len(rows)) + ' 个文件。回读 #' + str(event['id'])
            _record_review(db, group, True, note)
            store.apply_in(db, dict(action='task.transition', project_id=p['id'], task_id=t['id'],
                           expected_version=t['version'], source=DIALOGUE if group.get('owner') else SOURCE,
                           status='completed', evidence=note))
        return dict(saved=True, receipt=event['id'], digest=proof['digest'])
    except Exception as exc:
        with jobs._transaction(server.db, write=True) as db:
            _event(db, group, 'creation.partial', dict(uid=uid, reason=type(exc).__name__))
        raise store.StoreError('blocked', '未能确认全部保存。请关闭后点击「核对保存结果」。不会自动重写。') from exc


def command(server, cmd):
    """Inspect or reconcile historic receipts. Only dialogue sessions can launch agents."""
    action = cmd.get('action')
    require(type(action) is str and action in KEYS and set(cmd) == BASE | KEYS[action]
            and type(cmd['version']) is int and cmd['version'] > 0
            and all(type(cmd[k]) is str and cmd[k] for k in ('project_id', 'task_id')),
            '请从当前任务重新操作。', 'invalid')
    with server.gate:
        if action == 'prepare_correction':
            return _prepare(server, cmd)
        if action == 'prepare_resume':
            with jobs._transaction(server.db) as db:
                group, goal, body, proof = _resume_scope(server, db, cmd)
            return dict(ticket=_ticket(server, dict(resume=proof, group=group)), goal=goal, group=group,
                        plan=body, remaining=proof['remaining'], destination=str(versions.location(group)))
        if action == 'preview':
            return _preview(server, cmd)
        return _decide(server, cmd)
