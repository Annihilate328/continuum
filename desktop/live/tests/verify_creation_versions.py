"""Real repository documents and code in disposable folders. No jobs or artificial receipts."""
from pathlib import Path
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import patch
import json
import os
import tempfile

from verify_creation import actual, blocked, files, ROOT, LIVE
import creation
import creation_check
import creation_versions as versions
import creation_contract as contract
import chat_host
import dialogue
import dialogue_relay
import project_tests
from dialogue import arguments, next_checks, revision_reason


def self_check(rows):
    contents = {r['name']: r['text'].encode() for r in rows}
    group = dict(contract=contract.CURRENT, requested=list(contents), parent={}, run_tests=True)
    assert contract.self_check(group, 'build') and not contract.self_check(group, 'test')
    assert not contract.self_check(dict(group, contract=5), 'build')
    assert not contract.self_check(dict(group, run_tests=False), 'build')
    blocked(creation_check.Check, dict(group, run_tests=False), contract.EDIT, None)
    checker = creation_check.Check(dict(group, contract=6), contract.EDIT, None)
    whole = [dict(name=n, parts=[]) for n in contents]
    script = rows[2]
    source = dict(source=script['name'], first=1, last=len(script['text'].splitlines()), text='')
    extra = dict(source='', first=0, last=0, text='\n}')
    broken = list(whole)
    broken[2] = dict(name=script['name'], parts=[source, extra])
    with patch.object(versions, 'working_copy', return_value=contents):
        short = creation_check.Check(dict(group, repair=dict(checks=1)), contract.EDIT, None)
        assert short.check('1', dict(files=broken))['remaining'] == 0
        blocked(short.check, '2', dict(files=whole))
        failed = checker.check('1', dict(files=broken))
        assert not failed['passed'] and script['name'] in failed['error']
        assert checker.check('2', dict(files=[whole[2]]))['passed']
        assert checker.proof['sha256'] == contract.stamp(whole)
        assert json.loads(checker.result(''))['files'] == whole
        assert not checker.check('3', dict(files=broken))['passed']
        assert 'sha256' not in checker.proof and not json.loads(checker.result(''))['files']
        blocked(checker.check, '3', dict(files=whole))
    checker = creation_check.Check(group, contract.EDIT, None)
    failure = project_tests.outcome('node:test', dict(exitCode=124, stderr='',
        stdout='not ok 1 - '+script['name']+'\n'+'x'*2000+'\nok 2 - '+rows[1]['name']))
    assert all(t in failure['evidence'] for t in ('超时', '缺少完整统计', script['name'], rows[1]['name']))
    output = '测试\n'*5000 + 'not ok 1 - 第一处\n' + 'x'*2000 + '\nnot ok 2 - 第二处\n# tests 2\n# fail 2\n'
    detail = project_tests.outcome('node:test', dict(exitCode=1, stderr='', stdout=output))
    assert not detail['passed'] and detail['tests'] == 2 and len(detail['evidence']) < 1700
    assert all(t in detail['evidence'] for t in ('第一处','第二处'))
    oversized = 'x'*project_tests.LIMIT + '\n# tests 1\n# fail 0\n'
    assert detail['outcome'] == 'failed' and failure['outcome'] == 'unconfirmed'
    assert project_tests.outcome('node:test', dict(exitCode=0, stderr='', stdout=oversized))['outcome'] == 'unconfirmed'
    assert project_tests.outcome('node:test', dict(exitCode=1, stderr='', stdout=output+oversized))['outcome'] == 'unconfirmed'
    for code, count, end, expected in ((0, 0, 'OK', 'unconfirmed'), (0, 1, 'OK (skipped=1)', 'unconfirmed'),
                                       (1, 1, 'FAILED (errors=1)', 'unconfirmed'), (0, 1, 'OK', 'passed'),
                                       (1, 1, 'FAILED (failures=1)', 'failed'), (124, 1, 'OK', 'unconfirmed')):
        run = project_tests.outcome('unittest', dict(exitCode=code, stdout='',
                                    stderr=f'Ran {count} tests in 0.00s\n\n{end}\n'))
        assert run['outcome'] == expected and run['passed'] == (expected == 'passed')
    with patch.object(versions, 'working_copy', return_value=contents), \
            patch.object(checker, 'test', side_effect=[failure, dict(passed=True, tests=1, duration_ms=1)]) as run:
        assert not checker.check('1', dict(files=broken))['passed'] and not run.called
        assert checker.check('2', dict(files=[whole[2]]))['error'] == failure['evidence']
        assert not json.loads(checker.result(''))['files']
        changed = dict(name=script['name'], parts=[source, dict(extra, text='\n')])
        assert checker.check('3', dict(files=[changed]))['tests'] == 1
        assert checker.proof['call'] == '3' and run.call_count == 2
        assert not checker.check('4', dict(files=broken))['passed']
        blocked(checker.check, '5', dict(files=whole))
        assert not json.loads(checker.result(''))['files']
    html = rows[1]['name']
    blocked(creation_check.syntax, html, '<script>\n'+script['text']+'\n}</script>')
    blocked(creation_check.syntax, rows[4]['name'], rows[4]['text']+'\n}')


