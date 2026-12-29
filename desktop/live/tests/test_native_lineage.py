"""Temporary desktop ledger and simulated handoff. No running host, Hook or actual chats."""
from contextlib import closing
import json
from pathlib import Path
import sys
import time
import unittest
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify_native_relay as fixture
import native_lineage as lineage
import store


def uid():
    return str(uuid4())


class NativeLineage(unittest.TestCase):
    def setUp(self):
        f = self.f = fixture.Transfer('test_original_checks')
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.db, self.pid = f.t.db, f.pid
        self.first, self.second = f.t.owner, f.target

    def check(self, expected):
        before = self.db.read_bytes()
        self.assertEqual(lineage.successor(self.db,self.pid,self.first,0), self.second if expected else None)
        self.assertEqual(lineage.predecessor(self.db,self.pid,self.second), self.first if expected else None)
        self.assertEqual(before, self.db.read_bytes())

    def test_only_committed_receipts(self):
        ticket = self.f.issue()
        self.check(False)
        self.f.bind(ticket)
        self.check(False)
        self.f.resume()
        self.f.resume()
        self.check(True)
        self.assertIsNone(lineage.successor(self.db,self.pid,self.first,int(time.time()*1000)+5000))
        self.assertIsNone(lineage.successor(self.db,uid(),self.first,0))
        self.assertIsNone(lineage.predecessor(self.db,self.pid,self.first))
        self.assertIsNone(lineage.successor(self.db,self.pid,self.second,0))
        self.assertIsNone(lineage.predecessor(self.db,self.pid,'/root'))
        self.assertIsNone(lineage.predecessor(self.db.with_name('missing.db'),self.pid,self.second))
        self.assertFalse(self.db.with_name('missing.db').exists())

    def test_linked_hops(self):
        f = self.f
        f.req.update(limit=2)
        f.bind(f.issue())
        f.resume()
        f.t.owner, f.target = self.second, uid()
        f.measure.return_value = fixture.stage(uid())
        f.req.pop('ticket')
        f.req.update(limit=1)
        ticket = f.issue()
        self.check(True)
        f.bind(ticket)
        f.resume()
        self.check(True)
        self.assertEqual(lineage.successor(self.db,self.pid,self.second,0), f.target)
        self.assertEqual(lineage.predecessor(self.db,self.pid,f.target), self.second)

    def test_corrupted_rollback_and_conflict(self):
        self.f.bind(self.f.issue())
        self.f.resume()
        self.check(True)
        with closing(store._connect(self.db)) as db:
            note = db.execute("SELECT evidence FROM events WHERE kind='native.accepted'").fetchone()[0]
            for key,bad in dict(project=uid(),task=uid(),desktop=uid(),source=uid(),owner=self.first,
                                ticket_hash='a'*64,sha256='c'*64,snapshot='b'*64,checkpoint='other',
                                version=42,accepted_at=0,remaining=False,server_project=uid(),stage=None).items():
                with self.subTest(key=key):
                    db.execute("UPDATE events SET evidence=? WHERE kind='native.accepted'",
                               (json.dumps(dict(json.loads(note),**{key:bad})),))
                    self.check(False)
            db.execute("UPDATE events SET evidence=? WHERE kind='native.accepted'",(note,))
            self.check(True)
            for field,value in [('kind','native.released'),('source','other'),('evidence','invalid')]:
                original = db.execute(f"SELECT {field} FROM events WHERE kind='native.frozen'").fetchone()[0]
                db.execute(f"UPDATE events SET {field}=? WHERE kind='native.frozen'",(value,))
                self.check(False)
                db.execute(f"UPDATE events SET {field}=? WHERE kind=?",(original,value if field=='kind' else 'native.frozen'))

    def test_conflicting_session_replay(self):
        self.f.bind(self.f.issue())
        self.f.resume()
        self.check(True)
        with closing(store._connect(self.db)) as db:
            db.execute("""INSERT INTO events(project_id,task_id,kind,source,evidence,observed_at,recorded_at)
                          SELECT project_id,task_id,kind,source,evidence,observed_at,recorded_at
                          FROM events WHERE kind='native.accepted'""")
        self.check(False)


if __name__=='__main__':
    unittest.main()
