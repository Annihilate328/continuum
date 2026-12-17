"""Test only fixture isolation and data changes. Run Agent checks separately."""

import csv
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parent / "personal/relay.py"


class RelayInputs(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "新活动"

    def stage(self, name, success=True):
        result = subprocess.run(
            [sys.executable, "-B", SCRIPT, name, self.root],
            capture_output=True, timeout=15,
        )
        self.assertEqual(result.returncode == 0, success, result.stderr)
        return self.root / name

    def test_no_replacing_prior_work_or_skipping_input(self):
        self.assertFalse(self.stage("C", False).exists())
        project = self.stage("A") / "PROJECT.md"
        project.write_bytes(b"preserve")
        self.stage("A", False)
        self.assertEqual(project.read_bytes(), b"preserve")

    def test_decision_reuses_raw_measurements_and_one_existing_record(self):
        folder = self.stage("decision")
        self.assertEqual({p.name for p in folder.iterdir()}, {"PROJECT.md", "service.csv"})
        original = SCRIPT.parents[1] / "cases/service.csv"
        self.assertEqual((folder / "service.csv").read_bytes(), original.read_bytes())
        note = folder / "PROJECT.md"
        note.write_text("已交付的周会建议", encoding="utf-8")
        self.stage("decision", False)
        self.assertEqual(note.read_text("utf-8"), "已交付的周会建议")

    def test_only_working_documents_migrate(self):
        a = self.stage("A")
        for name in ("PROJECT.md", "brief.md", "unrelated.txt"):
            (a / name).write_text("updated-" + name, encoding="utf-8")
        b = self.stage("B")
        self.assertFalse((b / "unrelated.txt").exists())
        self.assertEqual((b / "PROJECT.md").read_bytes(), (a / "PROJECT.md").read_bytes())
        self.assertTrue((b / "brief.md").read_bytes().startswith((a / "brief.md").read_bytes()))
        (b / "PROJECT.md").write_bytes(b"corrected")
        c = self.stage("C")
        self.assertEqual((c / "PROJECT.md").read_bytes(), b"corrected")
        self.assertEqual((a / "PROJECT.md").read_bytes(), b"updated-PROJECT.md")
        self.assertEqual((c / "brief.md").read_bytes(), (b / "brief.md").read_bytes())

    def test_new_observations_and_uncertain_receipt(self):
        for stage, count in [("A", 54), ("B", 56)]:
            folder = self.stage(stage)
            with (folder / "attendance.csv").open(encoding="utf-8", newline="") as stream:
                rows = csv.DictReader(stream)
                self.assertEqual(sum(int(r["registered"]) - int(r["cancelled"]) for r in rows), count)
            job = json.loads((folder / "jobs.json").read_bytes())
            self.assertEqual(job["id"], "map-74")
            self.assertEqual(job["status"], "running" if stage == "A" else "complete")
        with (self.stage("C") / "final.csv").open(encoding="utf-8", newline="") as stream:
            self.assertEqual(sum(int(r["checked_in"]) for r in csv.DictReader(stream)), 51)
        send = json.loads((self.stage("rescue") / "send.json").read_bytes())
        self.assertEqual((send["state"], send["receipt"]), ("timeout", None))


if __name__ == "__main__":
    unittest.main()
