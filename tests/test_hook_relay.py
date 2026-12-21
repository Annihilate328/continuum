"""Offline contract for project hooks. It never starts Codex or touches a real chat."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
import unittest

if __package__:
    from .fixture_paths import shell_workspace
else:
    from fixture_paths import shell_workspace

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/continuum/scripts"
HOOK, RELAY = SCRIPTS / "context_hook.py", SCRIPTS / "handoff.py"
A = "00000000-0000-7000-8000-000000000011"
B = "00000000-0000-7000-8000-000000000022"


class EventRelayTests(unittest.TestCase):
    def setUp(self):
        temp = shell_workspace()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.project = self.root / "项目 目录"
        self.project.mkdir()
        self.checkpoint = self.project / "PROJECT.md"
        self.checkpoint.write_bytes(b"ready")
        self.db = self.project / ".pw-handoff/local.sqlite3"
        self.home = self.root / "fake-home"
        self.transcript = self.home / f"sessions/2025/02/01/rollout-2025-02-01T12-00-00-{A}.jsonl"
        self.transcript.parent.mkdir(parents=True)
        self.event = dict(hook_event_name="PostToolUse", session_id=A, cwd=str(self.project), turn_id="one",
                          transcript_path=str(self.transcript), tool_input={"x": "NEVER_PRINT"},
                          tool_response="NEVER_PRINT")
        self.write_sample(8000)

    def write_sample(self, used, turn="one", window=10000):
        info = {"last_token_usage": {"total_tokens": used}, "model_context_window": window,
                "total_token_usage": {"total_tokens": 12345678}}
        entry = dict(type="event_msg", timestamp=datetime.now(timezone.utc).isoformat(),
                     payload=dict(type="token_count", info=info))
        start = dict(type="event_msg", payload=dict(type="task_started", turn_id=turn))
        self.transcript.write_text(json.dumps(start) + "\n" + json.dumps(entry) + "\n", encoding="utf-8")

    def invoke(self, *args, evt=None, sid=A, cwd=None, command=None, fail=False):
        args = command or [sys.executable, "-B", *args]
        run = subprocess.run(args, env=dict(os.environ, CODEX_HOME=str(self.home), CODEX_THREAD_ID=sid),
                             cwd=cwd or self.project, input=json.dumps(evt).encode(),
                             capture_output=True, timeout=12)
        self.assertEqual(run.returncode != 0, fail, (run.returncode, run.stderr[:180]))
        self.assertNotIn(b"NEVER_PRINT", run.stdout + run.stderr)
        return json.loads(run.stdout) if run.stdout else None

    def hook(self, *options, cwd=None, **changes):
        return self.invoke("-I", "-S", HOOK, "--project", self.project, *options,
                           evt=dict(self.event, **changes), cwd=cwd)

    def code(self, response):
        details = response["hookSpecificOutput"]
        self.assertEqual(details["hookEventName"], "PostToolUse")
        code = re.search(r"--from-hook ([a-f0-9]{32})\b", details["additionalContext"])[1]
        self.assertNotIn(code, response["systemMessage"])
        return code

    def reserve(self, code, *options, **kwargs):
        return self.invoke(RELAY, "reserve", "--checkpoint", self.checkpoint.name,
                           "--from-hook", code, *options, **kwargs)

    def test_generated_command_acknowledges_after_transcript_is_gone(self):
        obj = self.invoke("-I", "-S", HOOK, "--project", self.project, "--print-config",
                          "--at", "3", "--audit")
        self.assertFalse(self.db.exists())
        self.assertEqual(list(obj["hooks"]), ["PostToolUse"])
        command = obj["hooks"]["PostToolUse"][0]["hooks"][0]["command"]
        self.write_sample(300)
        result = self.invoke(evt=self.event, command=command if os.name == "nt" else shlex.split(command))
        code = self.code(result)
        self.assertNotIn(code.encode(), self.db.read_bytes())
        self.assertNotIn(b"NEVER_PRINT", self.db.read_bytes())
        self.transcript.unlink()
        saved = self.reserve(code, "--at", "3")
        self.assertEqual((saved["action"], saved["trigger"], saved["used"]),
                         ("create_once", "PostToolUse", 300))
        self.assertEqual(self.reserve(code, "--at", "3")["action"], "duplicate")
        ticket = saved["ticket"]
        self.invoke(RELAY, "bind", "--ticket", ticket, "--target", B)
        self.assertEqual(self.invoke(RELAY, "accept", "--ticket", ticket, sid=B)["action"], "accepted")
        self.write_sample(9800)
        self.assertIsNone(self.hook())
        other = self.transcript.with_name(self.transcript.name.replace(A, B))
        self.transcript.rename(other)
        self.assertIsNone(self.hook(session_id=B, transcript_path=str(other)))

    def test_event_scope_and_threshold_do_not_create_a_ledger(self):
        for changes in (dict(agent_id=A), dict(agent_type="sub"), dict(turn_id=None),
                        dict(permission_mode="plan"), dict(cwd=str(self.root)), dict(hook_event_name="Stop"),
                        dict(session_id=B), dict(transcript_path="relative"),
                        dict(transcript_path=None), dict(session_id="..")):
            self.assertIsNone(self.hook(**changes))
        self.assertIsNone(self.hook(cwd=self.root))
        self.write_sample(7999)
        self.assertIsNone(self.hook())
        self.assertFalse(self.db.exists())

    def test_new_turn_replaces_unspent_signal_and_invalid_reading_removes_it(self):
        first = self.code(self.hook())
        self.assertIsNone(self.hook())
        self.assertIsNone(self.hook("--audit", turn_id="two"))
        self.assertEqual(self.invoke(RELAY, "health")["stage"], "turn")
        self.assertEqual(self.reserve(first, fail=True)["action"], "blocked")
        self.write_sample(8100, turn="two")
        second = self.code(self.hook(turn_id="two"))
        self.assertNotEqual(first, second)
        self.assertEqual(self.reserve(first, fail=True)["action"], "blocked")
        self.write_sample(10001, turn="two")
        self.assertIsNone(self.hook(turn_id="two"))
        self.assertEqual(self.reserve(second, fail=True)["action"], "blocked")

    def test_tool_batch_before_count_revokes_old_signal_without_resampling(self):
        code = self.code(self.hook("--audit"))
        with self.transcript.open("ab") as stream:
            for payload in (dict(type="task_complete"), dict(type="task_started", turn_id="two")):
                stream.write(json.dumps(dict(type="event_msg", payload=payload)).encode() + b"\n")
        for _ in range(2):
            self.assertIsNone(self.hook("--audit", turn_id="two"))
            self.assertEqual(self.invoke(RELAY, "health")["stage"], "awaiting_count")
        self.assertEqual(self.reserve(code, fail=True)["action"], "blocked")
        self.write_sample(8200, turn="two")
        self.assertNotEqual(self.code(self.hook("--audit", turn_id="two")), code)

    def test_readonly_health_distinguishes_missing_audit_and_failed_stage(self):
        self.assertEqual(self.invoke(RELAY, "health"), {"action": "unverified"})
        self.assertFalse(self.db.exists())
        self.assertIsNone(self.hook("--audit", turn_id=None))
        self.assertEqual(self.invoke(RELAY, "health")["stage"], "event")
        self.transcript.write_bytes(b"not JSON")
        self.assertIsNone(self.hook("--audit"))
        before = self.db.read_bytes()
        health = self.invoke(RELAY, "health")
        self.assertEqual((health["events"], health["stage"]), (2, "snapshot"))
        self.assertEqual(self.invoke(RELAY, "health", sid=B), {"action": "unverified"})
        self.assertEqual(self.db.read_bytes(), before)
        self.transcript.unlink()
        self.assertIsNone(self.hook("--audit"))
        self.assertEqual(self.invoke(RELAY, "health")["stage"], "path")

    def test_compaction_replaces_an_unspent_code_even_without_an_intervening_hook(self):
        first = self.code(self.hook())

        def append(used):
            info = dict(last_token_usage=dict(total_tokens=used), model_context_window=10000)
            entry = dict(type="event_msg", timestamp=datetime.now(timezone.utc).isoformat(),
                         payload=dict(type="token_count", info=info))
            with self.transcript.open("ab") as stream:
                stream.write(json.dumps(entry).encode()+b"\n")

        with self.transcript.open("ab") as stream:
            stream.write(b'{"type":"compacted"}\n')
        append(150)
        append(8200)
        second = self.code(self.hook())
        self.assertNotEqual(first, second)
        self.assertEqual(self.reserve(first, fail=True)["action"], "blocked")
        append(8300)
        self.assertIsNone(self.hook())
        self.assertEqual(self.reserve(second)["action"], "create_once")

    def test_new_window_replaces_unspent_code_without_changing_turn(self):
        first = self.code(self.hook())
        self.write_sample(9000, window=11000)
        second = self.code(self.hook())
        self.assertEqual(self.reserve(first, fail=True)["action"], "blocked")
        self.assertEqual(self.reserve(second)["window"], 11000)

    def test_wrong_code_session_project_and_threshold(self):
        code = self.code(self.hook())
        for attempt in (self.reserve("0"*32, fail=True), self.reserve(code, sid=B, fail=True),
                        self.reserve(code, "--at", "85", fail=True)):
            self.assertEqual(attempt["action"], "blocked")
        copy = self.root / "copy"
        shutil.copytree(self.project, copy)
        self.assertEqual(self.reserve(code, cwd=copy, fail=True)["action"], "blocked")
        self.assertEqual(self.reserve(code, "--root", self.project, cwd=copy, fail=True)["action"], "blocked")
        self.assertEqual(self.reserve(code)["action"], "create_once")

    def test_expired_or_retracted_signals_never_fall_back_to_active_check(self):
        code = self.code(self.hook("--audit"))
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("UPDATE hook_signal SET issued=0")
            db.commit()
        self.assertEqual(self.reserve(code, fail=True)["action"], "blocked")
        self.write_sample(7999)
        self.assertIsNone(self.hook("--audit"))
        self.write_sample(9900)
        self.assertEqual(self.reserve(code, fail=True)["action"], "blocked")
        new = self.code(self.hook("--audit"))
        self.transcript.write_bytes(b'{"type": "compacted"}\n')
        self.assertIsNone(self.hook("--audit"))
        self.assertEqual(self.reserve(new, fail=True)["action"], "blocked")
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute("SELECT events,status FROM hook_health").fetchall(),
                             [(4, "unavailable")])

    def test_concurrent_events_and_reservations_yield_one_relay(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: self.hook("--audit"), range(4)))
            result, = [r for r in results if r]
            code = self.code(result)
            replies = list(pool.map(lambda _: self.reserve(code), range(4)))
        self.assertCountEqual([r["action"] for r in replies], ["create_once"] + ["duplicate"] * 3)
        self.assertEqual(len({r["ticket"] for r in replies}), 1)

    def test_binding_and_acceptance_must_run_in_the_intended_project(self):
        ticket = self.reserve(self.code(self.hook()))["ticket"]
        for command, sid, options in (("bind", A, ("--target", B)), ("accept", B, ())):
            args = (RELAY, command, "--root", self.project, "--ticket", ticket, *options)
            before = self.db.read_bytes()
            self.assertEqual(self.invoke(*args, cwd=self.root, sid=sid, fail=True)["action"], "blocked")
            self.assertEqual(self.db.read_bytes(), before)
            result = self.invoke(*args, sid=sid)
            self.assertEqual(result["action"], "bound" if command == "bind" else "accepted")

    def test_invalid_config_never_writes(self):
        for args in (["--audit"], ["--at", "3"], ["--project", self.project, "--at", "0"],
                     ["--project", self.project, "--at", "101"], ["--project", self.root.anchor]):
            self.assertIsNone(self.invoke(HOOK, "--print-config", *args, fail=True))
        self.assertFalse(self.db.exists())


if __name__ == "__main__":
    unittest.main()
