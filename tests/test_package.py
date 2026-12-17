"""Exercise packaging in a clean project with only the declared sources."""

from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
SKILL = Path("skills/experiment-workflow")
FILES = (
    "SKILL.md", "agents/openai.yaml", "assets/PROJECT.md", "assets/TASK.md",
    "assets/DELIVERY.md", "references/WORKFLOW.md", "scripts/workflow.py",
)


class PackageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.repo = Path(temp.name)
        self.zip = self.repo / "dist/experiment-workflow.zip"
        for item in [Path("tools/package.py"), *(SKILL / name for name in FILES)]:
            (self.repo / item).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / item, self.repo / item)

    def build(self, success=True):
        result = subprocess.run(
            [sys.executable, "-B", "tools/package.py"], cwd=self.repo,
            capture_output=True, timeout=15,
        )
        self.assertEqual(result.returncode == 0, success, result.stderr)

    def test_portable_contents_and_links(self):
        (self.repo / SKILL / "extra.log").write_bytes(b"exclude me")
        self.build()
        with ZipFile(self.zip) as archive:
            self.assertCountEqual(archive.namelist(), ["experiment-workflow/" + f for f in FILES])
            archive.extractall(self.repo / "unpack")
        # Compare physical paths even when the Windows temp root is a junction.
        skill = (self.repo / "unpack/experiment-workflow").resolve()
        for name in FILES:
            member = skill / name
            self.assertEqual(member.read_bytes(), (ROOT / SKILL / name).read_bytes())
            if member.suffix == ".md":
                for link in re.findall(r"\]\(([^)]+)\)", member.read_text("utf-8")):
                    if "://" not in link:
                        dest = (member.parent / link.split("#")[0]).resolve()
                        self.assertTrue(dest.is_relative_to(skill) and dest.is_file(), link)

    def test_repeatable_build(self):
        self.build()
        original = self.zip.read_bytes()
        self.build()
        self.assertEqual(original, self.zip.read_bytes())

    def test_missing_source_keeps_last_build(self):
        self.build()
        original = self.zip.read_bytes()
        (self.repo / SKILL / "assets/TASK.md").unlink()
        self.build(success=False)
        self.assertEqual(original, self.zip.read_bytes())

    def test_unrelated_archive_preserved(self):
        self.zip.parent.mkdir()
        with ZipFile(self.zip, "w") as archive:
            archive.writestr("other.txt", b"unrelated")
        original = self.zip.read_bytes()
        self.build(success=False)
        self.assertEqual(original, self.zip.read_bytes())


if __name__ == "__main__":
    unittest.main()
