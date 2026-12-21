"""Exercise Continuum's single release artifact in an isolated checkout."""

from datetime import datetime, timezone
import hashlib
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
SKILL = "continuum"
FILES = (
    "SKILL.md", "agents/openai.yaml",
    "assets/PROJECT.md", "assets/TASK.md", "assets/DELIVERY.md",
    "references/planning.md", "references/memory.md", "references/experiments.md",
    "references/handoff.md", "references/dispatch.md", "references/coordination.md",
    "references/app-server.md", "references/delivery.md", "references/codex.md",
    "scripts/workflow.py", "scripts/context_meter.py", "scripts/context_hook.py",
    "scripts/handoff.py", "scripts/dispatch.py", "scripts/feedback.py", "scripts/usage.py",
    "scripts/app_server.py", "scripts/desktop.py",
)


class RepositoryTests(unittest.TestCase):
    def test_no_stored_test_inputs_or_outputs(self):
        directory = ROOT / "tests"
        unexpected = []
        for entry in directory.iterdir():
            if entry.name in {"__pycache__", ".pytest_cache", ".private"}:
                continue
            if entry.is_symlink() or not entry.is_file() or (
                entry.suffix != ".py" and entry.name != "REVIEW.md"
            ):
                unexpected.append(entry.name)
        self.assertEqual(sorted(unexpected), [])


