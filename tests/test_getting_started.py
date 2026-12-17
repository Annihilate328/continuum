"""Check local onboarding from an arbitrary checkout without configuring Codex."""
import json
import os
from pathlib import Path
import re
import shlex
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

    def invoke(self, *args, status=0):
        # A non-UTF-8 pipe should still receive a complete portable Chinese prompt.
        before = {p.name: p.read_bytes() for p in self.project.iterdir()}
        res = subprocess.run([sys.executable, "-B", "-S", self.tool, *args],
                             cwd=self.project, capture_output=True, timeout=10,
                             env=dict(os.environ, PYTHONIOENCODING="ascii"))
        self.assertEqual(res.returncode, status, res.stderr)
        self.assertEqual({p.name: p.read_bytes() for p in self.project.iterdir()}, before)
        self.assertFalse((self.checkout / ".codex").exists())
        if status:
            self.assertFalse(res.stdout)
            self.assertTrue(res.stderr)
            return ""
        self.assertFalse(res.stderr)
        return res.stdout.decode("utf-8").strip()

    def test_local_prompt_is_the_ui_prompt_with_only_the_skill_reference_replaced(self):
        folder = self.checkout / "skills/continuum"
        descriptor = (ROOT / "skills/continuum/agents/openai.yaml").read_text("utf-8")
        default, = [line.partition(":")[2] for line in descriptor.splitlines()
                    if line.strip().startswith("default_prompt:")]
        # UI strings in this descriptor are double-quoted scalar values.
        installed = json.loads(default)
        self.assertEqual(installed.count("$continuum"), 1)
        text = self.invoke()
        self.assertEqual(text, installed.replace("$continuum", f"`{folder.as_posix()}/SKILL.md`"))
        self.assertEqual(len(text.splitlines()), 1)
        self.assertNotIn(self.project.as_posix(), text)
        for grant in ("我授权", "我允许", "PostToolUse", "PermissionRequest", "--review-create"):
            self.assertNotIn(grant, text)

    def test_same_start_for_new_and_existing_projects(self):
        first = self.invoke()
        (self.project / "PROJECT.md").write_text("待办见旧记录。", encoding="utf-8")
        (self.project / "service.csv").write_bytes(b"build,requests_per_s\nr2,1000\n")
        (self.project / "AGENTS.md").write_text("干扰内容，不能写入提示词。", encoding="utf-8")
        self.assertEqual(self.invoke(), first)

    def test_removed_modes_and_unexpected_arguments_cannot_issue_a_prompt(self):
        for arg in ("start", "resume", "experiment", "desktop", "--review-create", "unknown"):
            with self.subTest(arg=arg):
                self.invoke(arg, status=2)
        self.assertNotIn(self.invoke(), self.invoke("--help"))

    def test_missing_skill_does_not_print_an_unusable_prompt(self):
        (self.checkout / "skills/continuum/SKILL.md").unlink()
        self.invoke(status=2)

    def test_readme_launch_example_works_without_other_files_or_dependencies(self):
        body = (ROOT / "README.md").read_text("utf-8")
        commands = [shlex.split(line) for line in body.splitlines()
                    if line.startswith("python ") and "tools/start.py" in line]
        self.assertEqual(commands, [["python", "-B", "tools/start.py"]])
        result = subprocess.run([sys.executable, "-S", "-B", "tools/start.py"], cwd=self.checkout,
                                capture_output=True, check=True, timeout=10)
        self.assertEqual(result.stdout.decode("utf-8").strip(), self.invoke())
        self.assertFalse(result.stderr)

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
        for link in links:
            if "://" in link:
                continue
            href, _, anchor = link.partition("#")
            current = ROOT if href else ROOT / "README.md"
            for part in Path(href).parts:
                self.assertNotIn(part.lower(), ("..", ".private", ".pw-handoff"))
                self.assertIn(part, os.listdir(current), link)
                current = current / part
                self.assertFalse(current.is_symlink())
            self.assertTrue(current.is_file(), link)
            if anchor:
                headings = re.findall(r"^#{1,6} (.+)$", current.read_text("utf-8"), re.M)
                self.assertIn(anchor, {s.lower().replace(" ", "-") for s in headings}, link)


if __name__ == "__main__":
    unittest.main()