def projections(rows, manifest):
    html = rows[1]['name']
    scope = project_tests.scope([html])
    assert '浏览器' in scope and '浏览器' not in project_tests.scope([rows[0]['name']])
    sent = []
    client = SimpleNamespace(write_message=lambda msg, **kw: sent.append(msg))
    for passed in (True, False):
        run = dict(passed=passed, runner='node:test', evidence=rows[0]['text'], scope=scope)
        project_tests.respond(client, dict(id=1), run)
        reply = json.loads(sent[-1]['result']['contentItems'][0]['text'])
        assert reply['scope'] == scope and run['evidence'] and ('evidence' in reply) != passed
        assert passed or reply == run

    text = rows[2]['text']
    assert len(text) > 8192
    literal = dict(source='', first=0, last=0, text='\n')
    name = rows[2]['name']
    joins = {}
    rows_out = versions.assemble([dict(name=name, parts=[literal]*60 + [dict(literal, text=text)])], {}, joins=joins)
    assert rows_out[0]['text'] == '\n'*60 + text and joins[name] == list(range(2, 50))
    draft = dict(goal=html, issue=name, evidence=scope, files=manifest, unreviewed=True)
    group = dict(contract=contract.CURRENT, requested=[html], run_tests=True, draft=draft)
    stages = dict(start=group, candidate=dict(manifest=manifest, joins=joins))
    prompt = contract.assignment('test', name, stages)
    assert all(word in prompt for word in ('无独立结论', '共享模拟对象', contract.encode(joins)))
    stages['start'] = dict(contract=9, requested=[html], run_tests=True)
    old = contract.assignment('test', name, stages)
    assert '共享模拟对象' not in old and contract.encode(joins) not in old

    session = object.__new__(dialogue.Session)
    session.owner, session.turn, session.host = html, name, True
    def preview(reuse=True, excerpt=text[:8192]):
        item = dict(name=name, excerpt=excerpt, truncated=True)
        session._remember(dict(text=[item]), reuse=reuse)
        return item
    assert preview()['excerpt'] and preview()['same_prefix_chars'] == 8192
    assert preview(False)['excerpt'] and preview(excerpt=text[1:8193])['excerpt']
    assert preview()['excerpt']
    session.turn = html
    assert preview()['excerpt']
    session.owner = name
    assert preview()['excerpt']
    session.host = False
    assert preview()['excerpt']


