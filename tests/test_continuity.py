"""Validate records, transfer and checksum integrity without business inputs."""

from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid


SKILL = Path(__file__).resolve().parents[1] / "skills/continuum"
SCRIPTS = SKILL / "scripts"
SPEC = importlib.util.spec_from_file_location("handoff", SCRIPTS / "handoff.py")
handoff = importlib.util.module_from_spec(SPEC)
with patch.object(sys, "path", [str(SCRIPTS), *sys.path]), patch.dict(sys.modules):
    SPEC.loader.exec_module(handoff)


class ContinuityTests(unittest.TestCase):
    def setUp(self):
        space = tempfile.TemporaryDirectory()
        self.addCleanup(space.cleanup)
        self.root = Path(space.name).resolve()
        self.name = uuid.uuid4().hex

    def workflow(self, *args, code=0):
        proc = subprocess.run([sys.executable, "-I", "-B", "-S", SCRIPTS / "workflow.py", *args],
                              cwd=self.root, capture_output=True, timeout=15)
        self.assertEqual(proc.returncode, code, proc.stderr)

    def test_generated_records_are_unfilled(self):
        self.workflow("init", self.root, "--name", self.name)
        self.workflow("task", self.root, self.name, self.name)
        self.workflow("delivery", self.root, self.name)
        for path in (self.root / "PROJECT.md", self.root / "records" / (self.name + ".md"),
                     self.root / "delivery" / (self.name + ".md")):
            with self.subTest(record=path.name):
                data = path.read_text("utf-8")
                self.assertNotIn("{{", data)
                title, *lines = data.splitlines()
                self.assertIn(self.name, title)
                tables = 0
                fields = 0
                columns = 0
                for line in lines:
                    if not line.strip() or line.startswith("## "):
                        columns = 0
                        continue
                    self.assertTrue(line.startswith("|") and line.endswith("|"), line)
                    cells = [item.strip() for item in line.strip("|").split("|")]
                    if not columns:
                        columns = len(cells)
                        self.assertGreaterEqual(columns, 2)
                        self.assertTrue(all(cells))
                        tables += 1
                    elif all(cell and set(cell) == {"-"} for cell in cells):
                        self.assertEqual(len(cells), columns)
                    else:
                        self.assertEqual(len(cells), columns)
                        self.assertFalse(any(cells[1:] if columns == 2 else cells), line)
                        fields += 1
                self.assertGreater(tables, 0)
                self.assertGreater(fields, 0)

    def test_record_survives_multiple_owners_and_cannot_be_replaced(self):
        self.workflow("task", self.root, self.name, self.name)
        record = self.root / "records" / (self.name + ".md")
        rel = record.relative_to(self.root).as_posix()
        owners = [str(uuid.uuid4()) for _ in range(3)]
        for index, (source, target) in enumerate(zip(owners, owners[1:])):
            observed = dict(action="handoff", used=80, window=100, percent=80,
                            observed_at=datetime.now(timezone.utc).isoformat())
            ticket = handoff.reserve(self.root, source, rel, 2, observed)
            self.assertEqual(ticket["remaining"], 1 - index)
            handoff.update(self.root, source, ticket["ticket"], "bind", target)
            receipt = handoff.update(self.root, target, ticket["ticket"], "accept")
            self.assertEqual(receipt["sha256"], hashlib.sha256(record.read_bytes()).hexdigest())
            self.assertEqual(receipt["action"], "accepted")
            # The new owner appends its own evidence only after acceptance.
            with record.open("ab") as out:
                out.write((receipt["sha256"] + "\n").encode())
            saved = record.read_bytes()
            self.workflow("task", self.root, self.name, self.name, code=2)
            self.assertEqual(record.read_bytes(), saved)
        self.assertEqual(list(record.parent.iterdir()), [record])
        self.assertFalse((self.root / "PROJECT.md").exists())
        self.assertEqual(handoff.reserve(self.root, owners[-1], rel, 2, observed)["action"], "limit")

    def test_unfinished_transfer_does_not_mutate_the_record(self):
        self.workflow("init", self.root)
        record = self.root / "PROJECT.md"
        original = record.read_bytes()
        source = str(uuid.uuid4())
        ticket = handoff.reserve(self.root, source, record.name, 1, dict(action="handoff"))
        self.assertEqual(handoff.pending(self.root)["stage"], "reserved")
        self.assertEqual(handoff.reserve(self.root, source, record.name, 1, dict(action="handoff")),
                         dict(action="duplicate", ticket=ticket["ticket"]))
        self.assertEqual(record.read_bytes(), original)
        self.assertEqual(handoff.pending(self.root)["stage"], "reserved")

    def test_verification_does_not_replace_the_registered_original(self):
        self.workflow("init", self.root)
        record = self.root / "PROJECT.md"
        receipt = self.root / (self.name + ".json")
        self.workflow("seal", record, receipt)
        before = receipt.read_bytes()
        self.assertEqual(json.loads(before)["sha256"], hashlib.sha256(record.read_bytes()).hexdigest())
        with record.open("ab") as out:
            out.write(os.urandom(8))
        self.workflow("verify", record, receipt, code=1)
        self.workflow("seal", record, receipt, code=2)
        self.assertEqual(receipt.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
