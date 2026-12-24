"""Observer projection from temporary ledgers. No viewer, host, or live data."""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import creation_contract as contract
import native_team
import observer
import retry_policy as policy
import store


def group():
    return dict(uid='initial', owner='lead', history=[], repair=policy.DEFAULT,
                fix=True, limit=10, contract=contract.CURRENT)


def revise(start, uid, **args):
    steps = dict(start=start, candidate=dict(digest=start['uid']))
    check = policy.investigation(start, args)
    return dict(start, uid=uid, history=policy.history(steps), feedback=dict(investigation=check))


class View(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.db = root / 'ledger.db'
        store.apply(self.db, dict(action='project.create', name='p', project_id='p',
                                  root=str(root), source='offline'))
        self.emit('task.create', title='task')
        self.emit('task.transition', status='running', expected_version=1)

    def emit(self, action, **opts):
        store.apply(self.db, dict(action=action, project_id='p', task_id='t',
                                  source=native_team.SOURCE, **opts))

    def record(self, kind, evidence):
        self.emit('event.record', kind=kind, evidence=evidence)

    def check_lists(self, attention=None, active=0):
        view = observer.read(self.db)
        row, = view['tasks']
        home = observer.read(self.db, home=True)
        self.assertIsNone(home['detail'])
        card, = home['projects'][0]['activity']
        for item in (row, card):
            self.assertEqual(item['native_active'], active)
            self.assertEqual(item['running'], 0)
            self.assertEqual(item.get('attention'), attention)
            self.assertFalse({'issues','team','repair','history','profile'} & item.keys())
        return view['detail']

    def test_interleaved_issues(self):
        a = dict(issue_id='one', hypothesis='A', probe='first')
        first = revise(group(), 'a', **a)
        other = revise(first, 'b', **dict(a, issue_id='two'))
        second = revise(other, 'c', issue_id='one', hypothesis='B', probe='second',
                        progress='same', finding='reproduced', exclusion='control')
        untagged = revise(second, 'd', hypothesis='A', probe='unrelated')
        current = revise(untagged, 'e', **a, progress='partial', finding='improved', reopen='new premise')
        self.record('creation.candidate', dict(uid='d', digest='d'))
        self.record('creation.start', current)
        with patch.object(observer, 'issue_view', wraps=observer.issue_view) as project:
            detail = self.check_lists()
            project.assert_called_once()  # The home summary never builds an issue timeline.
        self.assertEqual(detail['issues'], [
            dict(a, draft=2, materialized=True),
            dict(a, issue_id='two', draft=3, materialized=True),
            dict(issue_id='one', draft=4, materialized=True, compares=2, hypothesis='B',
                 probe='second', progress='same', finding='reproduced', exclusion='control'),
            dict(a, draft=6, materialized=False, compares=4,
                 progress='partial', finding='improved', reopen='new premise')])
        self.assertEqual(len(detail['history']), 5)
        self.assertNotIn('investigation', detail['history'][1])
        self.record('creation.candidate', dict(uid='e', digest='e'))
        self.assertTrue(observer.read(self.db)['detail']['issues'][-1]['materialized'])

    def test_unlinked_and_legacy(self):
        a = dict(issue_id='one', hypothesis='A', probe='first')
        start = revise(group(), 'a', **a)
        other = revise(start, 'b', **dict(a, issue_id='two'))
        current = revise(other, 'c', **a, progress='unknown', finding='no result')
        current['feedback']['investigation']['compares'] = 'b'
        self.record('creation.start', current)
        self.assertEqual(self.check_lists()['issues'][-1], dict(a, draft=4, materialized=False))
        for version in (dict(current, contract=12), dict(current, owner=None), dict(current, task_id='other'),
                        revise(group(), 'u', hypothesis='A', probe='first')):
            self.record('creation.start', version)
            self.assertNotIn('issues', self.check_lists())

    def test_task_scope(self):
        self.record('creation.start', revise(group(), 'a', issue_id='one', hypothesis='A', probe='first'))
        scope = dict(project_id='p', task_id='other', source='offline')
        store.apply(self.db, dict(scope, action='task.create', title='other'))
        other = revise(group(), 'a', issue_id='one', hypothesis='B', probe='second')
        store.apply(self.db, dict(scope, action='event.record', kind='creation.start', evidence=other))
        for key, expected in [('t','A'), ('other','B')]:
            with patch.object(observer, 'issue_view', wraps=observer.issue_view) as project:
                view = observer.read(self.db, 'p', key)
                project.assert_called_once()
            issue, = view['detail']['issues']
            self.assertEqual(issue['hypothesis'], expected)
            self.assertNotIn('compares', issue)

    def test_budget_risk_and_manual_stop(self):
        start = dict(revise(group(), 'a', hypothesis='A', probe='first'), limit=7, run_tests=True)
        self.record('creation.start', start)
        self.record('creation.candidate', dict(uid='a', digest='a'))
        self.record('creation.test', dict(uid='a', job='test', verdict='revise'))
        self.assertTrue(self.check_lists('诊断额度风险')['repair']['audit_at_risk'])
        self.record('creation.stop', dict(uid='a', reason='hold', manual=True))
        self.check_lists('等待人工审核')
        self.emit('task.transition', status='cancelled', expected_version=2, evidence='end')
        self.assertNotIn('attention', observer.read(self.db)['tasks'][0])
        self.assertEqual(observer.read(self.db, home=True)['projects'][0]['activity'], [])

    def plan(self, profile):
        plan = native_team.decide(dict(profile=profile, reason=profile))
        self.record('dialogue.native', dict(owner='lead', plan=plan))

    def assign(self, role, aid):
        self.emit('assignment.create', assignment_id=aid, title=role, thread_id=aid,
                  write_paths=[], evidence=dict(role=role))
        self.emit('assignment.transition', assignment_id=aid, status='active',
                  expected_version=1, evidence=role)

    def finish(self, aid, result='accepted', basis='v'):
        self.emit('assignment.transition', assignment_id=aid, status='returned',
                  expected_version=2, evidence=dict(basis=basis, report=aid))
        if result:
            self.emit('assignment.transition', assignment_id=aid, status=result,
                      expected_version=3, evidence=aid)

    def test_early_check_and_replacement(self):
        self.plan('research')
        self.check_lists()
        self.assign('review', 'early')
        self.assign('research', 'upstream')
        self.check_lists(active=2)
        self.finish('early')
        self.check_lists(active=1)
        self.finish('upstream')
        self.check_lists('需按新版本复测')
        self.assign('review', 'fresh')
        self.check_lists(active=1)
        self.finish('fresh')
        self.assertTrue(self.check_lists()['team']['ready'])

    def test_mismatched_checks_and_replacement(self):
        self.plan('sensitive')
        self.assign('test', 'test1')
        self.finish('test1')
        self.check_lists()
        self.assign('security', 'sec')
        self.finish('sec', basis='v2')
        self.check_lists('检查版本不一致')
        self.assign('test', 'test2')
        self.check_lists(active=1)
        self.finish('test2', basis='v2')
        self.assertTrue(self.check_lists()['team']['ready'])

    def test_rejected_upstream(self):
        self.plan('research')
        self.assign('research', 'source')
        self.finish('source', 'rejected')
        self.check_lists('上游退回待核实')

    def test_rejection_and_decision(self):
        self.plan('development')
        self.assign('test', 'a')
        self.finish('a', 'rejected')
        self.check_lists('退回后待复验')
        self.assign('test', 'b')
        self.check_lists(active=1)
        self.finish('b', None)
        self.check_lists('主控待裁决')
        self.emit('task.transition', status='paused', expected_version=2, evidence='hold')
        self.check_lists('验收受限')

    def test_legacy_registration_without_plan(self):
        self.assign('work', 'legacy')
        self.check_lists()
        self.record('dialogue.native', dict(owner='lead'))
        self.assertNotIn('team', self.check_lists(active=1))
        self.finish('legacy')
        self.check_lists()

    def test_single_host_receipt(self):
        data, _ = observer.snapshot(self.db)
        job = dict(request_id='r', project_id='p', task_id='t', thread_id='child', turn_id='turn',
                   created_at='a', updated_at='b', status='completed', result=None, progress='', model='m',
                   used=0, cached=0, input_tokens=0, output_tokens=0, receipts={})
        def summary():
            return observer.project_view(data, [job], {}, 'p', 't')['detail']['profile']['host_s']
        self.assertEqual(summary(), dict(total=1, measured=0, covered=None, cumulative=None))
        job['receipts'] = dict(started=dict(at='2026-01-01T00:00:00Z', host_start=1),
                               finished=dict(at='2026-01-01T00:00:02Z', host_start=1,
                                             host_end=3, outcome='completed'))
        self.assertEqual(summary(), dict(total=1, measured=1, covered=2, cumulative=2))


if __name__ == '__main__':
    unittest.main()
