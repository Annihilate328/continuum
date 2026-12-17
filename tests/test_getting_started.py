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
        for name in ("tools/start.py", "skills/continuum/SKILL.md"):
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
        self.assertEqual(text, self.invoke("start"))
        self.assertNotIn("PermissionRequest", text)
        self.assertNotIn("PostToolUse", text)
        self.assertIn("实际成果", text)
        self.assertIn("写入权", self.invoke("resume"))
        self.assertIn("停止条件", self.invoke("experiment"))

    def test_all_prompts_use_the_checkout_location(self):
        for mode in ("start", "resume", "experiment", "desktop"):
            with self.subTest(mode=mode):
                text = self.invoke(mode)
                file = self.checkout / "skills/continuum/SKILL.md"
                self.assertIn("`" + file.as_posix() + "`", text)
                self.assertNotIn(self.project.as_posix(), text)
                if mode == "desktop":
                    for marker in ("80%", "同项目", "一次", "PermissionRequest", "PostToolUse",
                                   "--review-create", "其他请求保留原审批", "代我授信"):
                        self.assertIn(marker, text)

    def test_invalid_choice_and_missing_skill_do_not_print_an_unusable_prompt(self):
        self.invoke("unknown", ok=False)
        (self.checkout / "skills/continuum/SKILL.md").unlink()
        for mode in ("start", "experiment", "resume", "desktop"):
            with self.subTest(mode=mode):
                self.invoke(mode, ok=False)

    def test_discovery_has_one_skill_and_one_agent_descriptor(self):
        skills = ROOT / "skills"
        entries = [p for p in skills.iterdir() if not p.name.startswith(".")]
        self.assertEqual(entries, [skills / "continuum"])
        folder, = entries
        self.assertFalse(folder.is_symlink())
        entry = (folder / "SKILL.md").read_text("utf-8")
        self.assertIn("\nname: continuum\n", entry)
        descriptor = (folder / "agents/openai.yaml").read_text("utf-8")
        self.assertEqual(re.findall(r"\$([a-z-]+)", descriptor), ["continuum"])
        links = set(re.findall(r"\]\(([^)]+)\)", entry))
        self.assertTrue({"references/experiments.md", "references/handoff.md",
                         "references/codex.md", "assets/TASK.md"} <= links)

    def test_readme_links_use_portable_case_correct_paths(self):
        body = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertNotRegex(body, r"(?i)[a-z]:[/\\][^\n]+[/\\]SKILL\.md")
        links = re.findall(r"\]\(([^)]+)\)", body)
        self.assertEqual({f for f in links if f.endswith("SKILL.md")}, {"skills/continuum/SKILL.md"})
        headings = {s.lower().replace(" ", "-") for s in re.findall(r"^#{2,4} (.+)$", body, re.M)}
        self.assertTrue({link[1:] for link in links if link.startswith("#")} <= headings)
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
