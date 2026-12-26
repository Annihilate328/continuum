"""Synthetic desktop workload and ownership checks. No desktop client or live Hook."""
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import UUID, uuid4

with patch.object(sys, "path", [str(Path(__file__).resolve().parent), *sys.path]), patch.dict(sys.modules):
    import desktop_workload as workload


def uid():
    return str(uuid4())


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


class DesktopWorkload(unittest.TestCase):
    def setUp(self):
        modules = patch.dict(sys.modules, dispatch=workload.dispatch)
        modules.start()
        self.addCleanup(modules.stop)
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.job, self.source, self.target = "DT-00112233", uid(), uid()
        self.data = self.root / (self.job + ".txt")
        self.spec = self.root / (self.job + ".json")
        self.record = self.root / (self.job + ".md")
        self.result = self.root / (self.job + "-delivery.json")
        self.info = workload.prepare(self.root, self.job, 2001, 123456)

    def freeze(self):
        self.frozen = workload.freeze(self.root, self.job, self.source)
        self.original = digest(self.record)
        self.assertEqual(self.frozen["digest"], self.original)
        self.assertEqual(self.frozen["counts"], [9, 2])
        self.assertEqual(workload.inspect(self.root, self.job, self.source),
                         dict(action="checked", digest=self.original, source=self.source, job=self.job))

    def bind(self, limit=1):
        self.freeze()
        turn = uid()
        sample = dict(action="handoff", used=80, window=100, threshold=80,
                      observed_at=datetime.now(timezone.utc).isoformat())
        # Only synthetic events in this test's disposable project. No transcript lookup.
        signal = workload.handoff.record_hook(self.root, self.source, 80, sample, True, turn=turn)
        grant = workload.handoff.reserve(self.root, self.source, self.record.name, limit,
                                         dict(threshold=80), signal, hook_turn=turn)
        self.assertEqual((grant["action"], grant["trigger"], grant["sha256"]),
                         ("create_once", "PostToolUse", self.original))
        self.ticket = grant["ticket"]
        receipt = workload.handoff.update(self.root, self.source, self.ticket, "bind", self.target)
        self.assertEqual(receipt["action"], "bound")

    def accept(self, limit=1):
        self.bind(limit)
        receipt = workload.handoff.update(self.root, self.target, self.ticket, "accept")
        self.assertEqual((receipt["action"], receipt["target"], receipt["sha256"]),
                         ("accepted", self.target, self.original))

    def deliver(self, total=11, *, sid=None, ticket=None):
        return workload.deliver(self.root, self.job, sid or self.target, total, ticket or self.ticket)

    def assert_frozen(self):
        self.assertFalse(self.result.exists())
        self.assertEqual(digest(self.record), self.original)
        state = workload.dispatch.process(self.root, self.record.name, self.source)
        self.assertTrue(state["frozen"])
        self.assertEqual(state["board"]["owner"], self.source)
        self.assertEqual(state["board"]["transfer"], self.info["request"])

    def test_ticket_transfers_one_request_and_one_artifact(self):
        self.assertEqual(str(UUID(self.info["request"])), self.info["request"])
        self.assertEqual(self.info, json.loads(self.spec.read_bytes()))
        self.assertEqual(self.info["sha256"], digest(self.data))
        self.assertEqual(digest(self.data), "dc94646802bbfd9b8fbd945a11d3627fe526ba12933d5ad87eb5350c3ed7d4ed")
        self.accept()
        self.assert_frozen()
        output = self.deliver()
        transferred = digest(self.record)
        self.assertNotEqual(transferred, self.original)
        report = dict(self.info, counts=[9, 2], total=11, source=self.source, owner=self.target,
                      epoch=1, checkpoint=self.original, transferred=transferred)
        self.assertEqual(output, dict(report, action="delivered", file=self.result.name,
                                      file_sha256=digest(self.result)))
        self.assertEqual(json.loads(self.result.read_bytes()), report)
        self.assertNotIn(self.ticket, self.result.read_text(encoding="utf8"))
        self.assertNotIn(self.ticket, self.record.read_text(encoding="utf8"))
        after = workload.dispatch.process(self.root, self.record.name, self.target)
        self.assertFalse(after["frozen"])
        board = after["board"]
        self.assertEqual((board["owner"], board["epoch"], board["jobs"]), (self.target, 1, {}))
        receipt = board["receipt"]
        self.assertEqual((receipt["op"], receipt["source"], receipt["target"], receipt["sha256"]),
                         ("take", self.source, self.target, self.original))
        self.assertEqual(receipt["proof"], self.info["request"])
        self.assertEqual(receipt["transfer"], self.info["request"])
        self.assertEqual(receipt["ticket_prefix"], self.ticket[:8])
        self.assertEqual(workload.handoff.pending(self.root)["action"], "clear")
        with self.assertRaises(ValueError):
            workload.dispatch.process(self.root, self.record.name, self.source, transferred,
                                      dict(op="configure", lead={}, policy={}, proof=uid()))

    def test_unauthorized_or_premature_handoff(self):
        self.bind()
        with self.assertRaises(ValueError):
            workload.inspect(self.root, self.job, self.target)
        with self.assertRaises(ValueError):
            self.deliver()
        with self.assertRaises(ValueError):
            workload.handoff.update(self.root, uid(), self.ticket, "accept")
        self.assert_frozen()
        workload.handoff.update(self.root, self.target, self.ticket, "accept")
        for args in (dict(sid=self.source), dict(sid=uid()), dict(ticket=uuid4().hex)):
            with self.subTest(keys=list(args)), self.assertRaises(ValueError):
                self.deliver(**args)
            self.assert_frozen()

    def test_reject_additional_relay_budget(self):
        self.accept(limit=2)
        with self.assertRaises(ValueError):
            self.deliver()
        self.assert_frozen()

    def test_bad_total_or_type_cannot_change_owner(self):
        self.accept()
        for total in (10, 12, "11", 11.0, True):
            with self.subTest(total=total), self.assertRaises(ValueError):
                self.deliver(total)
            self.assert_frozen()

    def test_reject_changed_original_or_request(self):
        self.accept()
        raw = self.data.read_bytes()
        self.data.write_bytes(b"999" + raw[3:])
        with self.assertRaises(ValueError):
            self.deliver()
        self.assert_frozen()
        self.data.write_bytes(raw)
        for mutation in (dict(request=uid()), dict(sha256="0" * 64), dict(job="DT-FFFFFFFF"),
                         dict(rows=2000), dict(rows=2001.0), dict(owner=uid())):
            self.spec.write_text(json.dumps(dict(self.info, **mutation)), encoding="ascii")
            with self.subTest(fields=list(mutation)), self.assertRaises(ValueError):
                self.deliver()
            self.assert_frozen()

    def test_duplicate_keys_and_noncanonical_request_bytes(self):
        self.accept()
        canonical = self.spec.read_bytes()
        for changed in (b'{"rows": 2001, ' + canonical[1:], canonical + b"\n"):
            self.spec.write_bytes(changed)
            with self.subTest(size=len(changed)), self.assertRaises(ValueError):
                self.deliver()
            self.assert_frozen()

    def test_changed_checkpoint_after_acceptance(self):
        self.accept()
        changed = b"altered\n" + self.record.read_bytes()
        self.record.write_bytes(changed)
        with self.assertRaises(ValueError):
            self.deliver()
        self.assertEqual(self.record.read_bytes(), changed)
        self.assertFalse(self.result.exists())

    def test_existing_artifact_cannot_be_overwritten(self):
        self.accept()
        self.result.write_bytes(b"existing")
        with self.assertRaises(ValueError):
            self.deliver()
        self.assertEqual(self.result.read_bytes(), b"existing")
        self.assertEqual(digest(self.record), self.original)

    def test_duplicate_delivery_and_initialization(self):
        self.accept()
        report = self.deliver()
        with self.assertRaises(ValueError):
            self.deliver()
        with self.assertRaises((FileExistsError, ValueError)):
            workload.prepare(self.root, self.job, 999, 123)
        with self.assertRaises((FileExistsError, ValueError)):
            workload.freeze(self.root, self.job, self.source)
        self.assertEqual(report["transferred"], digest(self.record))
        self.assertEqual(report["file_sha256"], digest(self.result))
        self.assertEqual(self.info, json.loads(self.spec.read_bytes()))
        self.assertEqual(self.info["sha256"], digest(self.data))


if __name__ == "__main__":
    unittest.main()