def repair(first, second):
    """Exercise feedback projection separately from the immutable checks."""
    previous = dict(manifest=first, digest=contract.stamp(first))
    current = dict(manifest=second, digest=contract.stamp(second))
    run = dict(digest=previous['digest'], passed=True, runner='unittest', tests=len(first),
               exit_code=0, duration_ms=0, evidence=contract.encode(first))
    report = dict(verdict='revise', summary=first[0]['name'], evidence=first[0]['sha256'])
    feedback = dict(test=report, verification=run, focus=first[-1]['name'], candidate=previous, base=first)
    start = dict(contract=contract.CURRENT, feedback=feedback, run_tests=True, parent=dict(files=second))
    plan = dict(names=[m['name'] for m in first], summary=first[1]['name'], criteria=first[2]['name'])
    steps = dict(start=start, plan=plan, candidate=current)
    original = contract.stamp(steps)
    goal = first[3]['name']
    build = contract.assignment('build', goal, steps)
    assert build.endswith('\n'+goal) and 'previous/' in build and 'original/' in build
    assert contract.encode(report) in build and contract.encode(run) not in build
    assert contract.findings(feedback)['verification']['tests'] == len(first)
    assert contract.findings(dict(verification=dict(run, passed=False)))['verification']['evidence'] == run['evidence']
    custom = dict(passed=True, evidence=run['evidence'])
    assert contract.findings(dict(verification=custom))['verification'] == custom
    assert not contract.keep_previous(start, dict(verification=dict(run, passed=False)))
    assert contract.check_context(steps) == {'candidate/': second, 'previous/': first}
    assert contract.encode(report) not in contract.assignment('test', goal, steps)
    assert contract.stamp(steps) == original
    changed = creation_check.Check(dict(start, requested=[x['name'] for x in first]), contract.EDIT, None)
    changed.track_tests(first, dict(passed=False))
    name = first[0]['name']
    changed.track_tests([dict(first[0], sha256='changed'), *first[1:]], dict(passed=True, files=[name]))
    alert = changed.proof['test_changes']
    assert alert['since_failure'] == dict(files=[name], tests_only=True) and alert['ever'] == [name]
    check = dict(steps, candidate=dict(current, test_changes=alert))
    assert contract.encode(alert) in contract.assignment('test', goal, check)
    previous = dict(report, evidence='older detail')
    full = dict(test=dict(report, previous=previous))
    assert contract.findings(full)['test']['previous'] == previous
    assert 'older detail' not in contract.encode(contract.findings(full, compact=True))
    assert contract.findings(full, compact=True)['test']['evidence'] == report['evidence']
    schema = next(t['inputSchema'] for t in chat_host.specs(None) if t['name'] == 'revise_files')
    assert 'focus' in schema['properties'] and not schema['required']
    for args in ({}, {'focus': ''}, {'focus': ' '}):
        arguments('revise_files', args)
        blocked(revision_reason, steps, args)
        blocked(revision_reason, dict(steps, test=dict(report, verdict='pass')), args)
        blocked(revision_reason, dict(steps, verification=dict(run, passed=False)), args)
        failed = dict(run, passed=False, digest=current['digest'], exit_code=1)
        blocked(revision_reason, dict(steps, verification=failed), args)
        assert not revision_reason(dict(steps, verification=dict(failed, outcome='failed')), args)
        for role in ('test', 'review'):
            assert not revision_reason(dict(steps, **{role: report}), args)
    for args in ({'focus': None}, {'focus': '\0'}, {'focus': goal * 32769}, {'summary': goal}):
        blocked(arguments, 'revise_files', args)
    assert revision_reason(steps, dict(focus=goal)) == dict(focus=goal)
    without = {k: v for k,v in feedback.items() if k != 'focus'}
    prompt = contract.assignment('build', goal, dict(steps, start=dict(start, feedback=without)))
    assert '"focus":' not in prompt and contract.encode(report) in prompt
    assert build.replace('"focus":'+contract.encode(feedback['focus'])+',', '') == prompt
    for version in (3, 4):
        legacy = dict(steps, start=dict(start, contract=version))
        assert contract.encode(run) in contract.assignment('build', goal, legacy)
        assert ('previous/' in contract.check_context(legacy)) == (version == 4)