class PackageTests(unittest.TestCase):
    def setUp(self):
        temp = shell_workspace()
        self.addCleanup(temp.cleanup)
        self.repo = Path(temp.name)
        self.source = self.repo / "skills" / SKILL
        self.zip = self.repo / "dist" / (SKILL + ".zip")
        for path in [Path("tools/package.py"), *(Path("skills") / SKILL / f for f in FILES)]:
            (self.repo / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / path, self.repo / path)

    def build(self, *args, success=True):
        result = subprocess.run(
            [sys.executable, "-B", "tools/package.py", *args], cwd=self.repo,
            capture_output=True, timeout=15,
        )
        self.assertEqual(result.returncode == 0, success, result.stderr)
        return result

    def test_standalone_contents_and_links(self):
        (self.source / "references/extra.md").write_bytes(b"exclude me")
        self.build()
        with ZipFile(self.zip) as archive:
            self.assertEqual(archive.namelist(), [f"{SKILL}/{f}" for f in FILES])
            self.assertIsNone(archive.testzip())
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

    def test_excludes_the_repository_check_even_if_a_stale_copy_is_present(self):
        source = ROOT / "tests/verify_hooks.py"
        stale = self.source / "scripts" / source.name
        shutil.copyfile(source, stale)
        self.build()
        with ZipFile(self.zip) as archive:
            self.assertEqual(archive.namelist(), [f"{SKILL}/{name}" for name in FILES])
            self.assertNotIn(stale.read_bytes(), (archive.read(f) for f in archive.namelist()))
        self.assertEqual(stale.read_bytes(), source.read_bytes())

    def test_no_embedded_demonstrations_or_test_inputs(self):
        # Check the published content, launcher and separate protocol checker.
        # A reviewer still verifies the meaning of unmarked prose.
        files = [ROOT / "README.md", ROOT / "tools/start.py"]
        files.extend(sorted((ROOT / "tests").glob("verify_*.py")))
        files.extend(self.source / name for name in FILES)
        markers = re.compile(r"举例|示例|样例|例如|比如|例子|案例|虚构|示范|演示|"
                             r"\b(?:examples?|demos?|scenarios?|fixtures?|roster)\b", re.I)
        for path in files:
            with self.subTest(file=path.name):
                body = path.read_text("utf-8")
                self.assertNotRegex(body, markers)
                self.assertNotRegex(body, r"(?i)\btests[/\\]|\.csv\b|\bverify_\w+\.py\b")
                if path.suffix == ".md":
                    self.assertNotRegex(body, r"(?m)^\s*(?:>|~~~)")
                    if path.name != "README.md":
                        self.assertNotIn("```", body)

    def test_readme_blocks_only_contain_maintenance_commands(self):
        text = (ROOT / "README.md").read_text("utf-8")
        blocks = re.findall(r"(?m)^```sh\n([^\n]+)\n```$", text)
        self.assertEqual(text.count("```"), len(blocks) * 2)
        self.assertCountEqual([shlex.split(line) for line in blocks], [
            ["python", "-B", "tools/start.py"],
            ["python", "-B", "-m", "unittest", "discover", "-s", "tests"],
            ["python", "-B", "tools/package.py"],
        ])

    def test_portable_desktop_flow_from_threshold_to_receipt(self):
        """Simulated events only. No Codex registration, trust or network access."""
        self.build()
        # Windows TEMP may contain an 8.3 alias. Desktop roots use the full physical path.
        base = self.repo.resolve() / "离线 核验"
        with ZipFile(self.zip) as archive:
            archive.extractall(base)
        scripts = base / SKILL / "scripts"
        desktop, relay = scripts / "desktop.py", scripts / "handoff.py"
        root = base / "项目 目录"
        root.mkdir()
        def workflow(*args):
            proc = subprocess.run([sys.executable, "-I", "-B", "-S", scripts / "workflow.py", *args],
                                  cwd=root, capture_output=True, timeout=15)
            self.assertEqual((proc.returncode, proc.stderr), (0, b""))

        task_id, title = uuid.uuid4().hex, uuid.uuid4().hex
        workflow("task", root, task_id, title)
        doc = root / "records" / (task_id + ".md")
        text = doc.read_text("utf-8")
        for key in (task_id, title, "验收", "实验比较", "交接"):
            self.assertIn(key, text)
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
            self.assertNotIn(title.encode(), proc.stdout)
            return json.loads(proc.stdout) if proc.stdout else None

        # The only record also contains a delegated task awaiting a human decision.
        coordinator = scripts / "dispatch.py"
        record = doc.relative_to(root)
        def change(sid, **event):
            digest = hashlib.sha256(doc.read_bytes()).hexdigest()
            return run(coordinator, record, "--expect", digest, event=event, sid=sid)

        change(src, op="plan", id=task_id, goal=uuid.uuid4().hex, inputs=uuid.uuid4().hex,
               check=uuid.uuid4().hex, limits=uuid.uuid4().hex, needs=[], writes=[], limit=1)
        change(src, op="ask", id=task_id, scope="local", question=uuid.uuid4().hex)
        child, worker, thread = (str(uuid.uuid4()) for _ in range(3))
        change(src, op="plan", id=child, goal=uuid.uuid4().hex, inputs=uuid.uuid4().hex,
               check=uuid.uuid4().hex, limits=uuid.uuid4().hex, needs=[], writes=[], limit=1)
        offer = change(src, op="launch", id=child, channel="native")
        identity = dict(id=child, token=offer["token"], worker=worker)
        change(src, op="bind", **identity)
        change(src, op="ack", **identity, proof=uuid.uuid4().hex)
        change(src, op="link", **identity, thread=thread, proof=uuid.uuid4().hex)
        frozen = change(src, op="freeze", target="ticket", proof=uuid.uuid4().hex)
        self.assertTrue(frozen["frozen"])
        def post(**event):
            view = run(coordinator, record, "--worker", child, sid=thread)
            event.update({key: view[key] for key in ("id", "seq", "token", "epoch")})
            return run(coordinator, record, "--post", event=event, sid=thread)["digest"]
        pending = post(op="query", problem=uuid.uuid4().hex, tried=uuid.uuid4().hex,
                       proposal=uuid.uuid4().hex, proof=uuid.uuid4().hex)
        self.assertEqual(frozen["sha256"], hashlib.sha256(doc.read_bytes()).hexdigest())
        setup = run(desktop, "prepare", "--root", root, "--review-create", event=listing)
        self.assertIn(str(base / SKILL / "SKILL.md"), setup["instructions"])
        commands = {k: v[0]["hooks"][0]["command"] for k, v in setup["hooks"].items()}
        common = dict(session_id=src, cwd=str(root), turn_id="original", transcript_path=str(file),
                      permission_mode="default")
        for used in (7900, 7999, 8000):
            info = dict(last_token_usage=dict(total_tokens=used), model_context_window=10000,
                        total_token_usage=dict(total_tokens=900000))
            evt = dict(type="event_msg", timestamp=datetime.now(timezone.utc).isoformat(),
                       payload=dict(type="token_count", info=info))
            start = dict(type="event_msg", payload=dict(type="task_started", turn_id=common["turn_id"]))
            file.write_bytes(json.dumps(start).encode()+b"\n"+json.dumps(evt).encode()+b"\n")
            signal = run(command=commands["PostToolUse"],
                         event=dict(common, hook_event_name="PostToolUse"))
            if used < 8000:
                self.assertIsNone(signal)
        context = signal["hookSpecificOutput"]["additionalContext"]
        for instructions in (setup["instructions"], context):
            self.assertIn("--checkpoint", instructions)
            self.assertNotIn("PROJECT.md", instructions)
        code = re.search(r"--from-hook ([0-9a-f]{32})\b", context)[1]
        booking = run(relay, "reserve", "--checkpoint", doc.relative_to(root), "--from-hook", code)
        self.assertEqual((booking["action"], booking["trigger"], booking["remaining"]),
                         ("create_once", "PostToolUse", 0))
        ticket = booking["ticket"]
        self.assertEqual(run(relay, "pending"), dict(action="pending", stage="reserved",
                                                     ticket_prefix=ticket[:8], expired=False))
        opts = ("--root", root, "--ticket", ticket, "--project-id", project)
        request = run(desktop, "request", *opts)
        self.assertNotIn(code, request["prompt"])
        self.assertIn(str(base / SKILL / "SKILL.md"), request["prompt"])
        self.assertIn(str(relay), request["prompt"])
        event = dict(common, hook_event_name="PermissionRequest",
                     tool_name="mcp__codex_app__create_thread", tool_input=request)
        self.assertIsNone(run(command=commands["PermissionRequest"], event=event))
        evt["timestamp"] = datetime.now(timezone.utc).isoformat()
        with file.open("ab") as out:
            out.write(json.dumps(evt).encode()+b"\n")
        self.assertIsNone(run(command=commands["PermissionRequest"], event=event))
        evt["timestamp"] = datetime.now(timezone.utc).isoformat()
        info["total_token_usage"]["total_tokens"] += used
        with file.open("ab") as out:
            out.write(json.dumps(evt).encode()+b"\n")
        decision = run(command=commands["PermissionRequest"], event=event)
        self.assertEqual(decision["hookSpecificOutput"]["decision"]["behavior"], "allow")
        self.assertIsNone(run(command=commands["PermissionRequest"], event=event))
        self.assertEqual(run(relay, "bind", "--ticket", ticket, "--target", dst)["action"], "bound")
        self.assertEqual(run(relay, "pending")["stage"], "bound")
        accepted = run(relay, "accept", "--ticket", ticket, sid=dst)
        self.assertEqual((accepted["source"], accepted["target"], accepted["sha256"]),
                         (src, dst, booking["sha256"]))
        self.assertEqual(accepted["action"], "accepted")
        self.assertEqual(root / accepted["checkpoint"], doc)
        self.assertEqual(accepted["sha256"], hashlib.sha256(doc.read_bytes()).hexdigest())
        self.assertEqual(accepted["sha256"], frozen["sha256"])
        successor = change(dst, op="take", ticket=ticket, proof=uuid.uuid4().hex)
        self.assertEqual((successor["waiting"], successor["ready"]), ([task_id], []))
        self.assertEqual(successor["recheck"], [child])
        self.assertEqual(run(coordinator, record, "--brief", sid=dst)["inbox"], {child: pending})
        change(dst, op="collect", id=child, digest=pending)
        job = run(coordinator, record, "--job", child, sid=dst)["board"]["jobs"][child]
        change(dst, op="guide", id=child, question_id=job["query"]["question_id"],
               proof=uuid.uuid4().hex, reason=uuid.uuid4().hex)
        resumed = run(coordinator, record, "--worker", child, sid=thread)
        self.assertEqual((resumed["owner"], resumed["epoch"], resumed["token"]), (dst, 1, offer["token"]))
        result = post(op="submit", reply_to=resumed["guidance"]["reply_id"], result=uuid.uuid4().hex,
                      proof=uuid.uuid4().hex, stopped=uuid.uuid4().hex, confirmed=True)
        change(dst, op="collect", id=child, digest=result)
        settled = change(dst, op="accept", id=child, proof=uuid.uuid4().hex, reason=uuid.uuid4().hex)
        self.assertEqual((settled["waiting"], settled["live"]), ([task_id], []))
        self.assertEqual(run(coordinator, record, sid=dst)["board"]["owner"], dst)
        self.assertEqual(list(root.glob("records/*.md")), [doc])
        self.assertFalse((root / "PROJECT.md").exists())
        # The new owner uses the same portable package to seal and verify a local result.
        report = root / "结果.md"
        report.write_text(accepted["sha256"], encoding="utf-8")
        manifest = root / "delivery" / (task_id + ".json")
        workflow("seal", report, manifest)
        copy = root / "回读.md"
        shutil.copyfile(report, copy)
        workflow("verify", copy, manifest)
        result = run(desktop, "receipt", *opts)
        self.assertEqual(run(relay, "pending"), {"action": "clear"})
        self.assertEqual((result["decision"], result["action"], result["matches_template"]),
                         ("allowed", "accepted", True))
        self.assertFalse((root / ".codex").exists() or (root / "AGENTS.md").exists())

    def test_default_and_named_build_are_identical(self):
        self.build()
        artifact = self.zip.read_bytes()
        self.build(SKILL)
        self.assertEqual(self.zip.read_bytes(), artifact)
        self.assertEqual(list(self.zip.parent.iterdir()), [self.zip])

    def test_missing_shared_template_keeps_last_build(self):
        self.build()
        original = self.zip.read_bytes()
        (self.source / "assets/TASK.md").unlink()
        self.build(success=False)
        self.assertEqual(original, self.zip.read_bytes())

    def test_missing_handoff_reference_keeps_last_build(self):
        self.build()
        original = self.zip.read_bytes()
        (self.source / "references/handoff.md").unlink()
        self.build(success=False)
        self.assertEqual(original, self.zip.read_bytes())

    def test_missing_experiment_reference_cannot_ship_a_partial_skill(self):
        (self.source / "references/experiments.md").unlink()
        self.build(success=False)
        self.assertFalse(self.zip.exists())

    def test_project_cache_and_undeclared_inputs_are_excluded(self):
        (self.source / ".pw-handoff").mkdir()
        (self.source / ".pw-handoff/local.sqlite3").write_bytes(b"fake coordination data")
        (self.source / "scripts/debug.log").write_bytes(b"temporary log")
        (self.source / "assets/extra.md").write_bytes(b"draft")
        self.build()
        with ZipFile(self.zip) as archive:
            self.assertEqual(archive.namelist(), [f"{SKILL}/{name}" for name in FILES])
            self.assertEqual(sum(Path(n).name == "SKILL.md" for n in archive.namelist()), 1)

    def test_extra_skill_descriptor_is_excluded_and_preserved(self):
        unrelated = self.source / "other/SKILL.md"
        unrelated.parent.mkdir()
        unrelated.write_bytes(b"unrelated")
        self.build()
        with ZipFile(self.zip) as archive:
            self.assertNotIn(f"{SKILL}/other/SKILL.md", archive.namelist())
        self.assertEqual(unrelated.read_bytes(), b"unrelated")

    def test_matching_filenames_without_marker_are_preserved(self):
        self.zip.parent.mkdir()
        with ZipFile(self.zip, "w") as archive:
            for name in FILES:
                archive.writestr(f"{SKILL}/{name}", b"unrelated")
        original = self.zip.read_bytes()
        self.build(success=False)
        self.assertEqual(original, self.zip.read_bytes())

    def test_unknown_member_list_is_preserved_even_with_a_known_marker(self):
        self.zip.parent.mkdir()
        with ZipFile(self.zip, "w") as archive:
            archive.comment = b"continuum/tools/package.py/v1"
            archive.writestr("unrecognized.txt", b"unrelated")
        original = self.zip.read_bytes()
        self.build(success=False)
        self.assertEqual(original, self.zip.read_bytes())

    def test_invalid_archive_is_preserved(self):
        self.zip.parent.mkdir()
        self.zip.write_bytes(b"unrelated")
        self.build(success=False)
        self.assertEqual(self.zip.read_bytes(), b"unrelated")

    def test_other_packages_are_not_overwritten(self):
        self.zip.parent.mkdir()
        old = self.zip.with_name("other.zip")
        old.write_bytes(b"previous build")
        self.build()
        self.assertEqual(old.read_bytes(), b"previous build")

    def test_unknown_skill_rejected_before_writing(self):
        result = self.build("unknown-workflow", success=False)
        self.assertEqual(result.returncode, 2)
        self.assertFalse(self.zip.parent.exists())


if __name__ == "__main__":
    unittest.main()
