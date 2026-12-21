"""Exercise handoff coordination with fake metering and temporary projects only."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, redirect_stderr
from datetime import datetime, timedelta, timezone
import importlib.util
import io
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import sys
import tempfile
from threading import Barrier
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


SCRIPT = Path(__file__).resolve().parents[1] / "skills/continuum/scripts/handoff.py"
spec = importlib.util.spec_from_file_location("handoff", SCRIPT)
handoff = importlib.util.module_from_spec(spec)
with patch.dict(sys.modules, context_meter=SimpleNamespace(sample=Mock(side_effect=AssertionError))):
    spec.loader.exec_module(handoff)

A, B, C = (f"00000000-0000-7000-8000-{n:012d}" for n in range(1, 4))


def reading(percent, age=0):
    stamp = datetime.now(timezone.utc) - timedelta(seconds=age)
    return dict(used=round(percent * 100), window=10000, percent=percent,
                observed_at=stamp.isoformat().replace("+00:00", "Z"))


class HandoffTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "项目 目录"
        self.root.mkdir()
        self.checkpoint = self.root / "PROJECT.md"
        self.checkpoint.write_bytes(b"saved")

    def cli(self, sid, *args):
        if args[0] == "reserve":
            args = (*args, "--checkpoint", self.checkpoint.name)
        with patch.dict(os.environ, CODEX_THREAD_ID=sid, CODEX_HOME=str(self.root)), \
                patch.object(Path, "cwd", return_value=self.root), \
                patch.object(sys, "argv", [str(SCRIPT), *args, "--root", str(self.root)]):
            return handoff.main()

    def reserve(self, sid=A, limit=1):
        return handoff.reserve(self.root, sid, self.checkpoint.name, limit,
                               dict(reading(80), action="handoff"))

    def test_monitor_can_only_confirm_a_matching_prior_push(self):
        turn = "first-test-turn"
        data = dict(reading(79.99), action="monitor")
        start = int(time.time()) - 1
        args = (self.root, A, 80, turn, start, 1, {(7999, 10000)})
        self.assertFalse(handoff.confirm_monitor(*args))
        self.assertFalse((self.root / ".pw-handoff").exists())
        self.assertIsNone(handoff.record_hook(self.root, A, 80, data, audit=True, turn=turn))
        path = self.root / ".pw-handoff/local.sqlite3"
        before = path.read_bytes()
        with patch.object(handoff, "sample", side_effect=AssertionError):
            self.assertTrue(handoff.confirm_monitor(*args))
            for index, bad in ((1, B), (2, 81), (3, "other"), (4, start+5), (5, 2),
                               (6, set()), (6, {(7998, 10000)}), (6, {(7999, 9999)})):
                self.assertFalse(handoff.confirm_monitor(*args[:index], bad, *args[index+1:]))
            self.assertEqual(handoff.health(self.root, A)["action"], "monitor")
        self.assertEqual(before, path.read_bytes())
        self.assertNotIn(turn.encode(), before)
        self.assertNotIn(data["observed_at"], str(handoff.health(self.root, A)))
        with closing(sqlite3.connect(path)) as db:
            self.assertFalse(db.execute("SELECT * FROM hook_signal").fetchall())
        handoff.record_hook(self.root, A, 80, dict(action="unavailable"), True, turn=turn)
        self.assertFalse(handoff.confirm_monitor(*args))
        self.assertFalse(handoff.confirm_monitor(*args[:5], 2, args[6]))

    def test_untrusted_or_expired_monitor_evidence_never_confirms(self):
        args = (self.root, A, 80, "turn", None)
        for n, (percent, age) in enumerate(((79, 601), (80, 0), (79, -100)), 1):
            data = dict(reading(percent, age), action="monitor")
            handoff.record_hook(self.root, A, 80, data, True, turn="turn")
            self.assertFalse(handoff.confirm_monitor(*args, n, {(data["used"], 10000)}))
        with closing(sqlite3.connect(self.root / ".pw-handoff/local.sqlite3", isolation_level=None)) as db:
            db.execute("UPDATE hook_health SET detail='malformed'")
        self.assertFalse(handoff.confirm_monitor(*args, 3, {(7900, 10000)}))

    def test_pending_without_session_does_not_create_or_sample(self):
        with patch.dict(os.environ, {}, clear=True), \
                patch.object(sys, "argv", [str(SCRIPT), "pending", "--root", str(self.root)]):
            self.assertEqual(handoff.main(), {"action": "clear"})
        self.assertEqual(list(self.root.iterdir()), [self.checkpoint])
        handoff.record_hook(self.root, A, 80, dict(reading(50), action="monitor"), audit=True)
        self.assertEqual(handoff.pending(self.root), {"action": "clear"})

    def test_pending_checks_reserved_bound_and_accepted_without_revealing_content(self):
        ticket = self.reserve()["ticket"]
        path = self.root / ".pw-handoff/local.sqlite3"
        before = path.read_bytes()
        expected = dict(action="pending", stage="reserved", ticket_prefix=ticket[:8], expired=False)
        self.assertEqual(handoff.pending(self.root), expected)
        self.assertEqual(path.read_bytes(), before)
        handoff.update(self.root, A, ticket, "bind", B)
        expected.update(stage="bound")
        self.assertEqual(handoff.pending(self.root), expected)
        handoff.update(self.root, B, ticket, "accept")
        self.assertEqual(handoff.pending(self.root), {"action": "clear"})

    def test_expired_inspection_never_releases_the_reservation(self):
        ticket = self.reserve()["ticket"]
        with patch.object(handoff.time, "time", return_value=time.time()+1900):
            status = self.cli(A, "status")
            self.assertEqual(status["action"], "reserved")
            self.assertTrue(status["expired"])
            self.assertEqual(handoff.pending(self.root),
                             dict(action="pending", stage="reserved", ticket_prefix=ticket[:8],
                                  expired=True))
        self.assertEqual(self.reserve(sid=C), {"action": "pending"})
        self.assertEqual(handoff.update(self.root, A, ticket, "status")["action"], "reserved")

    def test_lost_receipt_and_copied_ledger_cannot_transfer_ownership(self):
        ticket = self.reserve()["ticket"]
        path = self.root / ".pw-handoff/local.sqlite3"
        before = path.read_bytes()
        self.assertEqual(self.cli(A, "status")["ticket"], ticket)
        with self.assertRaises(ValueError):
            self.cli(B, "status")
        self.assertEqual(path.read_bytes(), before)
        handoff.update(self.root, A, ticket, "bind", B)
        other = self.root.parent / "copy"
        shutil.copytree(self.root, other)
        with self.assertRaises(ValueError):
            handoff.update(other, B, ticket, "accept")
        self.assertEqual(handoff.pending(self.root)["stage"], "bound")
        saved = handoff.update(self.root, B, ticket, "accept")
        self.assertEqual(self.cli(B, "status", "--ticket", ticket), saved)
        self.assertEqual(self.cli(A, "status"), saved)
        with self.assertRaises(ValueError):
            self.cli(A, "close", "--ticket", ticket, "--confirmed-stopped")

    def test_expiry_cannot_bind_or_automatically_close(self):
        ticket = self.reserve()["ticket"]
        with patch.object(handoff.time, "time", return_value=time.time()+1900):
            self.assertEqual(handoff.update(self.root, A, ticket, "bind", B)["action"], "expired")
            self.assertEqual(self.reserve(C)["action"], "pending")
        for sid, confirmed in [(B, True), (A, False)]:
            with self.assertRaises(ValueError):
                handoff.update(self.root, sid, ticket, "close", confirmed_stopped=confirmed)
        result = self.cli(A, "close", "--ticket", ticket, "--confirmed-stopped")
        self.assertEqual(result["action"], "closed")
        self.assertEqual(self.cli(A, "status"), result)
        self.assertEqual(handoff.pending(self.root), {"action": "clear"})
        self.assertEqual(self.reserve(A)["action"], "duplicate")
        self.assertEqual(self.reserve(C)["action"], "create_once")

    def test_contended_accept_and_close_never_both_succeed(self):
        ticket = self.reserve()["ticket"]
        handoff.update(self.root, A, ticket, "bind", B)
        gate = Barrier(2, timeout=10)

        def attempt(sid):
            gate.wait()
            try:
                return handoff.update(self.root, sid, ticket, "close" if sid == A else "accept",
                                      confirmed_stopped=sid == A)["action"]
            except ValueError:
                return "blocked"

        with ThreadPoolExecutor(max_workers=2) as pool:
            close, accept = pool.map(attempt, [A, B])
        self.assertIn((close, accept), [("blocked", "accepted"), ("closed", "closed")])
        self.assertEqual(self.cli(A, "status")["action"], accept)

    def test_legacy_ledger_remains_inspectable_and_never_reactivates_a_ticket(self):
        from contextlib import closing
        with closing(handoff.ledger(self.root, create=True)) as db:
            db.execute("""CREATE TABLE relay (ticket TEXT PRIMARY KEY, source TEXT UNIQUE, target TEXT UNIQUE,
                        checkpoint TEXT, digest TEXT, remaining INTEGER, created INTEGER, accepted INTEGER)""")
            ticket = os.urandom(16).hex()
            db.execute("INSERT INTO relay VALUES (?,?,?,?,?,?,?,NULL)",
                       (ticket, A, B, self.checkpoint.name, "", 0, int(time.time())))
        self.assertEqual(handoff.pending(self.root)["stage"], "bound")
        self.assertEqual(self.reserve(C)["action"], "pending")
        with self.assertRaises(ValueError):
            handoff.update(self.root, B, ticket, "accept")
        with closing(sqlite3.connect(self.root / ".pw-handoff/local.sqlite3")) as db:
            self.assertNotIn("scope", {r[1] for r in db.execute("PRAGMA table_info(relay)")})
            db.execute("UPDATE relay SET accepted=created")
            db.commit()
        self.assertEqual(self.reserve(C)["action"], "create_once")

    def test_unrecognized_ledger_is_not_treated_as_clear(self):
        directory = self.root / ".pw-handoff"
        directory.mkdir()
        path = directory / "local.sqlite3"
        path.write_bytes(b"")
        with self.assertRaises(ValueError):
            handoff.pending(self.root)
        self.assertEqual(path.read_bytes(), b"")

    def test_threshold_uses_current_unrounded_reading(self):
        samples = [reading(79.99), reading(80), reading(80)]
        with patch.object(handoff, "sample", side_effect=samples) as sample:
            self.assertEqual(self.cli(A, "reserve", "--sample")["action"], "monitor")
            self.assertEqual(self.cli(A, "reserve", "--sample", "--at", "90")["action"], "monitor")
            self.assertFalse((self.root / ".pw-handoff").exists())
            self.assertEqual(self.cli(A, "reserve", "--sample")["action"], "create_once")
            self.assertEqual([call.args for call in sample.call_args_list], [(A, None)] * 3)

    def test_invalid_samples_do_not_reserve(self):
        samples = [reading(99, 610), reading(99, -45), ValueError("missing"), OSError("no access"),
                   dict(reading(99), observed_at="2025-01-01T00:00:00")]
        with patch.object(handoff, "sample", side_effect=samples):
            for _ in samples:
                self.assertEqual(self.cli(A, "reserve", "--sample"), {"action": "unavailable"})
        self.assertFalse((self.root / ".pw-handoff").exists())

    def test_missing_or_conflicting_flags_cannot_enable_sampling(self):
        with patch.object(handoff, "sample", side_effect=AssertionError) as sample, redirect_stderr(io.StringIO()):
            for args in [("reserve",), ("reserve", "--sample", "--from-hook", os.urandom(16).hex()),
                         ("status", "--sample"), ("pending", "--from-hook", "invalid")]:
                with self.assertRaises(SystemExit) as caught:
                    self.cli(A, *args)
                self.assertEqual(caught.exception.code, 2)
            sample.assert_not_called()
        self.assertFalse((self.root / ".pw-handoff").exists())

    def test_binding_and_recipient_required(self):
        ticket = self.reserve()["ticket"]
        self.assertEqual(handoff.update(self.root, B, ticket, "accept")["action"], "await_binding")
        self.assertEqual(handoff.update(self.root, A, ticket, "status")["action"], "reserved")
        for sid, target in [(B, C), (A, A), (A, "invalid")]:
            with self.assertRaises(ValueError):
                handoff.update(self.root, sid, ticket, "bind", target)
        handoff.update(self.root, A, ticket, "bind", B)
        for sid, command, target in [(A, "bind", C), (A, "accept", None),
                                     (C, "accept", None), (C, "status", None)]:
            with self.assertRaises(ValueError):
                handoff.update(self.root, sid, ticket, command, target)
        self.assertEqual(handoff.update(self.root, B, ticket, "status")["action"], "bound")

    def test_recipient_can_wait_for_late_binding(self):
        ticket = self.reserve()["ticket"]
        with patch.object(handoff, "time", wraps=time) as clock:
            clock.sleep.side_effect = lambda _: handoff.update(self.root, A, ticket, "bind", B)
            result = self.cli(B, "accept", "--ticket", ticket, "--wait", "5")
        self.assertEqual(result["action"], "accepted")
        self.assertEqual(handoff.update(self.root, A, ticket, "status"), result)

    def test_invalid_checkpoint_cannot_create_ticket(self):
        with patch.object(Path, "resolve", side_effect=AssertionError("unexpected path lookup")):
            for name in (".PRIVATE/data", ".git/config", ".pw-handoff/local.sqlite3", str(self.checkpoint)):
                with self.assertRaises(ValueError):
                    handoff.fingerprint(self.root, name)
        outside = self.root.parent / "outside.md"
        outside.write_bytes(b"outside")
        for name, content in [(str(outside), b"saved"), ("PROJECT.md", b" \n"),
                              ("PROJECT.md", b"x" * 1048577)]:
            self.checkpoint.write_bytes(content)
            with self.assertRaises(ValueError):
                handoff.reserve(self.root, A, name, 1, {"action": "handoff"})
        self.assertFalse((self.root / ".pw-handoff").exists())

    def test_multiple_link_metadata_blocks_checkpoint_before_open(self):
        original = Path.stat

        def multiple(path, *args, **kwargs):
            result = original(path, *args, **kwargs)
            if path != self.checkpoint:
                return result
            fields = list(result)
            fields[stat.ST_NLINK] = 2
            return os.stat_result(fields)

        with patch.object(Path, "stat", multiple), patch.object(Path, "open") as opened:
            self.assertRaisesRegex(ValueError, "invalid checkpoint", self.reserve)
            opened.assert_not_called()
        self.assertFalse((self.root / ".pw-handoff").exists())

    def test_changed_or_expired_ticket_keeps_writes_blocked(self):
        ticket = self.reserve()["ticket"]
        handoff.update(self.root, A, ticket, "bind", B)
        self.checkpoint.write_bytes(b"newer")
        self.assertEqual(handoff.update(self.root, B, ticket, "accept")["action"], "changed")
        self.checkpoint.write_bytes(b"saved")
        with patch.object(handoff, "time", wraps=time) as clock:
            clock.time.return_value = time.time() + 1810
            self.assertEqual(handoff.update(self.root, B, ticket, "accept")["action"], "expired")
        self.assertEqual(handoff.update(self.root, A, ticket, "status")["action"], "bound")
        self.assertEqual(self.reserve(C)["action"], "pending")

    def test_interrupted_creation_and_acceptance_are_recoverable(self):
        ticket = self.reserve()["ticket"]  # The caller lost the create response.
        self.assertEqual(self.reserve(), {"action": "duplicate", "ticket": ticket})
        self.assertEqual(self.reserve(C)["action"], "pending")
        handoff.update(self.root, A, ticket, "bind", B)
        with patch.object(handoff, "fingerprint", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                handoff.update(self.root, B, ticket, "accept")
        self.assertEqual(handoff.update(self.root, B, ticket, "status")["action"], "bound")
        self.assertEqual(handoff.update(self.root, B, ticket, "accept")["action"], "accepted")

    def test_limit_cannot_be_reset_or_used_before_acceptance(self):
        ticket = self.reserve(limit=2)["ticket"]
        handoff.update(self.root, A, ticket, "bind", B)
        self.assertEqual(self.reserve(B, 3)["action"], "limit")
        handoff.update(self.root, B, ticket, "accept")
        second = self.reserve(B, 3)
        self.assertEqual(second["remaining"], 0)
        with self.assertRaises(ValueError):
            handoff.update(self.root, B, second["ticket"], "bind", A)
        handoff.update(self.root, B, second["ticket"], "bind", C)
        handoff.update(self.root, C, second["ticket"], "accept")
        self.assertEqual(self.reserve(C, 3)["action"], "limit")
        self.assertEqual(self.reserve(A, 3)["action"], "duplicate")

    def test_racing_reservations_and_claims_have_one_winner(self):
        def race(operation):
            barrier = Barrier(4, timeout=10)

            def worker(_):
                barrier.wait()
                return operation()

            with ThreadPoolExecutor(max_workers=4) as pool:
                return list(pool.map(worker, range(4)))

        results = race(self.reserve)
        self.assertCountEqual([r["action"] for r in results], ["create_once"] + ["duplicate"] * 3)
        ticket, = {r["ticket"] for r in results}
        handoff.update(self.root, A, ticket, "bind", B)
        claims = race(lambda: handoff.update(self.root, B, ticket, "accept"))
        self.assertCountEqual([r["action"] for r in claims], ["accepted"] + ["already_accepted"] * 3)


if __name__ == "__main__":
    unittest.main()