def views(first, second, rows, edited):
    """Both entry points share the projection. A fresh reader gets both versions."""
    prior = dict(manifest=first, digest=contract.stamp(first), uid=contract.stamp(first)[:20])
    current = dict(manifest=second, digest=contract.stamp(second), uid=contract.stamp(second)[:20])
    session = object.__new__(dialogue.Session)
    session.group = dict(feedback=dict(candidate=prior))
    session.owner, session.turn, session.task = first[0]['name'], first[1]['name'], first[2]['name']
    session.fix = session.save = True
    run = dict(digest=current['digest'], runner='unittest', passed=True, evidence=contract.encode(second))
    steps = dict(start=session.group, candidate=current, verification=run)
    session._state = lambda db, *, observed=None: (steps, 2, edited)
    seen = (session.owner, session.turn, prior['digest'])
    with patch.object(dialogue.jobs, '_transaction', return_value=nullcontext()), \
            patch.object(creation, '_task_jobs', return_value=[]), patch.object(creation, '_output', return_value=rows):
        for host, marker, revised in ((False, seen, True), (True, None, True), (True, seen, False),
                                      (True, seen[::-1], True), (True, seen, True)):
            session.host, session.presented = host, marker
            view = session.inspect(revised=revised)
            assert ('text' not in view['previous']) == (host and marker == seen and revised)
            assert 'evidence' not in view['verification'] and run['evidence']
            assert json.loads(chat_host.content(view)[0]['text'])['verification'] == view['verification']
        steps['verification'] = dict(run, passed=False)
        assert session.inspect(checks_only=True)['verification'] == steps['verification']
        session.group.update(contract=contract.CURRENT, feedback=dict(candidate=prior, digest=prior['digest']))
        session.presented, session.presented_rows = seen, rows
        delta = session.inspect(revised=True, generated=True)
        assert delta['compared_to'] == prior['digest'] and delta['removed'] == [rows[-1]['name']]
        assert 'text' not in delta['previous']
        for key in ('owner', 'turn', 'host'):
            original = getattr(session, key)
            session.presented, session.presented_rows = seen, rows
            setattr(session, key, False if key == 'host' else 'next')
            full = session.inspect(revised=True, generated=True)
            assert 'compared_to' not in full and full['previous']['text'] and full['line_changes']
            setattr(session, key, original)
        assert session.inspect()['previous']['text']

    session.group = dict(uid=current['uid'])
    issue = dict(test=dict(verdict='revise', evidence=run['evidence']), start=session.group, candidate=current)
    assert 'revise_files({})' in session._view(issue, 3, None)['next']
    session.frozen = False
    session.server = SimpleNamespace(db=None)
    session._state = lambda db, *, observed=None: (dict(start=session.group, candidate=current), 3, rows)
    watch = dialogue_relay.Watch(session, {}, True, None)
    with patch.object(dialogue.jobs, '_transaction', return_value=nullcontext()), \
            patch.object(creation, '_turn') as dispatch:
        assert watch.transfer(session, 'revise_files', {}) is None
        with patch.object(dialogue.dispatch_queue, 'data_in', return_value={}):
            assert watch.transfer(session, 'revise_files', dict(focus=run['evidence'], restore='invalid')) is None
        reply, value = chat_host.tool_output(session, 'revise_files', {})
        assert not reply['success'] and 'focus' in reply['contentItems'][0]['text']
        assert value is None and not session.frozen and not dispatch.called


