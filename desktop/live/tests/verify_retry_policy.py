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
    start = dict(uid='test', repair=policy.DEFAULT, history=[], fix=True, run_tests=True)
    steps = dict(start=start, candidate=dict(digest='a'), test=dict(verdict='revise'))
    assert policy.decision(steps, 8)['failures'] == 0
    start['history'] = policy.history(steps)
    assert policy.decision(steps, 6)['needs_audit']  # repeated bytes
    steps['candidate']['digest'] = 'b'
    assert not policy.decision(steps, 6)['needs_audit']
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
    steps['audit'] = dict(verdict='pass', summary='pass')
    assert policy.decision(steps, 3)['manual']
    steps['audit']['verdict'] = 'revise'
    assert not policy.decision(steps, 3).get('manual')
    start['history'] = policy.history(steps)
    del steps['audit']
    assert policy.decision(steps, 8)['manual']
    start['deadline'] = 1
    assert '时限' in policy.decision(steps, 8)['manual']


def workflow(folder, work, outcome):
    path, project = work/'control.db', folder/'project'
    project.mkdir()
    settings(path, project)
    owner = str(uuid4())
    roles = []
    src = (ROOT/'README.md').read_text(encoding='utf8').splitlines()
    recovery = outcome in ('checkpoint', 'short', 'syntax', 'disabled', 'no_fix')
    hosted = outcome in ('resume', 'dispute', 'pause', 'unfinished', 'review', 'environment')
    name = 'test_repair.py' if recovery or hosted else 'README.md'

    def suite(exe, folder, manifest, *, root=None):
        if outcome == 'environment' and roles[-1] == 'test':
            raise node_runtime.Unavailable('Node.js 检查受阻')
        passed = hosted or roles.count('build') > 1
        return dict(passed=passed, tests=1, duration_ms=1, exit_code=int(not passed),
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
            answer = dict(verdict=verdict, summary=role, evidence='offline-'+role)
            if role == 'audit':
                assert 'offline-test' not in cmd['instruction'] and not (env.folder/'previous').exists()
                if recovery:
                    assert 'verified-failure' in cmd['instruction'] and (env.folder/'candidate'/name).read_text() == 'pass'
            if schema == contract.COMPARE:
                answer['previous'] = dict(answer, verdict='revise')
        raw = contract.encode(answer)
        jobs.update(db, rid, status='completed', result=checker.result(raw) if checker else raw,
                    receipt=('finished',finished))

    with patch.object(dialogue, 'DB', path), patch.object(ws, 'SCRATCH', work), patch.object(project_tests, 'run', suite), \
            patch.object(bridge, 'execute', host), patch.object(dialogue.work, 'setup',
                lambda server, enabled: vars(server).update(creating=set(), creation_tickets={},
                                                            creation_review=True, creation_enabled=True, creation_exe='offline')):
        session = dialogue.Session(str(project), goal=src[0].strip(), turns=4 if outcome == 'short' else 'policy',
                                   save=True, run_tests=recovery or hosted, fix=outcome != 'no_fix',
                                   repair=dict(mode='auto' if recovery else 'blind', checks=3,
                                               audits=0 if outcome == 'disabled' else 1, minutes=5))
        if hosted:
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
            session.call('revise_files', dict(restore=first) if i == 2 else {})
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
    for outcome in ('environment', 'review', 'unfinished', 'resume', 'pause', 'dispute', 'rejected', 'accepted', 'expired', 'checkpoint', 'short', 'syntax', 'disabled', 'no_fix'):
        with TemporaryDirectory() as tmp, TemporaryDirectory(dir=ROOT, prefix='check-repair-') as work:
            workflow(Path(tmp).resolve(), Path(work), outcome)
    print('Offline checks passed: inheritance, budgets, audit, reattachment, rollback, manual stop and delivery.')
