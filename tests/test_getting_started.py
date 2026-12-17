"""Check local onboarding from an arbitrary checkout without configuring Codex."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class GettingStartedTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name).resolve()
        self.checkout = base / "团队 工作流"
        self.project = base / "下个项目"
        self.project.mkdir()
        self.tool = self.checkout / "tools/start.py"
        for name in ("tools/start.py", "skills/personal-workflow/SKILL.md",
                     "skills/experiment-workflow/SKILL.md"):
            target = self.checkout / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, target)

    def invoke(self, *args, ok=True):
        # A non-UTF-8 pipe should still receive a complete portable Chinese prompt.
        res = subprocess.run([sys.executable, "-B", "-S", self.tool, *args],
                             cwd=self.project, capture_output=True, timeout=10,
                             env=dict(os.environ, PYTHONIOENCODING="ascii"))
        self.assertEqual(res.returncode == 0, ok)
        self.assertEqual(list(self.project.iterdir()), [])
        self.assertFalse((self.checkout / ".codex").exists())
        if not ok:
            self.assertFalse(res.stdout)
            return ""
        self.assertFalse(res.stderr)
        return res.stdout.decode("utf-8").strip()

    def test_default_is_general_and_desktop_requires_an_explicit_choice(self):
        text = self.invoke()
        self.assertEqual(text, self.invoke("personal"))
        self.assertNotIn("PermissionRequest", text)
        self.assertNotIn("PostToolUse", text)
        self.assertIn("实际成果", text)
        self.assertIn("写入权", self.invoke("resume"))
        self.assertIn("停止条件", self.invoke("experiment"))

    def test_all_prompts_use_the_checkout_location(self):
        for mode in ("personal", "resume", "experiment", "desktop"):
            with self.subTest(mode=mode):
                text = self.invoke(mode)
                name = "experiment" if mode == "experiment" else "personal"
                file = self.checkout / "skills" / (name + "-workflow") / "SKILL.md"
                self.assertIn("`" + file.as_posix() + "`", text)
                self.assertNotIn(self.project.as_posix(), text)
                if mode == "desktop":
                    for marker in ("80%", "同项目", "一次", "PermissionRequest", "PostToolUse",
                                   "--review-create", "其他请求保留原审批", "代我授信"):
                        self.assertIn(marker, text)

    def test_invalid_choice_and_missing_skill_do_not_print_an_unusable_prompt(self):
        self.invoke("unknown", ok=False)
        (self.checkout / "skills/personal-workflow/SKILL.md").unlink()
        self.invoke("personal", ok=False)
        self.assertIn("experiment-workflow", self.invoke("experiment"))

    def test_readme_links_use_portable_case_correct_paths(self):
        body = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertNotRegex(body, r"(?i)[a-z]:[/\\]experiment-workflow")
        links = re.findall(r"\]\(([^)]+)\)", body)
        for name in ("personal", "experiment"):
            self.assertIn(f"skills/{name}-workflow/SKILL.md", links)
        for link in links:
            if "://" in link or link.startswith("#"):
                continue
            current = ROOT
            for part in Path(link.split("#")[0]).parts:
                self.assertNotIn(part.lower(), ("..", ".private", ".pw-handoff"))
                self.assertIn(part, os.listdir(current), link)
                current = current / part
                self.assertFalse(current.is_symlink())
            self.assertTrue(current.is_file(), link)


if __name__ == "__main__":
    unittest.main()
