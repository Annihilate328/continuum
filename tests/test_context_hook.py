"""Run a copy of the hook with synthetic events, a fake meter and a private temp cache."""

import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "skills/personal-workflow/scripts/context_hook.py"
FAKE = """
from datetime import datetime, timezone
import os

def sample(session, path):
    if session != os.environ["EXPECTED"] or path != os.environ["TRANSCRIPT"]:
        raise AssertionError("wrong sample")
    percent = float(os.environ["SAMPLE"])
    now = datetime.now(timezone.utc).isoformat()
    stamp = "2000-01-01T00:00:00Z" if session == "stale" else now
    return dict(used=percent * 100, window=10000, percent=percent, observed_at=stamp)
"""


class HookTests(unittest.TestCase):
    def setUp(self):
        # Windows app sandboxes may use a !sandbox temp path, unsafe in cmd.exe.
        tmp = tempfile.TemporaryDirectory(prefix="hook test ", dir=SCRIPT.parents[3])
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.script = self.root / SCRIPT.name
        shutil.copyfile(SCRIPT, self.script)
        (self.root / "context_meter.py").write_text(FAKE, "utf-8")
        self.cache = self.root / "cache"
        self.cache.mkdir()
        self.project = self.root / "project"
        self.project.mkdir()
        self.transcript = str(self.root / "fake.jsonl")

    def invoke(self, data, *args, percent=None, session="test", command=None):
        env = dict(os.environ, TMPDIR=str(self.cache), TMP=str(self.cache), TEMP=str(self.cache),
                   SAMPLE=str(percent), EXPECTED=session, TRANSCRIPT=self.transcript)
        command = command or [sys.executable, "-I", "-B", "-S", str(self.script), *args]
        proc = subprocess.run(command,
                              cwd=self.project, env=env, input=data, capture_output=True, timeout=5)
        self.assertEqual((proc.returncode, proc.stderr), (0, b""))
        self.assertEqual(list(self.project.iterdir()), [])
        return json.loads(proc.stdout) if proc.stdout else None

    def event(self, percent=None, name="PostToolUse", session="test", **changes):
        event = dict(hook_event_name=name, session_id=session, transcript_path=self.transcript,
                     cwd=str(self.project), prompt="do not echo")
        event.update(changes)
        return self.invoke(json.dumps(event).encode(), percent=percent, session=session)

    def assert_notice(self, result, name):
        self.assertEqual(set(result), {"systemMessage", "hookSpecificOutput"})
        detail = result["hookSpecificOutput"]
        self.assertEqual(set(detail), {"hookEventName", "additionalContext"})
        self.assertEqual(detail["hookEventName"], name)
        self.assertTrue(detail["additionalContext"] and result["systemMessage"])
        self.assertNotIn("do not echo", str(result))
        return detail["additionalContext"]

    def test_thresholds_escalate_across_events_and_suppress_repeats(self):
        self.assertIsNone(self.event(74.999))
        warning = self.assert_notice(self.event(75), "PostToolUse")
        self.assertIn("75%", warning)
        self.assertIsNone(self.event(79.999, "UserPromptSubmit"))
        alert = self.assert_notice(self.event(80, "UserPromptSubmit"), "UserPromptSubmit")
        self.assertIn("80%", alert)
        self.assertIn("授权", alert)
        self.assertIsNone(self.event(90))
        self.assertIsNone(self.event(79, session="other", agent_id="subagent"))
        self.assert_notice(self.event(81, session="other"), "PostToolUse")
        self.assertIsNone(self.event(75, session="other"))

    def test_cooldown_and_untrusted_identifiers(self):
        session = "../../sensitive"
        result = self.event(85, session=session)
        self.assert_notice(result, "PostToolUse")
        self.assertNotIn("sensitive", str(result))
        marker, = self.cache.iterdir()
        self.assertEqual(marker.read_bytes(), b"")
        self.assertNotIn("sensitive", marker.name)
        os.utime(marker, (1000000000, 1000000000))
        self.assert_notice(self.event(85, session=session), "PostToolUse")

    def test_no_signal_no_action(self):
        for payload in (b"{", b"[]", b"null", b"{}", b"\xff"):
            self.assertIsNone(self.invoke(payload))
        for value in (None, "nan", "inf"):
            self.assertIsNone(self.event(value))
        self.assertIsNone(self.event(95, "Stop"))
        self.assertIsNone(self.event(95, transcript_path=""))
        self.assertIsNone(self.event(95, transcript_path="relative.jsonl"))
        self.assertIsNone(self.event(95, session=""))
        self.assertIsNone(self.event(95, session="stale"))
        self.assertEqual(list(self.cache.iterdir()), [])

    def test_compaction_without_a_sample(self):
        self.assertIsNone(self.event(name="PreCompact", trigger="manual"))
        self.assertIsNone(self.event(name="SessionStart", source="startup"))
        self.assertIsNone(self.event(name="PreCompact", trigger="auto", agent_id="agent"))
        before = self.event(name="PreCompact", trigger="auto")
        self.assertEqual(set(before), {"systemMessage"})
        self.assertNotIn("%", str(before))
        after = self.event(name="SessionStart", source="compact")
        self.assertNotIn("%", self.assert_notice(after, "SessionStart"))
        self.assertIsNone(self.event(name="SessionStart", source="compact"))

    def test_config_is_only_printed(self):
        config = self.invoke(b"", "--print-config")
        self.assertEqual(set(config["hooks"]), {"UserPromptSubmit", "PostToolUse",
                                               "PreCompact", "SessionStart"})
        for group, in config["hooks"].values():
            hook, = group["hooks"]
            self.assertEqual(hook["type"], "command")
            self.assertIn(sys.executable, hook["command"])
            self.assertIn(str(self.script.resolve()), hook["command"])
            self.assertIn("-B", hook["command"])
        self.assertEqual(list(self.cache.iterdir()), [])
        self.assertFalse(list(self.root.rglob("hooks.json")))
        command = config["hooks"]["PreCompact"][0]["hooks"][0]["command"]
        event = b'{"hook_event_name":"PreCompact","trigger":"auto","session_id":"test"}'
        result = self.invoke(event, command=command if os.name == "nt" else shlex.split(command))
        self.assertEqual(set(result), {"systemMessage"})

    @unittest.skipUnless(os.name == "nt", "Windows shell")
    def test_config_rejects_unsafe_windows_path(self):
        unsafe = self.root / "fake%USER%.py"
        shutil.copyfile(self.script, unsafe)
        proc = subprocess.run([sys.executable, "-B", str(unsafe), "--print-config"],
                              cwd=self.project, capture_output=True, timeout=5)
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, b"")


if __name__ == "__main__":
    unittest.main()
