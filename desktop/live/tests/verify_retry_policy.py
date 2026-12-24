"""Offline policy and ledger integration with simulated model and sandbox results."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from verify_creation import blocked, ROOT
import agent_models
import bridge
import chat_host
import creation_contract as contract
import dialogue
import jobs
import local_folder
import node_runtime
import observer
import project_tests
import retry_policy as policy
import workspaces as ws


def settings(path, project):
    pid = local_folder.register(path, dict(action='add', root=str(project), name=''))['project']
    view = observer.read(path, pid)
    opt = view['repair']
    assert opt['inherited'] and opt['repair'] == policy.DEFAULT
    identity = dict(project_id=pid, created_at=view['projects'][0]['created_at'])
    cmd = dict(identity, revision=opt['revision'], scope='global', repair=dict(policy.DEFAULT, checks=2))
    for bad in (dict(checks=True), dict(pause=2), dict(model=''), dict(turns=1), dict(unexpected=1)):
        blocked(agent_models.update, path, dict(cmd, repair=policy.DEFAULT | bad))
    shared = agent_models.update(path, cmd)
    blocked(agent_models.update, path, cmd)
    assert shared['inherited'] and shared['repair']['checks'] == 2
    cmd.update(scope='project', revision=shared['revision'], repair=dict(policy.DEFAULT, checks=5))
    current = agent_models.update(path, cmd)
    assert not current['inherited'] and current['repair']['checks'] == 5
    assert observer.read(path, pid)['repair'] == current
    restored = agent_models.update(path, dict(cmd, revision=current['revision'], repair=None))
    for scope, value in [('project', None), ('global', restored['shared'])]:
        same = dict(cmd, revision=restored['revision'], scope=scope, repair=value)
        assert agent_models.update(path, same) == restored
    assert restored['inherited'] and restored['repair'] == shared['repair']


def limits():
    rejected = dict(status='failed', error=dict(codexErrorInfo='cyberPolicy', message='private detail'))
    assert '安全审核' in bridge.terminal_progress(rejected) and 'private detail' not in bridge.terminal_progress(rejected)
    assert '上限' in bridge.terminal_progress(dict(status='failed', error=dict(codexErrorInfo='usageLimitExceeded')))
    assert bridge.terminal_progress(dict(status='failed', error=None)) == 'Codex 回执 · failed'
    assert bridge.terminal_progress(dict(rejected, status='completed')) == 'Codex 回执 · completed'
    proof = {}
    end = dict(can_test=False, can_review=False, can_save=False, can_revise=True, remaining=6)
    assert '提前结束' in chat_host.closing_reason(end, proof)
    assert proof['early_end'] == dict(available=['can_revise'], remaining=6)
    assert chat_host.closing_reason(dict(end, can_revise=False, note='blocked'), {}) == 'blocked'
    proof = {}
    chat_host.closing_reason(dict(end, focus_required=True, can_test=True), proof)
    assert proof['early_end']['available'] == ['can_test']
    start = dict(uid='test', repair=policy.DEFAULT, history=[], fix=True, run_tests=True)
    steps = dict(start=start, candidate=dict(digest='a'), test=dict(verdict='revise'))
    assert policy.decision(steps, 8)['failures'] == 0
    # A lead's suggestion is not a prior rejection of the same bytes.
    unchecked = dict(start=start, candidate=steps['candidate'])
    original = dict(steps, start=dict(start, history=policy.history(unchecked)))
    assert not policy.decision(original, 6)['needs_audit']
    assert policy.repair_cost(unchecked | {'start': dict(start, run_tests=False)}) == 2
    assert policy.repair_cost(steps | {'start': dict(start, run_tests=False)}) == 3
    start['history'] = policy.history(steps)
    assert policy.decision(steps, 6)['needs_audit']  # repeated bytes
    steps['candidate']['digest'] = 'b'
    assert not policy.decision(steps, 6)['needs_audit']
    assert not policy.decision(steps, 6).get('audit_at_risk')
    assert policy.decision(steps, 5)['audit_at_risk']
    start['history'] = policy.history(steps)
    steps['candidate']['digest'] = 'c'
    assert policy.decision(steps, 4)['needs_audit']
    blocked_test = dict(steps, test=dict(verdict='blocked'), verification=dict(passed=False))
    assert policy.decision(blocked_test, 4)['manual'] and not dialogue.next_checks(blocked_test, 4, True)
    report = dict(verdict='revise', previous=dict(verdict='pass'))
    fallback = dict(steps, start=dict(start, owner='lead', run_tests=False,
                    feedback=dict(candidate=dict(digest='b'))), test=report, review=report)
    assert dialogue.work.eligible(fallback) == ['b'] and not dialogue.next_checks(fallback, 4, True)
    assert not policy.decision(fallback, 4).get('manual')
    assert policy.decision(steps, 3)['manual']
    pending = dict(steps, start=dict(start, feedback=dict(candidate=dict(digest='b'),
                   verification=dict(passed=True, digest='b'))), test=report,
                   verification=dict(passed=True, digest='c'))
    assert dialogue.next_checks(pending, 1, True) == {'review_files'}
    for option in (dict(deadline=1), dict(repair=dict(policy.DEFAULT, pause=2, after=1)),
                   dict(feedback=dict(candidate=dict(digest='b'), verification=dict(passed=True, digest='other')))):
        assert not dialogue.next_checks(dict(pending, start=pending['start'] | option), 1, True)
    assert not dialogue.next_checks(dict(pending, test=dict(report, verdict='blocked')), 1, True)
    assert not dialogue.next_checks(dict(pending, verification=dict(passed=False, digest='c')), 1, True)
    assert not dialogue.next_checks(pending, 0, True)
    steps['audit'] = dict(verdict='pass', summary='pass')
    assert policy.decision(steps, 3)['manual']
    steps['audit']['verdict'] = 'revise'
    assert not policy.decision(steps, 3).get('manual')
    assert policy.decision(steps, 3)['streak'] == 0
    start['history'] = policy.history(steps)
    del steps['audit']
    assert policy.decision(steps, 8)['manual']
    assert policy.decision(steps, 3)['streak'] == 1
    start['deadline'] = 1
    assert '时限' in policy.decision(steps, 8)['manual']


def issues():
    pair = dict(issue_id='K-2', hypothesis='A', probe='isolate')
    group = dict(uid='first', contract=contract.CURRENT)
    blocked(policy.investigation, group, dict(pair, progress='same', finding='new'))
    blocked(policy.investigation, group, dict(pair, issue_id=' '))
    first = policy.investigation(group, pair)
    group.update(uid='a', feedback=dict(investigation=first))
    step = dict(start=group, candidate=dict(digest='a'), test=dict(verdict='revise', evidence='fail',
                observation=dict(trigger='changed', expected='ok', observed='failure')))
    assert policy.reassess(step)['links'] == [dict(uid='a', issue_id='K-2')]
    assert policy.reassess(dict(start=group))['previous_check'] == first
    blocked(policy.investigation, group, pair)
    again = dict(pair, progress='same', finding='failed at original input')
    blocked(policy.investigation, group, dict(again, exclusion='ruled out'))
    blocked(policy.investigation, group, dict(again, progress='unknown', exclusion='ruled out'))
    other = policy.investigation(group, dict(again, hypothesis='B', exclusion='negative control'))
    assert other['compares'] == 'a'
    group.update(uid='b', feedback=dict(investigation=other), history=policy.history(step))
    step['test']['observation'] = dict(trigger='rephrased', expected='ok', observed='failure')
    assessment = policy.reassess(step)
    assert assessment['matched'] == [] and assessment['links'][-1]['compares'] == 'a'
    assert 'negative control' not in str(contract.check_context(dict(step, candidate=dict(manifest=[]))))
    assert policy.investigation(group, dict(again, hypothesis='B'))['compares'] == 'b'
    blocked(policy.investigation, group, dict(again, restore='a'))
    reopened = policy.investigation(group, dict(again, reopen='changed premise'))
    assert reopened['compares'] == 'b'
    group.update(uid='c', feedback=dict(investigation=reopened), history=policy.history(step))
    assert policy.investigation(group, again)['compares'] == 'c'
    group['history'].insert(0, dict(uid='before', summary='', observations=[
        dict(trigger='unique-original', expected='ok', observed='failure')]))
    group.update(requested=[], brief=dict(names=[], summary='', criteria=''))
    step['plan'] = group['brief']
    assert 'unique-original' in contract.assignment('build', 'goal', step)
    assert 'unique-original' in str(contract.check_context(dict(step, candidate=dict(manifest=[]))))
    third = dict(pair, issue_id='K-3')
    assert policy.investigation(group, third) == third
    assert policy.reassess(step)['same_hypothesis']
    group.update(uid='d', feedback=dict(investigation=third), history=policy.history(step))
    assert not policy.reassess(step)['same_hypothesis']


def evidence():
    start = dict(uid='u', owner='lead', repair=policy.DEFAULT, history=[], fix=True,
                 contract=contract.CURRENT, run_tests=True)
    point = dict(passed=False, evidence='incomplete', outcome='unconfirmed')
    steps = dict(start=start, candidate=dict(digest='a', checkpoint=point))
    decision = policy.decision(steps, 9)
    assert decision['unconfirmed'] and not decision['needs_audit'] and not policy.history(steps)[0]['failed']
    assert not dialogue.documented(steps) and dialogue.next_checks(steps, 9, True) == {'revise_files'}
    blocked(dialogue.revision_reason, steps, {})
    assert policy.history(dict(steps, start=dict(start, contract=10)))[0]['failed']
    assert contract.schema_for('audit', 10) == contract.CHECK
    assert contract.schema_for('audit', contract.CURRENT) == contract.AUDIT
    run = dict(point, uid='u', digest='a', job='j', thread='t', turn='n', call='c', network=False,
               sandbox='readOnly', tests=0, exit_code=124)
    job = dict(request_id='j', thread_id='t', turn_id='n', receipts=dict(finished=dict(test_run=run)))
    state = dict(start=start, candidate=dict(digest='a'), verification=run)
    project_tests.verify(state, job)
    for bad in ('failed', 'passed', None):
        run['outcome'] = bad
        blocked(project_tests.verify, state, job)
    del run['outcome']
    project_tests.verify(dict(state, start=dict(start, contract=10)), job)
    assert not dialogue.documented(state)
    state['test'] = dict(verdict='revise', evidence='independent finding')
    assert dialogue.documented(state)
    obs = dict(trigger='invoke', expected='ok', observed='error')
    state['test']['observation'] = obs
    pair = dict(hypothesis='prior cause', probe='isolate input')
    blocked(dialogue.revision_reason, state, dict(probe='alone'))
    blocked(dialogue.revision_reason, state, dict(pair, hypothesis='x'*601))
    legacy = dict(state, start=dict(start, contract=12))
    blocked(dialogue.revision_reason, legacy, pair)
    assert policy.reassess(legacy) == {}
    start['feedback'] = dialogue.revision_reason(state, pair)
    start['history'] = policy.history(state)
    state['candidate'] = dict(digest='different', manifest=[])
    assert policy.reassess(state)['same_hypothesis']
    for change, expected in (({}, [True]), (dict(observed='new'), [False]), (dict(expected='new'), [])):
        state['test']['observation'] = dict(obs, **change)
        assert [m['same_result'] for m in policy.reassess(state)['matched']] == expected
    assert 'test' not in contract.check_context(state)
    for mode in ('auto', 'blind', 'agent'):
        start['repair'] = dict(policy.DEFAULT, mode=mode)
        instruction = contract.assignment('audit', 'goal', state)
        assert 'invoke' in instruction and 'prior cause' not in instruction
        assert ('independent finding' in instruction) == (mode == 'agent')
    start['repair'] = dict(policy.DEFAULT)
    draft = dict(goal='initial goal', files=[], issue='old idea', evidence='suggestion', observations=[obs])
    resumed = dict(state, start=dict(start, draft=draft, history=[]), candidate=dict(digest='a', manifest=[]))
    for role in ('test', 'review'):
        prompt = contract.assignment(role, 'goal', dict(resumed, start=dict(resumed['start'], requested=[])))
        assert 'initial goal' in prompt and 'invoke' in prompt and 'old idea' not in prompt and 'suggestion' not in prompt
    resumed['candidate']['checkpoint'] = dict(evidence='just failed')
    assert 'just failed' in contract.assignment('audit', 'goal', resumed)
    # A zero balance changes dispatch, not already verified save permission.
    checked = dict(start=dict(start, run_tests=False), candidate=dict(digest='a'), review=dict(verdict='pass'))
    session = object.__new__(dialogue.Session)
    session.task, session.group, session.fix = 't', checked['start'], True
    for session.save in (False, True):
        view = session._view(checked, 0, None)
        assert view['can_save'] == session.save and view['eligible_digests'] == ['a']
        assert not any(view[k] for k in ('can_review', 'can_revise', 'can_test'))


def workflow(folder, work, outcome, *, turns='policy', current=False):
    path, project = work/'control.db', folder/'project'
    project.mkdir()
    settings(path, project)
    owner = str(uuid4())
    roles = []
    src = (ROOT/'README.md').read_text(encoding='utf8').splitlines()
    recovery = outcome in ('checkpoint', 'short', 'syntax', 'disabled', 'no_fix')
    hosted = outcome in ('fallback', 'both_rejected', 'timeout', 'blocked', 'review_path',
                         'resume', 'dispute', 'pause', 'unfinished', 'review', 'environment')
    name = 'test_repair.py' if recovery or hosted else 'README.md'

    def suite(exe, folder, manifest, *, root=None):
        if outcome == 'environment' and roles[-1] == 'test':
            raise node_runtime.Unavailable('Node.js 检查受阻')
        if outcome in ('timeout', 'blocked') and roles[-1] == 'test':
            run = project_tests.outcome('unittest', dict(exitCode=124, stdout='', stderr=''))
            return dict(run, duration_ms=30000, sandbox='readOnly', network=False, files=[name],
                        runner='unittest', probe_sha256=manifest[0]['sha256'])
        passed = hosted or roles.count('build') > 1
        return dict(passed=passed, outcome='passed' if passed else 'failed',
                    tests=1, duration_ms=1, exit_code=int(not passed),
                    evidence='verified-failure' if not passed else 'ok', sandbox='readOnly', network=False,
                    files=[name], runner='unittest', probe_sha256=manifest[0]['sha256'],
                    output_sha256=ws.digest(b'output'))

    def host(db, config, cmd, gate, recheck, schema, env, **kw):
        assert config['exe'] == 'offline'
        rid = cmd['request_id']
        role = rid.split('-')[-1]
        roles.append(role)
        recheck()
        thread = str(uuid4())
        jobs.update(db, rid, status='starting', thread_id=thread, receipt=('sandbox',
            dict(write_denied=True, sha256=ws.digest((env.folder/'request.txt').read_bytes()))))
        jobs.update(db, rid, progress=role, receipt=('thread',dict(model=cmd['model'], workspace=rid,
            effort='high', login='chatgpt', sandbox='readOnly', network=False)))
        jobs.mark_sending(db, rid, thread)
        turn = str(uuid4())
        jobs.update(db, rid, status='running', turn_id=turn, receipt=('started', {}))
        finished = dict(process_closed=True, outcome='completed')
        checker = kw.get('checker')
        if checker:
            if hosted:
                i = roles.count('build')
                text = f'v = {i}\n'
                row = dict(name=name, text=text) if i == 1 else dict(name=name, parts=[
                    dict(first=0, last=0, source='', text=text)])
                assert checker.check('0', dict(files=[row]))['passed']
                if i > 1:
                    assert 'offline-test' in cmd['instruction']
                if i == 4:
                    assert 'offline-audit' in cmd['instruction']
                answer = dict(status='ready', summary=str(i))
            elif len(roles) == 1:
                for i in range(3):
                    text = 'pass' if i < 2 and outcome != 'syntax' else 'def'
                    result = checker.check(str(i), dict(files=[dict(name=name, text=text)]))
                    assert result['stage'] == ('tests' if text == 'pass' else 'syntax')
                assert result['remaining'] == 0 and not (work/rid.split('-')[1]/'check-2').exists()
                answer = dict(status='blocked', summary='syntax')
            else:
                assert 'verified-failure' in cmd['instruction']
                assert ('offline-audit' in cmd['instruction']) == (outcome != 'disabled')
                assert (env.folder/'previous'/name).read_text() == 'pass'
                row = dict(name=name, parts=[dict(first=0, last=0, source='', text='pass\n')])
                assert checker.check('0', dict(files=[row]))['passed']
                answer = dict(status='ready', summary='fixed')
            finished['self_check'] = checker.proof
        elif role == 'build':
            i = roles.count('build')
            text = '\n'.join(src[:i+2])
            row = dict(name=name, text=text) if i == 1 else dict(name=name, parts=[
                dict(first=0, last=0, source='', text=text)])
            answer = dict(status='ready', files=[row], summary=str(i))
            if i == 4:
                assert (env.folder/'previous'/name).read_text(encoding='utf8') == '\n'.join(src[:3])
                assert '已回退' in cmd['instruction'] and '对应本次 previous/' not in cmd['instruction']
        else:
            if role in ('test', 'review') and 'audit' in roles:
                assert 'offline-probe' in cmd['instruction'] and 'offline-audit' not in cmd['instruction']
            if kw.get('testing'):
                finished['test_run'] = dict(kw['testing'](), thread=thread, turn=turn, call='suite')
                if outcome == 'unfinished' and roles.count('build') == 2:
                    jobs.update(db, rid, status='failed', progress='failed',
                                receipt=('finished', dict(finished, outcome='failed')))
                    return
            ok = (outcome in ('accepted','resume') and roles.count('build') == 4) or (recovery and role != 'audit')
            if outcome == 'review' and role == 'test' and roles.count('build') == 2:
                ok = True
            if role == 'audit' and outcome == 'dispute':
                ok = True
            verdict = 'pass' if ok else 'revise'
            if role == 'test' and outcome in ('timeout', 'blocked', 'review_path'):
                verdict = 'blocked' if outcome == 'blocked' else 'pass'
            answer = dict(verdict=verdict, summary=role, evidence='offline-'+role)
            if role == 'audit':
                assert schema == contract.AUDIT
                answer['recheck'] = 'offline-probe'
                assert 'offline-test' not in cmd['instruction'] and not (env.folder/'previous').exists()
                if recovery:
                    assert 'verified-failure' in cmd['instruction'] and (env.folder/'candidate'/name).read_text() == 'pass'
            if schema in (contract.COMPARE, contract.RETEST_COMPARE):
                answer['previous'] = dict(answer, verdict='pass' if outcome == 'fallback' else 'revise')
            if schema in (contract.RETEST_COMPARE, contract.RETEST_CHECK):
                answer['observation'] = dict(trigger='invoke', expected='ok', observed='error') if verdict == 'revise' else dict(trigger='', expected='', observed='')
                if roles.count('build') > 1 and hosted and outcome not in ('timeout', 'blocked'):
                    assert 'regression' in cmd['instruction']
        raw = contract.encode(answer)
        jobs.update(db, rid, status='completed', result=checker.result(raw) if checker else raw,
                    receipt=('finished',finished))

    with patch.object(dialogue, 'DB', path), patch.object(ws, 'SCRATCH', work), patch.object(project_tests, 'run', suite), \
            patch.object(bridge, 'execute', host), patch.object(dialogue.work, 'setup',
                lambda server, enabled: vars(server).update(creating=set(), creation_tickets={},
                                                            creation_review=True, creation_enabled=True, creation_exe='offline')):
        session = dialogue.Session(str(project), goal=src[0].strip(), turns=4 if outcome == 'short' else turns,
                                   save=True, run_tests=recovery or hosted, fix=outcome != 'no_fix',
                                   repair=dict(mode='auto' if recovery else 'blind', checks=3,
                                               audits=0 if outcome == 'disabled' else 1, minutes=5))
        if hosted and not current:
            session.attach(owner, turn=str(uuid4()), host=dict(model=session.models['plan']))
        else:
            session.attach(owner)
        args = dict(names=[name], brief=name, criteria=name)
        if outcome == 'syntax':
            reply, view = chat_host.tool_output(session, 'make_files', args)
            assert not reply['success'] and view['stopped'] and roles == ['build']
            return
        view = session.call('make_files', args)
        first = view['candidate']['digest']
        if hosted:
            assert not list(work.glob('*/check-*')), '已落库的候选不应留下自检副本'
            if outcome == 'environment':
                reply, value = chat_host.tool_output(session, 'test_files', {})
                assert not reply['success'] and value['stopped'] and session.stopped
                blocked(session.call, 'revise_files', {})
                assert roles == ['build', 'test'] and not list(project.iterdir())
                return
            def tool(name):
                reply, value = chat_host.tool_output(session, name, {})
                assert reply['success'], reply
                return value
            if outcome in ('timeout', 'blocked'):
                view = tool('test_files')
                assert view['remaining'] == 8 and not view['can_review'] and not view['can_save']
                if outcome == 'blocked':
                    assert view['stopped'] and not view['can_revise']
                    blocked(session.call, 'revise_files', dict(focus=name))
                else:
                    for i in range(3):
                        assert view['focus_required'] and view['repair']['unconfirmed']
                        assert view['repair']['failures'] == view['repair']['audits'] == 0
                        assert not view['can_review'] and not view['can_save']
                        blocked(session.call, 'revise_files', {})
                        assert roles == ['build', 'test'] * (i+1)
                        if i < 2:
                            session.call('revise_files', dict(focus=name))
                            view = tool('test_files')
                return
            if outcome == 'review_path':
                for i, left in enumerate((7, 4, 1)):
                    assert tool('test_files')['can_review']
                    view = tool('review_files')
                    assert view['remaining'] == left and view['repair']['streak'] == i
                    assert view['repair']['repair_cost'] == 3 and view['repair']['audit_repair_cost'] == 4
                    assert bool(view['repair'].get('audit_at_risk')) == (i == 1)
                    if i < 2:
                        assert view['can_revise'] and tool('revise_files')['can_test']
                assert view['stopped'] and roles == ['build', 'test', 'review'] * 3
                return
            assert tool('test_files')['can_revise'] and roles == ['build','test']
            revision = tool('revise_files')
            assert revision['can_test']
            if outcome == 'unfinished':
                reply, value = chat_host.tool_output(session, 'test_files', {})
                assert not reply['success'] and value['stopped'] and session.stopped
                session.record('returned', receipt=None, outcome='completed', goal_sha256=ws.digest(session.goal.encode()))
                with jobs._transaction(path) as db:
                    data, runs = dialogue.store.read(db), jobs.read(db)
                source = dict(owner=owner, turn=session.turn)
                select = dialogue.work.selection
                p = data['projects'][0]
                draft = select(data, runs, p, source)['draft']
                assert draft['digest'] == revision['candidate']['digest'] and draft['unreviewed'] and draft['run_tests']
                blocked(dialogue.work._verified, data, runs, session.group)
                for key in source:
                    blocked(select, data, runs, p, source | {key: str(uuid4())})
                blocked(select, data, runs[:-1], p, source)
                blocked(select, data, runs[:-1] + [dict(runs[-1], status='unknown')], p, source)
                for key in ('digest', 'probe_sha256', 'thread', 'output_sha256', 'job'):
                    broken = deepcopy(runs)
                    del broken[-1]['receipts']['finished']['test_run'][key]
                    blocked(select, data, broken, p, source)
                folder = work/draft['uid']/runs[-1]['request_id']/'candidate'
                (folder/name).write_text('changed', encoding='utf8')
                blocked(select, data, runs, p, source)
                assert roles == ['build','test']*2 and not list(project.iterdir())
                return
            second = tool('test_files')
            if outcome in ('fallback', 'both_rejected'):
                assert roles == ['build','test']*2 and second['remaining'] == turns - 4
                assert not second['can_save']
                if outcome == 'both_rejected':
                    assert second['stopped'] and not second['can_review']
                    blocked(session.call, 'review_files', {})
                    return
                assert second['can_review'] and second['can_revise'] == (turns >= 7)
                if turns < 7:
                    blocked(session.call, 'revise_files', {})
                if current:
                    session = dialogue.Session(str(project), task=session.task)
                    session.attach(owner)
                accepted = tool('review_files')
                assert accepted['remaining'] == turns - 5 and accepted['eligible_digests'] == [first]
                blocked(session.call, 'deliver_files', dict(digest=revision['candidate']['digest']))
                assert session.call('deliver_files', dict(digest=first))['receipt']
                assert (project/name).read_text().strip() == 'v = 1'
                return
            assert roles == ['build','test']*2 and second['remaining'] == 6
            assert second['candidate']['digest'] == revision['candidate']['digest']
            assert 'project_tests' in revision and 'project_tests' not in second
            if outcome == 'review':
                assert second['can_review']
                rejected = tool('review_files')
                assert rejected['can_revise'] and rejected['review']['evidence'] == 'offline-review'
                assert rejected['candidate'] == second['candidate'] and rejected['remaining'] == 5
                assert roles == ['build','test']*2 + ['review']
                return
            assert second['can_revise'] and second['test']['evidence'] == 'offline-test'
            assert second['repair']['revisions'] == 1 and tool('revise_files')['can_test']
            third = tool('test_files')
            assert roles == ['build','test']*3 + ['audit']
            if outcome == 'dispute':
                assert third['stopped'] and len(roles) == 7 and '评审' in third['repair']['manual']
                assert 'next' not in third and 'project_tests' not in third
                return
            assert third['audit']['evidence'] == 'offline-audit' and third['remaining'] == 3
            assert third['can_revise'] and tool('revise_files')['remaining'] == 2
            final = tool('test_files')
            assert len(roles) == 9
            if outcome == 'pause':
                assert final['stopped'] and final['repair']['failures'] == 3
                blocked(session.call, 'revise_files', {})
                return
            assert final['can_review'] and not final['can_save']
            approved = tool('review_files')
            assert len(roles) == 10 and approved['can_save'] and approved['remaining'] == 0
            usage = session.usage()
            assert [item['role'] for item in usage] == roles
            assert sum(item.get('runs', 0) for item in usage) == 4
            session.call('deliver_files', dict(digest=approved['candidate']['digest']))
            return
        if recovery:
            assert view['candidate']['checkpoint']['check'] == 1
            assert (work/session.group['uid']/'check-1'/name).read_text() == 'pass'
            assert not any(view[k] for k in ('can_test','can_review','can_save','eligible_digests'))
            blocked(session.call, 'deliver_files', dict(digest=first))
            blocked(session.call, 'test_files', {})
            if outcome in ('short', 'no_fix'):
                assert roles == ['build'] and view['stopped'] and not view['can_revise']
                blocked(session.call, 'revise_files', {})
                return
            assert view['can_revise'] and view['repair']['failures'] == 0
            session = dialogue.Session(str(project), task=session.task)
            session.attach(owner)
            assert session.call('revise_files', {})['can_test']
            assert session.call('test_files', {})['can_review']
            approved = session.call('review_files', {})
            assert first not in approved['eligible_digests']
            session.call('deliver_files', dict(digest=approved['candidate']['digest']))
            assert roles == ['build'] + ([] if outcome == 'disabled' else ['audit']) + ['build','test','review']
            return
        for i in range(4):
            view = session.call('test_files', {})
            if i == 3:
                break
            assert view['can_revise'] and view['repair']['failures'] == i
            assert view['repair']['remaining'] == view['remaining'] and 'revise_files({})' in view['next']
            assert ('audit' in view) == (i == 2)
            if i:
                assert view['profile']['host_s']['total'] == len(roles)
            # Reattach to the same task; counters and permissions follow the ledger.
            session = dialogue.Session(str(project), task=session.task)
            session.attach(owner)
            assert session.repair['checks'] == 3
            if outcome == 'expired':
                with patch.object(dialogue.time, 'time', return_value=session.group['deadline']):
                    assert '时限' in session.call('revise_files', {})['repair']['manual']
                blocked(session.call, 'revise_files', {})
                assert roles == ['build', 'test']
                return
            blocked(session.call, 'revise_files', dict(restore='unrelated'))
            if i:
                assert 'decision_note' in view and view['reassessment']['matched'][0]['same_result']
                assert view['reassessment']['same_hypothesis'] == (i == 2)
            args = dict(hypothesis='prior cause', probe='isolate input')
            if outcome == 'accepted':
                args['issue_id'] = 'K-2'
                if i:
                    assert len(view['reassessment']['links']) == i
                    args.update(progress='same', finding='reproduced')
            session.call('revise_files', dict(args, restore=first) if i == 2 else args)
        assert roles == ['build','test']*3 + ['audit','build','test']
        if outcome == 'accepted':
            assert view['can_review'] and not view['can_save']
            approved = session.call('review_files', {})
            assert approved['can_save'] and approved['remaining'] == 0
            session.call('deliver_files', dict(digest=approved['candidate']['digest']))
            assert (project/name).read_text(encoding='utf8') == '\n'.join(src[:6])
        else:
            assert view['repair']['manual'] and not view['can_revise']
            assert 'next' not in view
            blocked(session.call, 'revise_files', {})
            assert not list(project.iterdir())
            detail = observer.read(path)['detail']
            assert '人工审核' in detail['stop'] and detail['repair']['audits'] == 1
            source = dict(owner=owner, paused=session.task)
            blocked(lambda: dialogue.Session(str(project), goal=session.goal, source=source, turns=3))
            blocked(lambda: dialogue.Session(str(project), goal=name, source=dict(source, owner=str(uuid4())), turns=3))
            next_session = dialogue.Session(str(project), goal=name, source=source, turns=3)
            next_session.attach(owner)
            assert next_session.call('inspect_files', {})['source']['digest'] == view['candidate']['digest']
            assert len(roles) == 9


if __name__ == '__main__':
    limits()
    issues()
    evidence()
    for turns, current, outcome in ((5, False, 'fallback'), (6, True, 'fallback'),
                                    (7, False, 'fallback'), (5, True, 'both_rejected')):
        with TemporaryDirectory() as tmp, TemporaryDirectory(dir=ROOT, prefix='check-repair-') as work:
            workflow(Path(tmp).resolve(), Path(work), outcome, turns=turns, current=current)
    for outcome in ('timeout', 'blocked', 'review_path', 'environment', 'review', 'unfinished', 'resume',
                    'pause', 'dispute', 'rejected', 'accepted', 'expired', 'checkpoint', 'short',
                    'syntax', 'disabled', 'no_fix'):
        with TemporaryDirectory() as tmp, TemporaryDirectory(dir=ROOT, prefix='check-repair-') as work:
            workflow(Path(tmp).resolve(), Path(work), outcome)
    print('Offline checks passed: inheritance, budgets, audit, reattachment, rollback, manual stop and delivery.')
