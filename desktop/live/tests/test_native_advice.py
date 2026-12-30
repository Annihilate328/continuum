"""Read-only matched cohorts. Never use a live host, storage or model."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from team_insights import recommend


def cohort(condition='x', n=3, winner='reuse'):
    rows = []
    for mode in ('parallel', 'reuse'):
        for i in range(n):
            better = mode == winner
            passed = better or i != 0
            cost = 10 if better else 12
            a = dict(condition=condition, mode=mode, complete=True, seconds=cost/10,
                     lead=cost, total=cost*3, uncached=cost*2, passed=passed, retries=int(i == 1))
            rows.append(dict(id=condition+mode+str(i), status='completed' if passed else 'failed',
                             analysis=a, owner='PRIVATE-HOST', agents=[dict(thread='PRIVATE-HOST')]))
    return rows


class Advice(unittest.TestCase):
    def test_comparable_tasks_with_failures_and_rework(self):
        rows = cohort()
        prior = deepcopy(rows)
        report = recommend(rows)
        self.assertEqual(rows, prior)
        self.assertEqual(report['recommendation'], 'reuse')
        self.assertEqual(report['samples'], 6)
        self.assertEqual(report['evidence']['condition'], 'x')
        self.assertNotIn('PRIVATE-HOST', str(report))
        worse, best = report['evidence']['rows']
        self.assertEqual((worse['failed'], worse['firstPass'], worse['retries']), (1, 1, 1))
        self.assertEqual((best['passed'], best['firstPass'], best['retries']), (3, 2, 1))
        self.assertEqual((worse['lead'], worse['total'], worse['uncached']), (36, 108, 72))
        self.assertAlmostEqual(worse['seconds'], 3.6)
        self.assertEqual(worse['ids']+best['ids'], [r['id'] for r in rows])
        self.assertEqual(report, recommend(reversed(rows)))

    def test_do_not_remove_expensive_or_failed_attempts(self):
        for key, bad in [('lead', 20), ('uncached', 30), ('total', 90),
                         ('seconds', 12), ('retries', 5)]:
            with self.subTest(key=key):
                rows = cohort()
                rows[-1]['analysis'][key] = bad
                if key == 'uncached':
                    rows[-2]['analysis'][key] = bad
                self.assertIsNone(recommend(rows)['recommendation'])
        rows = cohort()
        for r in rows[:3]:
            r['status'] = 'failed'
            r['analysis']['passed'] = False
        self.assertIsNone(recommend(rows)['recommendation'])

    def test_no_pooling_or_bootstrapping(self):
        for rows in ([], cohort(n=2), cohort(n=2)+cohort('y', n=2), cohort()[:3],
                     cohort()+cohort('y', winner='parallel')):
            self.assertIsNone(recommend(rows)['recommendation'])
        rows = cohort()+cohort('z', n=4)
        report = recommend(rows)
        self.assertEqual((report['evidence']['condition'], report['samples']), ('z', 8))
        self.assertEqual(report['recommendation'], 'reuse')
        self.assertIsNone(recommend(rows+rows)['recommendation'])

    def test_inconsistent_or_missing_readings_block_their_cohort(self):
        for name, value in [('lead', False), ('lead', 1000), ('total', None), ('uncached', -1),
                            ('uncached', 1000), ('seconds', 0), ('seconds', float('nan')),
                            ('seconds', float('inf')), ('retries', True), ('mode', 'other'),
                            ('mode', []), ('passed', True), ('complete', 1), ('complete', False), ('eligible', False)]:
            with self.subTest(name=name):
                rows = cohort(n=4)
                rows[0]['analysis'][name] = value
                self.assertIsNone(recommend(rows)['recommendation'])
        for field in ('id', 'status'):
            rows = cohort(n=4)
            del rows[0][field]
            self.assertIsNone(recommend(rows)['recommendation'])
        report = recommend([None, {}, dict(analysis=[]), dict(analysis=dict(condition=[]))])
        self.assertEqual((report['samples'], report['recommendation']), (0, None))
