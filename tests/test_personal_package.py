"""Check personal-workflow in a project with no experiment skill installed."""

from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
SKILL = "personal-workflow"
FILES = (
    "SKILL.md", "agents/openai.yaml", "assets/PROJECT.md", "assets/TASK.md",
    "references/delivery.md", "references/handoff.md", "references/memory.md",
    "references/planning.md",
    "references/codex.md", "scripts/context_meter.py", "scripts/context_hook.py",
    "scripts/handoff.py", "scripts/verify_hooks.py",
)


class PersonalPackageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.repo = Path(temp.name)
        self.source = self.repo / "skills" / SKILL
        self.zip = self.repo / "dist" / (SKILL + ".zip")
        for path in [Path("tools/package.py"), *(Path("skills") / SKILL / f for f in FILES)]:
            (self.repo / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / path, self.repo / path)

    def build(self, skill=SKILL, success=True):
        result = subprocess.run(
            [sys.executable, "-B", "tools/package.py", skill], cwd=self.repo,
            capture_output=True, timeout=15,
        )
        self.assertEqual(result.returncode == 0, success, result.stderr)
        return result

    def test_standalone_contents_and_links(self):
        (self.source / "references/extra.md").write_bytes(b"exclude me")
        self.build()
        with ZipFile(self.zip) as archive:
            self.assertCountEqual(archive.namelist(), [f"{SKILL}/{f}" for f in FILES])
            archive.extractall(self.repo / "unpack")
        skill = (self.repo / "unpack" / SKILL).resolve()
        for name in FILES:
            member = skill / name
            self.assertEqual(member.read_bytes(), (self.source / name).read_bytes())
            if member.suffix == ".md":
                for link in re.findall(r"\]\(([^)]+)\)", member.read_text("utf-8")):
                    if "://" not in link and not link.startswith("#"):
                        target = (member.parent / link.split("#")[0]).resolve()
                        self.assertTrue(target.is_relative_to(skill) and target.is_file(), link)

    def test_repeatable_build_preserves_experiment_archive(self):
        self.zip.parent.mkdir()
        old = self.zip.with_name("experiment-workflow.zip")
        with ZipFile(old, "w") as archive:
            archive.writestr("experiment-workflow/SKILL.md", b"existing skill")
        original = old.read_bytes()
        self.build()
        first = self.zip.read_bytes()
        self.build()
        self.assertEqual(first, self.zip.read_bytes())
        self.assertEqual(original, old.read_bytes())

    def test_missing_source_keeps_last_build(self):
        self.build()
        original = self.zip.read_bytes()
        (self.source / "references/handoff.md").unlink()
        self.build(success=False)
        self.assertEqual(original, self.zip.read_bytes())

    def test_upgrade_from_first_release(self):
        self.zip.parent.mkdir()
        with ZipFile(self.zip, "w") as old:
            old.comment = b"personal-workflow/tools/package.py/v1"
            for name in FILES[:8]:
                old.writestr(f"{SKILL}/{name}", b"previous revision")
        self.build()
        with ZipFile(self.zip) as new:
            self.assertEqual(new.namelist(), [f"{SKILL}/{name}" for name in FILES])

    def test_matching_filenames_without_marker_are_preserved(self):
        self.zip.parent.mkdir()
        with ZipFile(self.zip, "w") as archive:
            for name in FILES:
                archive.writestr(f"{SKILL}/{name}", b"unrelated")
        original = self.zip.read_bytes()
        self.build(success=False)
        self.assertEqual(original, self.zip.read_bytes())

    def test_upgrade_from_previous_meter_release(self):
        self.zip.parent.mkdir()
        with ZipFile(self.zip, "w") as old:
            old.comment = b"personal-workflow/tools/package.py/v1"
            for name in FILES[:12]:
                old.writestr(f"{SKILL}/{name}", b"previous version")
        self.build()
        with ZipFile(self.zip) as new:
            self.assertEqual(new.namelist(), [f"{SKILL}/{name}" for name in FILES])

    def test_unknown_skill_rejected_before_writing(self):
        result = self.build("unknown-workflow", success=False)
        self.assertEqual(result.returncode, 2)
        self.assertFalse(self.zip.parent.exists())


if __name__ == "__main__":
    unittest.main()
