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
        for name in ("PROJECT.md", "AGENTS.md", "state.txt"):
            (self.project / name).write_text(os.urandom(32).hex(), encoding="utf-8")
        self.assertEqual(self.invoke(), first)

    def test_removed_modes_and_unexpected_arguments_cannot_issue_a_prompt(self):
        for arg in ("start", "resume", "experiment", "desktop", "--review-create", "unknown"):
            with self.subTest(arg=arg):
                self.invoke(arg, status=2)
        self.assertNotIn(self.invoke(), self.invoke("--help"))

    def test_missing_skill_does_not_print_an_unusable_prompt(self):
        (self.checkout / "skills/continuum/SKILL.md").unlink()
        self.invoke(status=2)

    def test_documented_launcher_works_without_other_files_or_dependencies(self):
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

    def test_release_identity_matches_documentation_and_console(self):
        def read(name):
            return (ROOT / name).read_text(encoding="utf-8")
        version, = re.findall(r"^# Continuum (\d+\.\d+)$", read("skills/continuum/SKILL.md"), re.M)
        name = "Continuum " + version
        self.assertTrue(read("README.md").splitlines()[0].endswith(" " + name))
        self.assertEqual(read("desktop/live/LOCAL.md").splitlines()[0], "# " + name + " 本机使用手册")
        self.assertIn('display_name: "' + name + '"', read("skills/continuum/agents/openai.yaml"))
        app = name + ' 试用版'
        self.assertIn(app + '</title>', read("desktop/live/monitor.html"))
        self.assertIn('class="versionBadge">' + version + ' 试用版<', read("desktop/live/monitor.html"))
        self.assertIn("'" + app + "'", read("desktop/live/monitor.js"))
        self.assertIn(".versionBadge{", read("desktop/live/monitor.css"))
        self.assertIn('Text = "' + app + ' · R4 · " + (Desktop.Demo ? "演示工作台" : "工作台")',
                      read("desktop/windows/Continuum.cs"))
        for path in ("README.md", "skills/continuum/SKILL.md"):
            self.assertEqual(set(re.findall(r"\$(continuum[\w-]*)", read(path))), {"continuum"})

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
                self.assertNotIn(part.lower(), ("..", ".private", ".pw-handoff", "tests"))
                self.assertIn(part, os.listdir(current), link)
                current = current / part
                self.assertFalse(current.is_symlink())
            self.assertTrue(current.is_file(), link)
            if anchor:
                headings = re.findall(r"^#{1,6} (.+)$", current.read_text("utf-8"), re.M)
                self.assertIn(anchor, {s.lower().replace(" ", "-") for s in headings}, link)


if __name__ == "__main__":
    unittest.main()
