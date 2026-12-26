"""Review a synthetic refused input without launching a process or reading a real attempt."""
from contextlib import ExitStack, closing, redirect_stdout
from datetime import datetime, timezone
from io import StringIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch
from uuid import uuid4

with patch.object(sys, "path", [str(Path(__file__).resolve().parent), *sys.path]), patch.dict(sys.modules):
    import verify_threshold as check
    import native_threshold as native


def uid():
    return str(uuid4())


class NativeRetry(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.output = self.stack.enter_context(redirect_stdout(StringIO()))
        base = Path(self.stack.enter_context(TemporaryDirectory())).resolve()
        self.root = base / "project"
        self.root.mkdir()
        self.report = base / "refusal.jsonl"
        self.marker = native.handoff.ledger_path(self.root, create=True).parent / "verify-threshold.once"
        self.record = uuid4().hex + ".md"
        self.marker.write_text(self.record, encoding="ascii")
        parent = native.ws.directory(native.ROOT / "dist", create=True)
        folder = self.stack.enter_context(TemporaryDirectory(prefix="native-check-", dir=parent))
        self.db = native.ws.directory(Path(folder)) / "control.db"
        self.thread, self.request = uid(), uid()
        self.events = [
            dict(event="batch", rows=400_000, threshold=80),
            dict(event="isolated", db=str(self.db), request=self.request),
            dict(event="process", pid=317),
            dict(event="ready", live=True, threshold=80, expected_window=500_000),
            dict(event="request", method="thread/start", number=1),
            dict(event="thread", method="thread/start", thread=self.thread),
            dict(event="request", method="turn/start", number=1),
            dict(event="exit", pid=317, status=0),
            dict(event="stopped", error="Refused", reason="turn/start"),
        ]
        self.args = SimpleNamespace(root=self.root, project_id=uid(), at=80, expect_window=500_000,
                                    live=True, hook_dir=None, retry_refused=self.report)
        self.job = native.Batch(200_000)
        self.job.preflight(self.args)

    def review(self, events=None):
        rows = self.events if events is None else events
        self.report.write_text("".join(json.dumps(e) + "\n" for e in rows), encoding="ascii")
        return self.job.retry_marker(self.args, self.marker, self.report)

    def test_one_retry_keeps_the_original_marker_and_request(self):
        retry = self.review()
        self.assertEqual(retry, self.marker.with_name("verify-threshold-refused.once"))
        record = uuid4().hex + ".md"
        with retry.open("x", encoding="ascii") as file:
            file.write(record)
        original_db = native.dialogue.DB
        with ExitStack() as attempt:
            self.job.prepare(attempt, self.args, record)
            self.addCleanup(native.ws.directory(self.job.directory).rmdir)
            self.assertNotEqual(self.job.db, self.db)
            self.assertEqual(self.job.request, self.request)
            self.assertEqual(self.job.refused, self.thread)
            client = Mock()
            client.rpc.side_effect = [dict(data=[]), dict(data=[dict(id=uid())])]
            self.job.confirm_unstarted(client)
            self.assertEqual(client.rpc.call_args_list, [call("thread/loaded/list", limit=100),
                             call("thread/list", limit=100, cwd=str(self.root))])
        self.assertEqual(native.dialogue.DB, original_db)
        launch = Mock(side_effect=AssertionError("retry already claimed"))
        with self.assertRaises(FileExistsError):
            check.run(self.args, self.stack, launch, job=self.job)
        launch.assert_not_called()
        self.assertEqual(self.marker.read_text(encoding="ascii"), self.record)
        self.assertEqual(retry.read_text(encoding="ascii"), record)

    def test_incomplete_or_ambiguous_attempt(self):
        for events in (self.events[:-1], self.events[:7] + self.events[8:],
                       self.events[:7] + [dict(event="started", turn=uid())] + self.events[7:],
                       self.events[:7] + [self.events[6]] + self.events[7:]):
            with self.subTest(events=[e["event"] for e in events]), self.assertRaises(ValueError):
                self.review(events)
        for index, key, value in (
                (0, "rows", 399_999), (0, "threshold", 79), (3, "live", False),
                (3, "expected_window", 500_001), (3, "threshold", 79),
                (4, "method", "thread/resume"), (4, "number", 2), (5, "method", "thread/resume"),
                (6, "method", "thread/start"), (6, "number", 2), (7, "pid", 318), (7, "status", 1),
                (8, "error", "TimeoutError"), (8, "reason", "thread/start")):
            with self.subTest(index=index, key=key), patch.dict(self.events[index], {key: value}):
                with self.assertRaises(ValueError):
                    self.review()

    def test_only_oversize_packed_input_can_change_to_lines(self):
        self.args.expect_window = self.events[3]["expected_window"] = 400_000
        self.events[0]["rows"] = 320_000
        self.job = native.Batch(160_000)
        self.job.preflight(self.args)
        with self.assertRaises(ValueError):
            self.review()
        with self.assertRaises(ValueError):
            native.Batch(400_000).preflight(SimpleNamespace(root=self.root, expect_window=500_000))

    def test_writes_or_unrelated_report(self):
        for path in (self.db, self.db.with_suffix(".db-wal"), self.root / self.record):
            with self.subTest(path=path.name):
                path.write_bytes(b"prior write")
                with self.assertRaises(ValueError):
                    self.review()
                self.assertEqual(path.read_bytes(), b"prior write")
                path.unlink()
        self.report = self.root / "unexpected.jsonl"
        with self.assertRaises(ValueError):
            self.review()

    def test_prior_hook_or_other_outstanding_signal(self):
        native.handoff.record_hook(self.root, self.thread, 80, dict(action="unavailable"), audit=True)
        with self.assertRaises(ValueError):
            self.review()

    def test_prior_grant_or_relay(self):
        sid = uid()
        sample = dict(action="handoff", used=80, window=100, observed_at=datetime.now(timezone.utc).isoformat())
        native.handoff.record_hook(self.root, sid, 80, sample, audit=True, turn=uid())
        with self.assertRaises(ValueError):
            self.review()
        native.handoff.record_hook(self.root, sid, 80, dict(action="unavailable"), audit=True)
        self.review()  # Earlier unrelated diagnostics alone are not a grant.
        with closing(native.handoff.ledger(self.root)) as db:
            db.execute("CREATE TABLE relay (ticket TEXT PRIMARY KEY)")
        with self.assertRaises(ValueError):
            self.review()

    def test_active_persisted_and_incomplete_thread_lists(self):
        self.review()
        self.job.root = self.root
        for loaded, saved in (
                (dict(data=[self.thread]), None), (dict(data=[uid()]), None),
                (dict(data=[], nextCursor="more"), None),
                (dict(data=[]), dict(data=[dict(id=uid()), dict(id=self.thread)])),
                (dict(data=[]), dict(data=[], nextCursor="more"))):
            client = Mock()
            client.rpc.side_effect = [loaded, saved]
            with self.subTest(loaded=loaded, saved=saved), self.assertRaises(ValueError):
                self.job.confirm_unstarted(client)
            self.assertEqual(client.rpc.call_count, 1 if saved is None else 2)
        self.assertNotIn("refused_input_reviewed", self.output.getvalue())


if __name__ == "__main__":
    unittest.main()
