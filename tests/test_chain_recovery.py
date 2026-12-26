"""Isolated relay ledger recovery. No live session, approval hook, or desktop."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Barrier
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/continuum/scripts"
with patch.object(sys, "path", [str(SCRIPTS), *sys.path]), patch.dict(sys.modules):
    import handoff


class ChainRecovery(unittest.TestCase):
    def setUp(self):
        project = TemporaryDirectory()
        self.addCleanup(project.cleanup)
        self.root = Path(project.name).resolve()
        self.record = self.root / "long.md"
        self.record.write_bytes(b"first")
        self.a, self.b, self.c, self.d, self.other = [str(uuid4()) for _ in range(5)]

    def reserve(self, sid, limit=3, *, name=None, freeze=None):
        return handoff.reserve(self.root, sid, name or self.record.name, limit,
                               dict(action="handoff", observed_at=datetime.now(timezone.utc).isoformat()),
                               freeze=freeze)

    def receive(self, grant, sid):
        key = grant["ticket"]
        handoff.update(self.root, grant["source"], key, "bind", sid)
        answer = handoff.update(self.root, sid, key, "accept")
        self.assertEqual(answer["action"], "accepted")
        self.assertEqual(answer["remaining"], grant["remaining"])
        self.assertFalse(handoff.checkpoint_locked(self.root, grant["checkpoint"], sid))
        return answer

    def depth(self, sid):
        with closing(handoff.ledger(self.root, readonly=True)) as db:
            db.execute("BEGIN")
            return handoff.chain_depth(db, self.root, sid)

    def test_three_independent_signals_one_owner_and_late_receipts(self):
        owners = self.a, self.b, self.c, self.d
        reading = dict(action="handoff", used=80, window=100,
                       observed_at=datetime.now(timezone.utc).isoformat())
        receipts = []
        for level, (src, dst) in enumerate(zip(owners, owners[1:])):
            self.record.write_bytes(uuid4().bytes)
            turn = str(uuid4())
            reading.update(observed_at=datetime.now(timezone.utc).isoformat())
            code = handoff.record_hook(self.root, src, 80, reading, audit=True, turn=turn)
            self.assertTrue(code)
            self.assertIsNone(handoff.record_hook(self.root, src, 80, reading, turn=turn))
            grant = handoff.reserve(self.root, src, self.record.name, 3,
                                    {"threshold": 80}, code, hook_turn=turn)
            self.assertEqual((grant["trigger"], grant["remaining"]), ("PostToolUse", 2-level))
            self.assertEqual(self.depth(src), level)
            self.assertEqual(handoff.pending(self.root)["stage"], "reserved")
            self.assertIsNone(handoff.record_hook(self.root, dst, 80, reading, turn=turn))
            receipts.append(self.receive(grant, dst))
            self.assertEqual(self.depth(dst), level+1)
            self.assertEqual(handoff.pending(self.root)["action"], "clear")
            self.assertTrue(handoff.checkpoint_locked(self.root, self.record.name, src))
        for src, dst, receipt in zip(owners, owners[1:], receipts):
            key = receipt["ticket"]
            self.assertEqual(handoff.update(self.root, src, key, "bind", dst), receipt)
            self.assertEqual(handoff.update(self.root, dst, key, "status"), receipt)
            self.assertEqual(handoff.update(self.root, dst, key, "accept")["action"], "already_accepted")
            self.assertEqual(self.reserve(src), {"action": "duplicate", "ticket": key})
            self.assertIsNone(handoff.record_hook(self.root, src, 80, reading, turn="replay"))
        self.assertEqual(self.reserve(self.d)["action"], "limit")
        self.assertIsNone(handoff.record_hook(self.root, self.d, 80, reading, turn="fourth"))
        self.assertEqual(len({r["ticket"] for r in receipts}), 3)

    def test_checkpoint_owner_cannot_be_replaced_or_rerouted(self):
        self.receive(self.reserve(self.a), self.b)
        other = self.root / "other.md"
        other.write_bytes(b"unrelated")
        self.assertTrue(handoff.checkpoint_locked(self.root, self.record.name, self.other))
        with self.assertRaises(ValueError):
            self.reserve(self.other)
        with self.assertRaises(ValueError):
            self.reserve(self.b, name=other.name)
        self.assertEqual(handoff.pending(self.root)["action"], "clear")
        self.receive(self.reserve(self.other, name=other.name), self.c)
        self.assertEqual(self.depth(self.c), 1)
        self.assertEqual(self.reserve(self.b)["remaining"], 1)

    def test_unspent_signal_is_invalidated_by_acceptance_but_not_by_receipt_replay(self):
        reading = dict(action="handoff", used=80, window=100,
                       observed_at=datetime.now(timezone.utc).isoformat())
        code = handoff.record_hook(self.root, self.b, 80, reading, turn="same")
        grant = self.reserve(self.a)
        self.receive(grant, self.b)
        args = self.root, self.b, self.record.name, 3, {"threshold": 80}
        with self.assertRaises(ValueError):
            handoff.reserve(*args, code, hook_turn="same")
        reading.update(observed_at=datetime.now(timezone.utc).isoformat())
        now = handoff.record_hook(self.root, self.b, 80, reading, turn="same")
        self.assertTrue(now and now != code)
        replay = handoff.update(self.root, self.b, grant["ticket"], "accept")
        self.assertEqual(replay["action"], "already_accepted")
        self.assertEqual(handoff.reserve(*args, now, hook_turn="same")["remaining"], 1)

    def test_delayed_pre_acceptance_signal_within_the_same_second_is_not_a_new_hop(self):
        stamp = int(time.time())-1
        first = self.reserve(self.a)
        with patch.object(handoff.time, "time", return_value=stamp+0.5):
            self.receive(first, self.b)
        old = datetime.fromtimestamp(stamp+0.499999, timezone.utc).isoformat()
        current = datetime.fromtimestamp(stamp+0.5, timezone.utc).isoformat()
        args = self.root, self.b, self.record.name, 3
        data = dict(action="handoff", used=80, window=100, observed_at=old)
        self.assertIsNone(handoff.record_hook(self.root, self.b, 80, data, turn="late"))
        for bad in (old, None, "no time", old.split("+")[0]):
            with self.assertRaises(ValueError):
                handoff.reserve(*args, dict(data, observed_at=bad))
        code = handoff.record_hook(self.root, self.b, 80, dict(data, observed_at=current), turn="new")
        self.assertTrue(code)
        self.assertIsNone(handoff.record_hook(self.root, self.b, 80, data, turn="late"))
        with closing(handoff.ledger(self.root)) as db:
            db.execute("UPDATE hook_signal SET observed=? WHERE source=?", (old, self.b))
        with self.assertRaisesRegex(ValueError, "predates acceptance"):
            handoff.reserve(*args, {"threshold": 80}, code, hook_turn="new")
        with closing(handoff.ledger(self.root)) as db:
            db.execute("UPDATE hook_signal SET observed=? WHERE source=?", (current, self.b))
        self.assertEqual(handoff.reserve(*args, {"threshold": 80}, code, hook_turn="new")["remaining"], 1)

    def test_native_freeze_receives_only_a_digest_of_the_previous_ticket(self):
        frozen = []
        first = self.reserve(self.a, freeze=frozen.append)
        self.assertIsNone(frozen[0]["parent_hash"])
        self.receive(first, self.b)
        second = self.reserve(self.b, freeze=frozen.append)
        self.assertNotIn("parent_hash", second)
        self.assertEqual(frozen[1]["parent_hash"], sha256(first["ticket"].encode()).hexdigest())
        self.assertNotIn(first["ticket"], str(frozen[1]))

    def test_mixed_ledger_types_roll_back_before_freeze(self):
        self.receive(self.reserve(self.a), self.b)
        with self.assertRaises(ValueError):
            self.reserve(self.b, freeze=lambda _: self.fail("must validate before freezing"))
        self.assertEqual(self.reserve(self.b)["remaining"], 1)

    def test_native_to_plain_cannot_reset_remaining_budget(self):
        self.receive(self.reserve(self.a, freeze=lambda _: None), self.b)
        with self.assertRaises(ValueError):
            self.reserve(self.b)
        self.assertEqual(self.reserve(self.b, freeze=lambda _: None)["remaining"], 1)

    def test_scope_time_parent_and_budget_invariants_are_checked_again(self):
        key = self.reserve(self.a)
        self.receive(key, self.b)
        self.receive(self.reserve(self.b), self.c)
        grant = self.reserve(self.c)
        with closing(handoff.ledger(self.root)) as db:
            for mutation in ("scope='other'", "target=NULL", "accepted=NULL", "closed=1",
                             "remaining=1", "checkpoint='other.md'", "accepted=accepted+600"):
                with self.subTest(mutation=mutation):
                    db.execute("BEGIN IMMEDIATE")
                    db.execute("UPDATE relay SET " + mutation + " WHERE source=?", (self.a,))
                    with self.assertRaises(ValueError):
                        handoff.chain_depth(db, self.root, self.c)
                    db.rollback()
            db.execute("DELETE FROM relay WHERE source=?", (self.a,))
        with self.assertRaises(ValueError):
            handoff.update(self.root, self.c, grant["ticket"], "bind", self.d)
        self.assertEqual(handoff.pending(self.root)["stage"], "reserved")

    def test_concurrent_second_hop_lowers_limit_and_cannot_restore_it(self):
        self.receive(self.reserve(self.a), self.b)
        gate = Barrier(4, timeout=10)

        def compete(_):
            gate.wait()
            return self.reserve(self.b, 1)

        with ThreadPoolExecutor(max_workers=4) as pool:
            rows = list(pool.map(compete, range(4)))
        self.assertCountEqual([r["action"] for r in rows], ["create_once"] + ["duplicate"]*3)
        self.assertEqual(len({r["ticket"] for r in rows}), 1)
        chosen, = [r for r in rows if r["action"] == "create_once"]
        self.receive(chosen, self.c)
        self.assertEqual(self.reserve(self.c)["action"], "limit")

    def test_interrupted_process_keeps_prior_receipt_and_same_allowance(self):
        receipt = self.receive(self.reserve(self.a, freeze=lambda _: None), self.b)
        # Simulate process exit after the second reservation but before commit.
        code = """import os, sys
