"""Offline checks. Never open the user's ledger or start a viewer."""
import unittest
from uuid import uuid4

from verify_live import LIVE as LIVE
import oversight
import work_profile as profile


def stamp(n):
    return f'2026-01-01T00:00:{n:02d}.000000Z'


def run(rid, a, b):
    return dict(request_id=rid, task_id=rid, project_id='one', status='completed', thread_id=str(uuid4()),
                turn_id=str(uuid4()), receipts=dict(started=dict(at=stamp(a), host_start=a),
                finished=dict(at=stamp(b), host_start=a, host_end=b, outcome='completed')))


class Evidence(unittest.TestCase):
    def test_union(self):
        self.assertEqual(profile.coverage([(0, 10), (0, 10), (3, 6), (10, 11), (12, 14)], 6),
                         dict(total=6, measured=5, cumulative=26, covered=13))
        self.assertEqual(profile.coverage([], 2), dict(total=2, measured=0, cumulative=None, covered=None))

    def test_registration(self):
        agents = [dict(id=i) for i in range(4)]
        history = [dict(kind='assignment.transition', assignment_id=i, status=state, recorded_at=stamp(n))
                   for i, state, n in [(0,'active',1),(0,'returned',8),(0,'accepted',40),(1,'active',6),
                                       (1,'returned',11),(2,'active',7),(3,'active',9),(3,'returned',8)]]
        self.assertEqual(profile.registrations(history, agents),
                         dict(total=4, measured=2, cumulative=12000000, covered=10000000))

    def test_host_and_queue(self):
        rows = [run('create-one-build', 1, 7), run('create-two-build', 4, 9),
                run('create-two-test', 8, 9), run('create-unlinked-test', 10, 14)]
        queue = [dict(project_id='one', state='admitted', queued_at=stamp(0), admitted_at=stamp(3)),
                 dict(project_id='one', state='waiting'), dict(project_id='one', state='withdrawn'),
                 dict(project_id='one', state='admitted')]
        result = profile.host(rows, queue, attempts=[('one',False),('two',True)])
        self.assertEqual(result['stages_s'], dict(build=6,repair=5,retest=1,other=4))
        self.assertEqual(result['host_s'], dict(total=4,measured=4,cumulative=16,covered=12))
        q = result['queue']
        self.assertEqual((q['max_us'], q['measured'], q['missing'], q['waiting'], q['withdrawn']),
                         (3000000,1,1,1,1))
        self.assertEqual(len(oversight.overlaps(rows)), 2)

    def test_unconfirmed_duplicate_and_partial(self):
        rows = [run(str(i), 2, 10) for i in range(10)]
        rows[0]['status'] = 'unknown'
        rows[1]['receipts']['finished']['reconciled'] = True
        rows[2]['receipts']['finished']['host_start'] = 1
        rows[3]['receipts']['finished']['host_end'] = 1
        rows[4]['receipts']['finished']['at'] = stamp(1)
        rows[5]['receipts'].pop('started')
        rows[6]['turn_id'] = rows[7]['turn_id']
        rows[8]['request_id'] = rows[9]['request_id']
        self.assertEqual(profile.host(rows)['host_s'], profile.coverage([],10))
        self.assertEqual(oversight.overlaps(rows + [run('only', 2, 10)]), [])


if __name__ == '__main__':
    unittest.main()
