"""Offline checks of historical policy, budgets, verification and diagnostic evidence."""
from pathlib import Path
from tempfile import TemporaryDirectory

from verify_creation import blocked
import agent_models
import bridge
import creation
import creation_contract as contract
import local_folder
import observer
import project_tests
import retry_policy as policy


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
    assert policy.decision(blocked_test, 4)['manual']
    report = dict(verdict='revise', previous=dict(verdict='pass'))
    fallback = dict(steps, start=dict(start, owner='lead', run_tests=False,
                    feedback=dict(candidate=dict(digest='b'))), test=report, review=report)
    assert creation.eligible(fallback) == ['b']
    assert not policy.decision(fallback, 4).get('manual')
    assert policy.decision(steps, 3)['manual']
    pending = dict(steps, start=dict(start, feedback=dict(candidate=dict(digest='b'),
                   verification=dict(passed=True, digest='b'))), test=report,
                   verification=dict(passed=True, digest='c'))
    assert policy.decision(pending, 1)['review_only']
    for option in (dict(deadline=1), dict(repair=dict(policy.DEFAULT, pause=2, after=1)),
                   dict(feedback=dict(candidate=dict(digest='b'), verification=dict(passed=True, digest='other')))):
        assert policy.decision(dict(pending, start=pending['start'] | option), 1)['manual']
    assert policy.decision(dict(pending, test=dict(report, verdict='blocked')), 1)['manual']
    assert policy.decision(dict(pending, verification=dict(passed=False, digest='c')), 1)['manual']
    assert policy.decision(pending, 0)['manual']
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
    state['test'] = dict(verdict='revise', evidence='independent finding')
    obs = dict(trigger='invoke', expected='ok', observed='error')
    state['test']['observation'] = obs
    pair = dict(hypothesis='prior cause', probe='isolate input')
    blocked(policy.investigation, start, dict(probe='alone'))
    blocked(policy.investigation, start, dict(pair, hypothesis='x'*601))
    legacy = dict(state, start=dict(start, contract=12))
    blocked(policy.investigation, legacy['start'], pair)
    assert policy.reassess(legacy) == {}
    start['feedback'] = dict(investigation=policy.investigation(start, pair))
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
    assert creation.eligible(checked) == ['a']
    assert policy.decision(checked, 0)['remaining'] == 0


if __name__ == '__main__':
    limits()
    issues()
    evidence()
    with TemporaryDirectory() as folder:
        root = Path(folder).resolve()
        project = root/'project'
        project.mkdir()
        settings(root/'control.db', project)
    print('Offline historical policy, budget, stop, prior candidate and evidence checks passed.')