def materials():
    """Whole files remain authoritative, including after moves and late changes."""
    def row(text, name='a.py'):
        return dict(name=name, text=text)
    front = ''.join(f'v{i} = {i}\r\n' for i in range(900))
    before = [row(front + 'a\nb\nc\nremoved'), row('other', 'b.py'), row('gone', 'c.py')]
    after = [row(front.replace('v0 = 0', 'v0 = 9') + 'b\nc\na\nadded'), before[1], row('new', 'd.py')]
    assert len(front) > 8192
    index = versions.revision_changes(before, after)
    assert index['b.py'] == 'same' and index['c.py'] == 'removed' and index['d.py'] == 'added'
    assert len(index['a.py']) >= 2
    # Reconstruct the entire new file from the ordered ranges to catch dropped edits.
    old = before[0]['text'].splitlines(True)
    new = after[0]['text'].splitlines(True)
    for first, count, start, length in reversed(index['a.py']):
        old[first-1:first-1+count] = new[start-1:start-1+length]
    assert old == new
    view = dict(text=[dict(name=r['name'], excerpt=r['text'][:8192], truncated=len(r['text'])>8192)
                      for r in after])
    dialogue.Session._revision_text(view, before, after, 'prior')
    patch_text = view['text'][0]['diff']
    assert '+v0 = 9\r\n' in patch_text and '-removed' in patch_text and '+added' in patch_text
    assert view['removed'] == ['c.py'] and view['text'][1]['unchanged']
    assert view['text'][2]['excerpt'] == 'new' and view['compared_to'] == 'prior'
    a, b = [row('a\n'*3000)], [row('b\n'*3000)]
    assert versions.revision_changes(a, b)['a.py'] == 'modified'
    a, b = [row('a\nb\n'*80)], [row('c\nb\n'*80)]
    assert versions.revision_changes(a, b)['a.py'] == 'modified'
    # Diff guidance must never carry the maker's result or the old verdict to a fresh test.
    goal = 'goal'
    g = dict(contract=contract.CURRENT, feedback=dict(candidate=dict(manifest=[])),
             uid='u', project_id='p', task_id='t', version=1, models=contract.DEFAULTS, requested=['a.py'])
    steps = dict(start=g, candidate=dict(manifest=[], summary='maker-only'))
    for role in ('test', 'review'):
        request = creation._request(g, role, goal, steps, rows=after, previous=before)
        assert contract.encode(index) in request['instruction'] and 'maker-only' not in request['instruction']
        assert request['instruction'].endswith('\n'+goal)
        legacy = dict(g, contract=11)
        assert contract.encode(index) not in creation._request(
            legacy, role, goal, dict(steps, start=legacy), rows=after, previous=before)['instruction']
    assert 'line_changes' not in steps
    passed = dict(digest='d', runner='unittest', files=['a.py'], passed=True, tests=8,
                  exit_code=0, duration_ms=321, scope='scope')
    report = dict(test=dict(verdict='revise', evidence='trigger'), digest='d', verification=passed)
    for changes in (dict(restore='old'), dict(digest='different')):
        assert 'duration_ms' in contract.correction('build', report | changes, contract.CURRENT)
    assert 'duration_ms' in contract.correction('build', report, 11)
    short = contract.correction('build', report, contract.CURRENT)
    assert 'trigger' in short and 'duration_ms' not in short and '"tests":8' in short
    failed = dict(passed, passed=False, evidence='failure')
    assert 'failure' in contract.correction('build', dict(report, verification=failed), contract.CURRENT)


def repeat_checks():
    session = object.__new__(dialogue.Session)
    session.host, session.owner, session.task, session.turn = True, 'owner', 'task', 'turn'
    session.group = dict(uid='uid', contract=contract.CURRENT)
    session.shown_checks = None
    test = dict(verdict='pass', summary='test', evidence='source'*100,
                previous=dict(verdict='revise', summary='earlier', evidence='previous'*50))
    run = dict(digest='digest', passed=True, runner='unittest', tests=3, exit_code=0)
    review = dict(verdict='pass', evidence='fresh', previous=dict(verdict='revise'))
    first = dict(test=test, verification=run, candidate=dict(digest='digest'))
    original = contract.stamp(first)
    def check(reused=False, **changes):
        value = dict(first, review=review) | changes
        session._reuse_checks(value, 'review_files')
        assert ('same_checks' in value) == reused
        assert value['review'] == changes.get('review', review)
        if reused:
            assert value['test']['previous']['verdict'] == 'revise' and 'evidence' not in value['test']
            assert value['verification']['digest'] == 'digest'
        else:
            assert value['test'] == changes.get('test', test)
    check()
    session._reuse_checks(first, 'test_files')
    check(True)
    check(test=dict(test, evidence='changed'))
    check(review=dict(review, verdict='revise'))
    check(review=dict(review, previous=dict(verdict='pass')))
    check(candidate=dict(digest='other'))
    check(verification=dict(run, tests=4))
    check(verification=dict(run, passed=False))
    check(audit=dict(verdict='revise'))
    check(stopped=True)
    for field in ('owner', 'task', 'turn', 'host'):
        old = getattr(session, field)
        setattr(session, field, False if field == 'host' else 'other')
        check()
        setattr(session, field, old)
    session.group['uid'] = 'new'
    check()
    assert contract.stamp(first) == original