from datetime import datetime, timezone
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import handoff
handoff.reserve(Path.cwd(), sys.argv[2], 'long.md', 3,
                dict(action='handoff', observed_at=datetime.now(timezone.utc).isoformat()),
                freeze=lambda _: os._exit(77))
"""
        crash = subprocess.run([sys.executable, "-I", "-B", "-S", "-c", code, str(SCRIPTS), self.b],
                               cwd=self.root, capture_output=True, timeout=20)
        self.assertEqual(crash.returncode, 77, crash.stderr)
        self.assertEqual(handoff.update(self.root, self.b, receipt["ticket"], "status"), receipt)
        self.assertEqual(handoff.pending(self.root)["action"], "clear")
        self.assertEqual(self.reserve(self.b, freeze=lambda _: None)["remaining"], 1)

    def test_pending_late_binding_changed_record_and_expired_lease(self):
        self.receive(self.reserve(self.a), self.b)
        grant = self.reserve(self.b)
        key = grant["ticket"]
        self.assertEqual(handoff.update(self.root, self.c, key, "accept")["action"], "await_binding")
        handoff.update(self.root, self.b, key, "bind", self.c)
        self.record.write_bytes(b"modified")
        self.assertEqual(handoff.update(self.root, self.c, key, "accept")["action"], "changed")
        self.record.write_bytes(b"first")
        with patch.object(handoff.time, "time", return_value=time.time()+1900):
            self.assertEqual(handoff.update(self.root, self.c, key, "accept")["action"], "expired")
            self.assertEqual(self.reserve(self.other)["action"], "pending")
        handoff.update(self.root, self.b, key, "close", confirmed_stopped=True)
        self.assertFalse(handoff.checkpoint_locked(self.root, self.record.name, self.b))
        self.assertEqual(self.reserve(self.b)["action"], "duplicate")
        self.assertEqual(self.reserve(self.c)["action"], "limit")
        self.assertEqual(handoff.pending(self.root)["action"], "clear")

    def test_internal_limit_matches_cli_and_legacy_paths_are_read_only(self):
        for invalid in (0, 4, -1, True, 1.0):
            with self.assertRaises(ValueError):
                self.reserve(self.a, invalid)
        self.assertFalse(handoff.ledger_path(self.root).exists())
        with closing(handoff.ledger(self.root, create=True)) as db:
            self.assertEqual(handoff.chain_depth(db, self.root, self.a), 0)
            self.assertFalse(db.execute("PRAGMA table_info(relay)").fetchall())
        self.receive(self.reserve(self.a), self.b)
        with closing(handoff.ledger(self.root)) as db:
            db.execute("ALTER TABLE relay DROP COLUMN lineage")
            db.execute("ALTER TABLE relay DROP COLUMN accepted_us")
        path = handoff.ledger_path(self.root)
        before = path.read_bytes()
        self.assertEqual(self.depth(self.b), 1)
        self.assertEqual(path.read_bytes(), before)
        old = datetime.fromtimestamp(time.time()-10, timezone.utc).isoformat()
        with self.assertRaisesRegex(ValueError, "predates acceptance"):
            handoff.reserve(self.root, self.b, self.record.name, 3, dict(action="handoff", observed_at=old))
        self.receive(self.reserve(self.b), self.c)
        self.assertEqual(self.depth(self.c), 2)


if __name__ == "__main__":
    unittest.main()
