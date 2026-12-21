"""Check a single, opt-in desktop create_thread gate. No actual Codex tools are called."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from copy import deepcopy
from datetime import datetime, timezone
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
import uuid

if __package__:
    from .fixture_paths import shell_workspace
else:
    from fixture_paths import shell_workspace

SCRIPT = Path(__file__).resolve().parents[1] / "skills/continuum/scripts/desktop.py"
spec = importlib.util.spec_from_file_location("desktop", SCRIPT)
desktop = importlib.util.module_from_spec(spec)
spec.loader.exec_module(desktop)
A, B, PROJECT = (str(uuid.uuid4()) for _ in range(3))


class DesktopTests(unittest.TestCase):
    def setUp(self):
        tmp = shell_workspace()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "项目 目录"
        self.root.mkdir()
        self.doc = self.root / "STATE.md"
        self.doc.write_bytes(b"private note must not reach initial prompt")
        self.home = self.root.parent / "local"
        self.path = self.home / f"sessions/2025/02/01/rollout-2025-02-01T12-00-00-{A}.jsonl"
        self.path.parent.mkdir(parents=True)
        self.sample(80)
        self.db = self.root / ".pw-handoff/local.sqlite3"
        env = patch.dict(os.environ, CODEX_HOME=str(self.home), CODEX_THREAD_ID=A)
        env.start()
        self.addCleanup(env.stop)
        self.measurement = desktop.handoff.check(A, 80, str(self.path), turn="turn")
        code = desktop.handoff.record_hook(self.root, A, 80, self.measurement, turn="turn")
        self.relay = desktop.handoff.reserve(self.root, A, "STATE.md", 1, {"threshold": 80}, code)
        self.ticket = self.relay["ticket"]
        self.payload = self.invoke("request", "--ticket", self.ticket)
        self.sample(80)
        self.event = dict(hook_event_name="PermissionRequest", agent_id=None, turn_id="turn",
                          session_id=A, transcript_path=str(self.path), permission_mode="default",
                          cwd=str(self.root), tool_name=desktop.TOOL, tool_input=self.payload)

    def sample(self, percent, *, stamp=None, window=100, turn="turn"):
        start = dict(type="event_msg", payload=dict(type="task_started", turn_id=turn))
        info = {"last_token_usage": {"total_tokens": percent}, "model_context_window": window}
        event = dict(type="event_msg", timestamp=stamp or datetime.now(timezone.utc).isoformat(),
                     payload=dict(type="token_count", info=info))
        self.path.write_text(json.dumps(start)+"\n"+json.dumps(event)+"\n", encoding="utf-8")

    def review(self, **changes):
        return desktop.review(dict(self.event, **changes), self.root, PROJECT, 80)

    def invoke(self, mode, *args, data=b"", cwd=None, code=0):
        cmd = [sys.executable, "-I", "-B", "-S", SCRIPT, mode, "--root", self.root,
               "--project-id", PROJECT, *args]
        res = subprocess.run(cmd, input=data, capture_output=True, cwd=cwd or self.root, timeout=10)
        self.assertEqual((res.returncode, res.stderr), (code, b""))
        return json.loads(res.stdout) if res.stdout else None

    def test_shell_unsafe_windows_temp_has_an_ignored_fallback(self):
        unsafe = self.root / "!sandbox"
        unsafe.mkdir()
        with patch("tempfile.gettempdir", return_value=str(unsafe)), shell_workspace() as folder:
            expected = SCRIPT.parents[3] if os.name == "nt" else unsafe
            self.assertEqual(Path(folder).parent, expected)
            self.assertTrue(Path(folder).name.startswith(".workflow-test-"))
        self.assertFalse(Path(folder).exists())

    def test_url_and_path_resolution_do_not_accept_a_parent_or_backend_id(self):
        url = urlsplit(desktop.workspace_url(self.root))
        self.assertEqual((url.scheme, url.netloc), ("codex", "new"))
        self.assertEqual(parse_qs(url.query), {"path": [str(self.root)]})
        p = dict(hostId="local", projectKind="local", path=str(self.root),
                 projectId=PROJECT, rootPaths=[str(self.root)])
        items = [dict(p, path=str(self.root.parent), projectId=B), dict(p, hostId="ssh")]
        resolve = lambda entries: desktop.resolve_project(self.root, {"projects": entries})
        self.assertEqual(resolve(items)["action"], "open_workspace")
        self.assertEqual(resolve(items+[p])["projectId"], PROJECT)
        with self.assertRaises(ValueError):
            resolve([p, dict(p, projectId=B)])
        with self.assertRaises(ValueError):
            desktop.resolve_project(self.root, {"data": [dict(id=PROJECT)]})
        with self.assertRaises(ValueError):
            resolve([dict(p, rootPaths=[str(self.root.parent)])])
        with self.assertRaises(ValueError):
            resolve([dict(p, rootPaths=[str(self.root), str(self.root.parent)])])

    def test_approved_command_contains_no_business_text(self):
        args = self.payload
        self.assertEqual(args, desktop.fixed_request(self.root, PROJECT, A, self.ticket, self.relay["sha256"]))
        self.assertEqual(self.invoke("request", "--ticket", self.ticket, code=2)["reason"],
                         "request already issued")
        self.assertNotIn("private note", args["prompt"])
        self.assertEqual(args["target"], dict(type="project", projectId=PROJECT, environment={"type":"local"}))
        config = self.invoke("config", "--audit")
        (handler,) = config["hooks"]["PermissionRequest"]
        self.assertEqual(handler["matcher"], "^mcp__codex_app__create_thread$")
        self.assertEqual(set(config["hooks"]), {"PermissionRequest"})
        self.assertFalse((self.root / ".codex").exists())
        self.assertIsNone(self.invoke("review", data=b"{"))
        self.assertIsNone(self.invoke("review", data=b'{"tool_name":1,"tool_name":2}'))
        self.assertIsNone(self.invoke("review", data=b"x"*70000))
        self.assertIsNone(self.invoke("review", data=json.dumps(self.event).encode(), cwd=self.root.parent))
        result = self.invoke("review", "--audit", data=json.dumps(self.event).encode())
        self.assertEqual(result, desktop.DECISION)
        self.assertIsNone(self.invoke("review", "--audit", data=json.dumps(self.event).encode()))
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM desktop_decision").fetchone()[0], 1)
        self.assertNotIn(b"private note", self.db.read_bytes())

    def test_no_decision_for_other_tools_turns_or_projects(self):
        for changes in (dict(hook_event_name="PostToolUse"), dict(tool_name="Bash"),
                        dict(tool_name="mcp__codex_app__delete_thread"),
                        dict(agent_id="sub"), dict(turn_id=None), dict(cwd=str(self.home)),
                        dict(permission_mode="plan")):
            self.assertIsNone(self.review(**changes))
        for changes in (dict(session_id=B), dict(transcript_path=None), dict(tool_input={}),
                        dict(turn_id="other"), dict(permission_mode="unknown"), dict(permission_mode=None),
                        dict(tool_input=dict(self.payload, speed="fast")),
                        dict(tool_input=dict(self.payload, prompt=self.payload["prompt"]+" extra"))):
            with self.assertRaises(ValueError):
                self.review(**changes)
        for scope in ({"projectId":B}, {"environment":{"type":"worktree"}}, {"type":"projectless"}):
            payload = deepcopy(self.payload)
            payload["target"].update(scope)
            with self.assertRaises(ValueError):
                self.review(tool_input=payload)
        self.assertEqual(self.review(), desktop.DECISION)

    def test_measurement_expiry_and_changed_checkpoint(self):
        self.sample(79)
        with self.assertRaises(ValueError):
            self.review()
        self.sample(105)
        with self.assertRaises(ValueError):
            self.review()
        self.sample(82)
        self.doc.write_bytes(b"edited")
        with self.assertRaises(ValueError):
            self.review()
        self.doc.write_bytes(b"private note must not reach initial prompt")
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("UPDATE hook_signal SET issued=1")
            db.commit()
        with self.assertRaises(ValueError):
            self.review()

    def test_live_gate_requires_a_new_sample_after_issuance_in_the_same_window(self):
        self.sample(80, turn="other")
        with self.assertRaisesRegex(ValueError, "no live sample"):
            self.review()
        self.sample(80, stamp=self.measurement["observed_at"])
        with self.assertRaisesRegex(ValueError, "no newer sample"):
            self.review()
        self.sample(80, window=90)
        with self.assertRaisesRegex(ValueError, "window changed"):
            self.review()
        self.sample(80)
        self.assertEqual(self.review(), desktop.DECISION)

    def test_ordinary_sampling_and_previously_bound_tickets_cannot_pass(self):
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("UPDATE hook_signal SET ticket=NULL")
            db.commit()
        with self.assertRaises(ValueError):
            self.review()
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("UPDATE hook_signal SET ticket=?", (self.ticket,))
            db.commit()
        desktop.handoff.update(self.root, A, self.ticket, "bind", B)
        with self.assertRaises(ValueError):
            self.review()

    def test_post_compaction_usage_cannot_approve_an_earlier_request(self):
        with self.path.open("ab") as stream:
            stream.write(b'{"type":"compacted"}\n')
            info = dict(last_token_usage=dict(total_tokens=85), model_context_window=100)
            new = dict(type="event_msg", timestamp=datetime.now(timezone.utc).isoformat(),
                       payload=dict(type="token_count", info=info))
            stream.write(json.dumps(new).encode()+b"\n")
        with self.assertRaisesRegex(ValueError, "context changed"):
            self.review()
        self.assertEqual(desktop.receipt(self.root, PROJECT, self.ticket)["decision"], "unverified")

    def test_concurrent_replays_pass_once(self):
        def call(_):
            try:
                return self.review()
            except sqlite3.Error:
                return None
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(call, range(4)))
        self.assertEqual(results.count(desktop.DECISION), 1)

    def test_only_one_process_can_claim_the_request(self):
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("DROP TABLE desktop_request")
        with self.assertRaisesRegex(ValueError, "no issued request"):
            self.review()
        self.assertFalse(desktop.receipt(self.root, PROJECT, self.ticket)["request_issued"])

        def claim(_):
            try:
                return desktop.request(self.root, PROJECT, A, 80, self.ticket)
            except ValueError as error:
                self.assertEqual(str(error), "request already issued")

        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertCountEqual(list(pool.map(claim, range(4))), [self.payload, None, None, None])
        self.assertEqual(self.review(), desktop.DECISION)

    def test_closed_request_cannot_be_approved_or_reissued(self):
        desktop.handoff.update(self.root, A, self.ticket, "close", confirmed_stopped=True)
        self.assertEqual(desktop.receipt(self.root, PROJECT, self.ticket)["action"], "closed")
        with self.assertRaisesRegex(ValueError, "no unbound ticket"):
            self.review()
        with self.assertRaisesRegex(ValueError, "no unbound ticket"):
            desktop.request(self.root, PROJECT, A, 80, self.ticket)

    def test_stale_and_untrusted_diagnostics_do_not_create_approval_evidence(self):
        # The reading belongs to this request, but the reserved ticket does not.
        self.sample(80, turn="other")
        event = dict(self.event, turn_id="other")
        self.assertIsNone(self.invoke("review", "--audit", data=json.dumps(event).encode()))
        result = self.invoke("receipt", "--ticket", self.ticket)
        self.assertEqual(result["session_audit"]["permission"]["reason"], "wrong turn")
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("UPDATE desktop_audit SET reason=?", (self.payload["prompt"],))
            db.commit()
        result = self.invoke("receipt", "--ticket", self.ticket)
        self.assertEqual(result["session_audit"]["permission"]["reason"], "unverified")
        self.assertEqual(result["decision"], "unverified")
        self.assertNotIn(self.payload["prompt"], str(result))

    def test_proposal_is_opt_in_and_does_not_install_anything(self):
        p = dict(hostId="local", projectKind="local", path=str(self.root),
                 projectId=PROJECT, rootPaths=[str(self.root)])
        listing = json.dumps({"projects": [p]}).encode()
        missing = self.invoke("prepare", "--review-create", data=b'{"projects":[]}')
        self.assertEqual(set(missing), {"action", "url"})
        self.assertNotIn("prompt", missing["url"])
        default = self.invoke("prepare", data=listing)
        self.assertEqual(set(default["hooks"]), {"PostToolUse"})
        self.assertNotIn("instructions", default)
        preview = self.invoke("prepare", "--review-create", "--at", "83", "--audit", data=listing)
        self.assertEqual((preview["projectId"], preview["action"]), (PROJECT, "review_setup"))
        self.assertEqual(set(preview["hooks"]), {"PostToolUse", "PermissionRequest"})
        for entries in preview["hooks"].values():
            self.assertEqual(len(entries), 1)
            command = entries[0]["hooks"][0]["command"]
            for part in ("--at 83", "--audit", str(self.root), "-I -B -S"):
                self.assertIn(part, command)
        self.assertIn("83%", preview["instructions"])
        for part in (str(self.root), PROJECT, "PostToolUse", "create_once", "remaining=0",
                     "--checkpoint", "--from-hook", "list_projects", "wait_threads", "JSON.parse", "create_thread"):
            self.assertIn(part, preview["instructions"])
        self.assertNotIn("private note", preview["instructions"])
        self.assertFalse((self.root / ".codex").exists() or (self.root / "AGENTS.md").exists())
        self.assertEqual(self.invoke("prepare", "--review-create", data=b"{}", code=2)["action"],
                         "blocked")

    def test_receipt_distinguishes_decision_from_acceptance(self):
        def receipt():
            return self.invoke("receipt", "--ticket", self.ticket)
        self.assertEqual(receipt()["decision"], "unverified")
        self.assertEqual(self.review(), desktop.DECISION)
        result = receipt()
        self.assertEqual((result["action"], result["decision"]), ("reserved", "allowed"))
        self.assertTrue(result["matches_template"])
        self.assertEqual(result["request_hash"], desktop.request_hash(self.payload))
        second = self.invoke("request", "--ticket", self.ticket, code=2)
        self.assertEqual(second, {"action": "blocked", "reason": "already reviewed"})
        with self.assertRaises(ValueError):
            desktop.receipt(self.root, B, self.ticket)
        desktop.handoff.update(self.root, A, self.ticket, "bind", B)
        self.assertEqual(receipt()["action"], "bound")
        desktop.handoff.update(self.root, B, self.ticket, "accept")
        self.assertEqual(receipt()["action"], "accepted")
        self.assertNotIn("prompt", result)

    def test_manual_acceptance_does_not_prove_automated_review(self):
        desktop.handoff.update(self.root, A, self.ticket, "bind", B)
        desktop.handoff.update(self.root, B, self.ticket, "accept")
        info = desktop.receipt(self.root, PROJECT, self.ticket)
        self.assertEqual((info["action"], info["decision"]), ("accepted", "unverified"))
        self.assertNotIn("matches_template", info)

    def test_audit_preserves_normal_review_after_wrong_payload(self):
        event = dict(self.event, tool_input=dict(self.payload, model="other"))
        args = ("review", "--audit")
        self.assertIsNone(self.invoke(*args, data=json.dumps(event).encode()))
        receipt = self.invoke("receipt", "--ticket", self.ticket)
        self.assertTrue(receipt["request_issued"])
        self.assertEqual(receipt["decision"], "unverified")
        self.assertEqual(receipt["session_audit"]["permission"]["reason"], "not the fixed request")
        with closing(sqlite3.connect(self.db)) as db:
            record = db.execute("SELECT events,status,reason FROM desktop_audit").fetchone()
            self.assertEqual(record, (1, "deferred", "not the fixed request"))
        self.assertEqual(self.invoke(*args, data=json.dumps(self.event).encode()), desktop.DECISION)
        self.assertIsNone(self.invoke(*args, data=json.dumps(self.event).encode()))
        self.assertEqual(desktop.receipt(self.root, PROJECT, self.ticket)["decision"], "allowed")

    def test_additional_chains_stale_samples_and_compaction_are_not_approved(self):
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("UPDATE relay SET remaining=1")
            db.commit()
            with self.assertRaises(ValueError):
                self.review()
            db.execute("UPDATE relay SET remaining=0")
            db.commit()
        self.sample(80)
        with self.path.open("ab") as out:
            out.write(b'{"type":"compacted"}\n')
        with self.assertRaises(ValueError):
            self.review()
        self.sample(80, stamp="2000-01-01T00:00:00+00:00")
        with self.assertRaises(ValueError):
            self.review()
        self.sample(80)
        self.assertEqual(self.review(), desktop.DECISION)

    def test_isolated_recipient_can_accept_only_once(self):
        desktop.handoff.update(self.root, A, self.ticket, "bind", B)
        for expected in ("accepted", "already_accepted"):
            run = subprocess.run(
                [sys.executable, "-I", "-B", "-S", SCRIPT.with_name("handoff.py"),
                 "accept", "--root", self.root, "--ticket", self.ticket, "--wait", "1"],
                capture_output=True, cwd=self.root, timeout=10,
                env=dict(os.environ, CODEX_THREAD_ID=B))
            self.assertEqual((run.returncode, run.stderr), (0, b""))
            self.assertEqual(json.loads(run.stdout)["action"], expected)


if __name__ == "__main__":
    unittest.main()