def compare(first, second):
    """Exercise the selection rule separately from host receipts or file writes."""
    old, new = contract.stamp(first), contract.stamp(second)
    previous = dict(manifest=first, digest=old)
    candidate = dict(manifest=second, digest=new)
    start = dict(feedback=dict(candidate=previous))
    steps = dict(start=start, candidate=candidate)
    assert not creation.eligible(steps)
    first_pass = dict(start=dict(run_tests=True), candidate=candidate)
    assert next_checks(first_pass, 2, False) == {'test_files'}
    assert not next_checks(first_pass, 1, True)
    assert next_checks(steps, 1, False) == {'review_files'}
    retry = dict(steps, start=dict(feedback=dict(test=dict(verdict='revise'))))
    assert next_checks(retry, 2, True) == {'test_files'}
    # A green suite can still leave an independent finding. Preserve the retest budget.
    finding = dict(first_pass, verification=dict(passed=True, digest=new), test=dict(verdict='revise'))
    assert next_checks(finding, 3, True) == {'revise_files'}
    assert not next_checks(finding, 2, True) and not next_checks(finding, 3, False)
    assert not next_checks(dict(finding, test=dict(verdict='blocked')), 3, True)
    assert not next_checks(dict(finding, test=dict(verdict='pass'), verification=dict(passed=False)), 1, True)
    for test in ('pass', 'revise', 'blocked'):
        for review in ('pass', 'revise', 'blocked'):
            checks = dict(test=dict(verdict=test, previous=dict(verdict=review)),
                          review=dict(verdict=review, previous=dict(verdict='pass')))
            state = dict(steps, **checks)
            assert not next_checks(state, 3, True)
            pending = dict(steps, test=checks['test'])
            assert ('review_files' in next_checks(pending, 1, True)) == ('pass' in (test, review))
            assert ('review_files' in next_checks(dict(pending, candidate=previous), 1, True)) == (test == 'pass')
            expected = ([new] if test == review == 'pass' else []) + ([old] if review == 'pass' else [])
            assert creation.eligible(state) == expected
            for accepted in expected:
                locked = dict(state, saving=dict(digest=accepted))
                assert creation.eligible(locked) == [accepted]
                assert versions.selected(locked)['digest'] == accepted
                blocked(versions.selected, locked, new if accepted == old else old)
    blocked(versions.selected, steps, contract.stamp([]))
    assert versions.candidates(dict(steps, candidate=previous)) == [previous]
    # A pass on different files in each check can never be combined.
    split = dict(test=dict(verdict='pass', previous=dict(verdict='revise')),
                 review=dict(verdict='revise', previous=dict(verdict='pass')))
    assert not creation.eligible(dict(steps, **split))
    # A review cannot override an actual failure, or a check of a different file.
    verified = dict(steps, review=dict(verdict='pass', previous=dict(verdict='pass')),
                    start=dict(start, owner=ROOT.name))
    for current in (False, True):
        for previous_ok in (False, True):
            feedback = dict(start['feedback'], verification=dict(digest=old, passed=previous_ok))
            state = dict(verified, start=dict(verified['start'], feedback=feedback),
                         verification=dict(digest=new, passed=current))
            expected = ([new] if current else []) + ([old] if previous_ok else [])
            assert creation.eligible(state) == expected
            assert all(creation.passed(state, d) == (d in expected) for d in (new, old))
            assert versions.checks(state)[new] == ('reviewed' if current else 'blocked')
    assert not creation.passed(dict(verified, verification=dict(digest=old, passed=True)))
    assert not creation.passed(dict(verified, start=dict(verified['start'], feedback=dict(test=dict(verdict='revise')))))
    assert versions.checks(steps)[new] == 'checking'


