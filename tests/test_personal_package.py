"""Check personal-workflow in a project with no experiment skill installed."""

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import unittest
import uuid
from zipfile import ZipFile

if __package__:
    from .fixture_paths import shell_workspace
else:
    from fixture_paths import shell_workspace


ROOT = Path(__file__).resolve().parents[1]
SKILL = "personal-workflow"
FILES = (
    "SKILL.md", "agents/openai.yaml", "assets/PROJECT.md", "assets/TASK.md",
    "references/delivery.md", "references/handoff.md", "references/memory.md",
    "references/planning.md",
    "references/codex.md", "scripts/context_meter.py", "scripts/context_hook.py",
    "scripts/handoff.py", "scripts/verify_hooks.py", "scripts/desktop.py",
)


class PersonalPackageTests(unittest.TestCase):
    def setUp(self):
        temp = shell_workspace()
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

    def test_portable_desktop_flow_from_threshold_to_receipt(self):
        """Simulated events only. No Codex registration, trust or network access."""
        self.build()
        # Windows TEMP may contain an 8.3 alias. Desktop roots use the full physical path.
        base = self.repo.resolve() / "离线 试用"
        with ZipFile(self.zip) as archive:
            archive.extractall(base)
        scripts = base / SKILL / "scripts"
        desktop, relay = scripts / "desktop.py", scripts / "handoff.py"
        root = base / "工作坊 项目"
        root.mkdir()
        doc = root / "项目 进度.md"
        doc.write_bytes(b"offline fixture: preserve this text locally")
        src, dst, project = (str(uuid.uuid4()) for _ in range(3))
        home = base / "synthetic"
        file = home / f"sessions/2025/03/15/rollout-2025-03-15T09-00-00-{src}.jsonl"
        file.parent.mkdir(parents=True)
        listing = {"projects": [dict(projectId=project, hostId="local", projectKind="local",
                                     path=str(root), rootPaths=[str(root)])]}

        def run(*args, event=None, command=None, sid=src):
            argv = [sys.executable, "-I", "-B", "-S", *args]
            if command:
                argv = command if os.name == "nt" else shlex.split(command)
            proc = subprocess.run(argv, cwd=root, input=json.dumps(event).encode(), timeout=15,
                                  env=dict(os.environ, CODEX_HOME=str(home), CODEX_THREAD_ID=sid),
                                  capture_output=True)
            self.assertEqual((proc.returncode, proc.stderr), (0, b""))
            self.assertNotIn(b"offline fixture", proc.stdout)
            return json.loads(proc.stdout) if proc.stdout else None

        setup = run(desktop, "prepare", "--root", root, "--review-create", event=listing)
        commands = {k: v[0]["hooks"][0]["command"] for k, v in setup["hooks"].items()}
        common = dict(session_id=src, cwd=str(root), turn_id="original", transcript_path=str(file))
        for used in (7900, 7999, 8000):
            info = dict(last_token_usage=dict(total_tokens=used), model_context_window=10000,
                        total_token_usage=dict(total_tokens=900000))
            evt = dict(type="event_msg", timestamp=datetime.now(timezone.utc).isoformat(),
                       payload=dict(type="token_count", info=info))
            file.write_bytes(json.dumps(evt).encode()+b"\n")
            signal = run(command=commands["PostToolUse"],
                         event=dict(common, hook_event_name="PostToolUse"))
            if used < 8000:
                self.assertIsNone(signal)
        context = signal["hookSpecificOutput"]["additionalContext"]
        code = re.search(r"--from-hook ([0-9a-f]{32})\b", context)[1]
        booking = run(relay, "reserve", "--checkpoint", doc.name, "--from-hook", code)
        self.assertEqual((booking["action"], booking["trigger"], booking["remaining"]),
                         ("create_once", "PostToolUse", 0))
        ticket = booking["ticket"]
        self.assertEqual(run(relay, "pending"), dict(action="pending", stage="reserved",
                                                     ticket_prefix=ticket[:8], expired=False))
        opts = ("--root", root, "--ticket", ticket, "--project-id", project)
        request = run(desktop, "request", *opts)
        self.assertNotIn(code, request["prompt"])
        event = dict(common, hook_event_name="PermissionRequest",
                     tool_name="mcp__codex_app__create_thread", tool_input=request)
        decision = run(command=commands["PermissionRequest"], event=event)
        self.assertEqual(decision["hookSpecificOutput"]["decision"]["behavior"], "allow")
        self.assertIsNone(run(command=commands["PermissionRequest"], event=event))
        self.assertEqual(run(relay, "bind", "--ticket", ticket, "--target", dst)["action"], "bound")
        self.assertEqual(run(relay, "pending")["stage"], "bound")
        accepted = run(relay, "accept", "--ticket", ticket, sid=dst)
        self.assertEqual((accepted["source"], accepted["target"], accepted["sha256"]),
                         (src, dst, booking["sha256"]))
        result = run(desktop, "receipt", *opts)
        self.assertEqual(run(relay, "pending"), {"action": "clear"})
        self.assertEqual((result["decision"], result["action"], result["matches_template"]),
                         ("allowed", "accepted", True))
        self.assertFalse((root / ".codex").exists() or (root / "AGENTS.md").exists())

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

    def test_upgrade_from_project_hook_release(self):
        self.zip.parent.mkdir()
        with ZipFile(self.zip, "w") as old:
            old.comment = b"personal-workflow/tools/package.py/v1"
            for name in FILES[:13]:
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