def revision_evidence():
    # Use the suite's own source paths and fresh hashes, with no file writes.
    names = ['creation.py', 'test_creation.py', 'test_versions.py']
    def manifest(values):
        return [dict(name=name, sha256=contract.stamp(v)) for name, v in zip(names, values)]
    start = dict(contract=contract.CURRENT, run_tests=True, requested=names)
    run = dict(files=names[1:], passed=False)
    def track(values, previous=None):
        group = dict(start, feedback=dict(rejected_files=manifest(previous)) if previous else {})
        checker = creation_check.Check(group, contract.EDIT, None)
        for i, value in enumerate(values):
            checker.track_tests(manifest(value), dict(run, passed=i == len(values)-1))
        return checker.proof.get('test_changes')
    alert = track(['000', '010', '111'])
    assert alert['ever'] == names[1:] and alert['since_failure'] == dict(files=names[1:], tests_only=False)
    assert not track(['000', '010', '110'])['since_failure']['tests_only']
    restored = track(['000', '010', '100'])
    assert restored['ever'] == names[1:2] and not restored['since_failure']['files']
    assert track(['010'], '000')['since_rejection'] == dict(files=names[1:2], tests_only=True)
    assert track(['010','000'], '000')['ever'] == names[1:2]
    assert track(['000','100']) is None
    checker = creation_check.Check(start, contract.SCHEMAS['build'], None)
    with patch.object(checker, 'test', return_value=dict(run, passed=True, tests=1, duration_ms=1)):
        rows = [dict(name=n, text='pass') for n in names]
        rows[1]['text'] = 'def'
        assert checker.check('a', dict(files=rows))['stage'] == 'syntax'
        assert checker.check('b', dict(files=[dict(name=names[1], text='pass')]))['passed']
        assert checker.proof['test_changes']['since_failure']['files'] == names[1:2]
        assert checker.check('c', dict(files=[dict(name=names[2], text='pass\n')]))['passed']
        assert checker.proof['test_changes']['ever'] == names[1:]
    obs = dict(trigger='first', expected='second', observed='third')
    contract.validate_observation(obs)
    for invalid in ({}, dict(obs, trigger=' '), dict(obs, expected='x'*601), dict(obs, fix='x')):
        blocked(contract.validate_observation, invalid)
    report = dict(verdict='revise', observation=obs, evidence='do-not-forward', summary='discard')
    feedback = dict(test=report, verification=dict(passed=False))
    group = dict(start, feedback=feedback, history=[dict(observations=[obs])])
    stages = dict(start=group, candidate=dict(manifest=manifest('000')))
    for role in ('test', 'review'):
        prompt = contract.assignment(role, names[0], stages)
        assert prompt.count(contract.encode(obs)) == 1 and 'do-not-forward' not in prompt
        assert contract.schema_for(role, 12) is contract.CHECK
        assert contract.schema_for(role, 12, compare=True) is contract.COMPARE
        assert contract.encode(obs) not in contract.assignment(role, names[0], dict(stages, start=dict(group, contract=12)))
    assert contract.regression(dict(start, feedback=dict(review=report))) == [obs]


def check():
    revision_evidence()
    materials()
    repeat_checks()
    inputs = [ROOT / 'README.md', LIVE / 'monitor.html', LIVE / 'monitor.js',
              LIVE / 'monitor.css', LIVE / 'creation_files.py', LIVE / 'LOCAL.md']
    rows, manifest = actual(inputs)
    self_check(rows)
    projections(rows, manifest)
    with tempfile.TemporaryDirectory(prefix='continuum-versions-') as temp:
        project = Path(temp).resolve()
        _, identity = files.directory(str(project))
        files.save(str(project), identity, rows, manifest)
        original = {p.name: p.read_bytes() for p in inputs}
        untouched = project / 'other.md'
        untouched.write_bytes(original['README.md'])
        p = dict(id=project.name, root=str(project))
        parent = dict(edition=1, identity=identity, files=manifest)
        group = dict(root=p['root'], identity=identity, parent=parent, edition=2)
        data = dict(events=[])
        assert versions.next_edition(data, p) == 2 and versions.location(group) == project / 'v2'
        assert versions.originals(group) == original
        versions.verify_target(group)
        (project / 'v2').mkdir()
        blocked(versions.verify_target, group)
        blocked(versions.create_folder, group)
        assert versions.next_edition(data, p) == 3
        group['edition'] = 3
        versions.verify_target(group)
        name = inputs[0].name
        old = original[name].decode('utf8').splitlines(keepends=True)
        part = dict(source=name, first=1, last=len(old), text='')
        copy = dict(name=name, parts=[part])
        assert versions.assemble([copy], original) == rows[:1]
        for invalid in (dict(source=untouched.name), dict(source='../README.md'), dict(first=True),
                        dict(first=0), dict(last=len(old)+1), dict(first=2, last=1), dict(text='\n'),
                        dict(source=''), dict(source='', first=0, last=0, text='x'*(files.MAX_BYTES+1))):
            blocked(versions.assemble, [dict(name=name, parts=[dict(part, **invalid)])], original)
        # Keep original CRLF and UTF-8 bytes, split at an arbitrary line, insert a literal.
        outputs = [dict(name=path.name, parts=[
            dict(source=path.name, first=1, last=len(path.read_bytes().decode('utf8').splitlines()), text='')])
                   for path in inputs]
        outputs[0]['parts'] = [dict(part, last=1), dict(source='', first=0, last=0, text='\n'),
                               dict(part, first=2)]
        outputs[-1]['name'] = 'Guide.md'
        edited = versions.assemble(outputs, original)
        assert edited[0]['text'] == old[0] + '\n' + ''.join(old[1:])
        assert edited[1:-1] == rows[1:-1]
        checks = files.candidates(edited, [i['name'] for i in edited])
        repair(manifest, checks)
        views(manifest, checks, rows, edited)
        compare(manifest, checks)
        assert [x['change'] for x in versions.changes(group, checks)] == [
            'modified', 'same', 'same', 'same', 'same', 'added', 'omitted']
        steps = dict(candidate=dict(manifest=checks))
        dest = versions.location(group)
        assert versions.state(group, steps) == 'empty' and not dest.exists()
        ident = versions.create_folder(group)
        blocked(versions.state, group, steps)
        blocked(versions.create_folder, group)
        steps['folder'] = dict(identity=ident)
        assert versions.state(group, steps) == 'empty'
        files.save(str(dest), ident, edited, checks)
        assert versions.state(group, steps) == 'identical'
        blocked(files.save, str(dest), ident, edited, checks)
        assert all((project / n).read_bytes() == content for n, content in original.items())
        assert untouched.read_bytes() == original[name] and not any((project / 'v2').iterdir())
        later = dict(group, edition=4, parent=dict(edition=3, identity=ident, files=checks))
        assert versions.originals(later) == {r['name']: r['text'].encode('utf8') for r in edited}
        blocked(versions.originals, dict(later, edition=3))
        (dest / name).write_bytes(original[name])
        blocked(versions.verify_target, later)
        blocked(versions.state, group, steps)
        (project / name).write_bytes(original[inputs[1].name])
        blocked(versions.originals, group)
        (project / name).write_bytes(original[name])
        if hasattr(os, 'link'):
            os.link(project / name, project / 'linked.md')
            blocked(versions.originals, group)
        for role in contract.ROLES:
            instruction = contract.instruction(role, inputs[-1].name, [], dict(
                start=group, plan=dict(names=list(original))))
            assert instruction.endswith('\n' + inputs[-1].name) and 'original' in instruction
    print('Six actual inputs. Tested exact spans, insertion, omission, renaming, occupied directory, '
          'exclusive save, interruption guards, subsequent source, changed bytes and hard links.')


if __name__ == '__main__':
    check()
