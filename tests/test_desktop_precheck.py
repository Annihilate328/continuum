"""Offline checks for the optional desktop preflight. No real project or Codex process."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import json
import sqlite3
import unittest
from uuid import uuid4

if __package__:
    from . import test_desktop as fixtures
else:
    import test_desktop as fixtures


desktop = fixtures.desktop
A, B, PROJECT = fixtures.A, fixtures.B, fixtures.PROJECT


@contextmanager
def issued():
    # Use the existing synthetic session and actual fixed-request CLI, not its TestCase methods.
    case = fixtures.DesktopTests()
    try:
        case.setUp()
        case.pre = dict(case.event, hook_event_name="PreToolUse", tool_use_id=uuid4().hex)
        yield case
    finally:
        case.doCleanups()


def invoke(case, **changes):
    return case.invoke("precheck", "--at", "80", "--audit",
                       data=json.dumps(dict(case.pre, **changes)).encode())


def receipt(case):
    return desktop.receipt(case.root, PROJECT, case.ticket)


class DesktopPrecheckTests(unittest.TestCase):
    def assertDenied(self, response):
        self.assertIsInstance(response, dict)
        self.assertEqual(set(response), {"hookSpecificOutput"})
        output = response["hookSpecificOutput"]
        self.assertEqual(output["hookEventName"], "PreToolUse")
        self.assertEqual(output["permissionDecision"], "deny")
        self.assertLessEqual(set(output), {"hookEventName", "permissionDecision", "permissionDecisionReason"})

    def assertNoDecision(self, case):
        status = receipt(case)
        self.assertTrue(status["request_issued"])
        self.assertEqual(status["decision"], "unverified")
        self.assertNotIn("matches_template", status)
        with closing(sqlite3.connect(case.db)) as db:
            if desktop.has_table(db, "desktop_decision"):
                self.assertEqual(db.execute("SELECT COUNT(*) FROM desktop_decision").fetchone()[0], 0)

    def test_prepare_is_opt_in_and_never_installs(self):
        with issued() as c:
            project = dict(hostId="local", projectKind="local", path=str(c.root),
                           projectId=PROJECT, rootPaths=[str(c.root)])
            data = json.dumps(dict(projects=[project])).encode()
            args = ("prepare", "--review-create", "--at", "80", "--audit")
            self.assertEqual(c.invoke("prepare", "--guard-create", data=data, code=2)["action"], "blocked")
            review = c.invoke(*args, data=data)
            guarded = c.invoke(*args, "--guard-create", data=data)
            self.assertEqual(set(review["hooks"]), {"PostToolUse", "PermissionRequest"})
            self.assertEqual(set(guarded["hooks"]), set(review["hooks"]) | {"PreToolUse"})
            for name, config in review["hooks"].items():
                self.assertEqual(config, guarded["hooks"][name])
            entry, = guarded["hooks"]["PreToolUse"]
            self.assertEqual(entry["matcher"], "^mcp__codex_app__create_thread$")
            hook, = entry["hooks"]
            self.assertEqual(hook["type"], "command")
            self.assertFalse(hook.get("async"))
            for token in ("precheck", "--at 80", "--audit", "-I -B -S", PROJECT, str(c.root)):
                self.assertIn(token, hook["command"])
            self.assertFalse((c.root / ".codex").exists() or (c.root / "AGENTS.md").exists())

    def test_pass_records_evidence_without_host_approval(self):
        for mode in ("default", "acceptEdits", "dontAsk", "bypassPermissions"):
            with self.subTest(mode=mode), issued() as c:
                observed = datetime.now(timezone.utc).isoformat()
                c.sample(83, stamp=observed)
                self.assertIsNone(invoke(c, permission_mode=mode))
                status = c.invoke("receipt", "--ticket", c.ticket)
                record = status["precheck"]
                self.assertTrue(record["matches_template"])
                self.assertEqual(record["request_hash"], desktop.request_hash(c.payload))
                self.assertEqual((record["used"], record["window"], record["observed_at"]), (83, 100, observed))
                self.assertTrue(record["checked"])
                self.assertEqual(record["call_hash"], sha256(c.pre["tool_use_id"].encode()).hexdigest())
                self.assertNotIn(c.pre["tool_use_id"], json.dumps(record))
                if mode in ("bypassPermissions", "dontAsk"):
                    event = dict(c.event, permission_mode=mode)
                    self.assertIsNone(c.invoke("review", "--audit", data=json.dumps(event).encode()))
                self.assertNotIn(c.ticket, json.dumps(record))
                self.assertNotIn(c.payload["prompt"], str(record))
                self.assertNoDecision(c)

    def test_permission_request_is_independent(self):
        with issued() as c:
            self.assertEqual(c.invoke("review", "--audit", data=json.dumps(c.event).encode()), desktop.DECISION)
            self.assertDenied(invoke(c))
            status = receipt(c)
            self.assertNotIn("precheck", status)
            self.assertEqual(status["decision"], "allowed")
        with issued() as c:
            self.assertIsNone(invoke(c))
            self.assertNoDecision(c)
            self.assertEqual(c.invoke("review", "--audit", data=json.dumps(c.event).encode()), desktop.DECISION)
            status = receipt(c)
            self.assertEqual(status["decision"], "allowed")
            self.assertEqual(status["request_hash"], status["precheck"]["request_hash"])

    def test_concurrent_claims_and_replays_allow_one_silent_pass(self):
        with issued() as c:
            ids = [c.pre["tool_use_id"]] * 2 + [uuid4().hex, uuid4().hex]
            with ThreadPoolExecutor(max_workers=4) as pool:
                results = list(pool.map(lambda key: invoke(c, tool_use_id=key), ids))
            self.assertEqual(results.count(None), 1)
            winner = ids[results.index(None)]
            self.assertEqual(receipt(c)["precheck"]["call_hash"], sha256(winner.encode()).hexdigest())
            for response in results:
                if response is not None:
                    self.assertDenied(response)
            original = receipt(c)["precheck"]
            self.assertDenied(invoke(c, tool_use_id=uuid4().hex))
            self.assertEqual(receipt(c)["precheck"], original)
            self.assertGreaterEqual(receipt(c)["precheck_rejections"]["events"], 1)
            self.assertNoDecision(c)

    def test_changed_template_checkpoint_and_bound_ticket(self):
        with issued() as c:
            for edit in (dict(model="extra"), dict(title="changed"), dict(prompt=c.payload["prompt"] + " "),
                         dict(target=dict(c.payload["target"], projectId=B))):
                with self.subTest(fields=list(edit)):
                    self.assertDenied(invoke(c, tool_input=dict(c.payload, **edit)))
            saved = c.doc.read_bytes()
            c.doc.write_bytes(saved + b"!")
            self.assertDenied(invoke(c))
            c.doc.write_bytes(saved)
            desktop.handoff.update(c.root, A, c.ticket, "bind", B)
            self.assertDenied(invoke(c))
            self.assertNotIn("precheck", receipt(c))
            self.assertNoDecision(c)

    def test_scope_missing_call_id_and_unsupported_modes(self):
        with issued() as c:
            for edit in (dict(permission_mode="plan"), dict(permission_mode="unknown"),
                         dict(tool_use_id=None), dict(tool_use_id=""), dict(tool_use_id=123),
                         dict(agent_id=B), dict(session_id=B), dict(turn_id="another"),
                         dict(cwd=str(c.home)), dict(hook_event_name="PermissionRequest")):
                with self.subTest(fields=list(edit)):
                    self.assertDenied(invoke(c, **edit))
            self.assertNotIn("precheck", receipt(c))
            self.assertNoDecision(c)

    def test_live_reading_must_be_new_high_and_in_the_same_window(self):
        with issued() as c:
            for used, changes in ((79, {}), (81, dict(stamp=c.measurement["observed_at"])),
                                  (84, dict(window=95)), (84, dict(turn="different")),
                                  (88, dict(stamp="2000-01-01T00:00:00+00:00"))):
                with self.subTest(used=used, fields=list(changes)):
                    c.sample(used, **changes)
                    self.assertDenied(invoke(c))
            c.sample(80)
            with c.path.open("ab") as stream:
                stream.write(b'{"type":"compacted"}\n')
            self.assertDenied(invoke(c))
            c.sample(80)
            with closing(sqlite3.connect(c.db)) as db, db:
                db.execute("UPDATE hook_signal SET issued=1")
            self.assertDenied(invoke(c))
            self.assertNotIn("precheck", receipt(c))
            self.assertNoDecision(c)

    def test_malformed_input_never_falls_through_or_leaks_payload(self):
        with issued() as c:
            payload = json.dumps(c.pre).encode()
            for data in (b"{", b"\xff", b'{"tool_name":null,' + payload[1:], b"x" * 70000):
                with self.subTest(length=len(data)):
                    result = c.invoke("precheck", "--audit", data=data)
                    self.assertDenied(result)
                    self.assertNotIn(c.ticket, str(result))
                    self.assertNotIn(str(c.root), str(result))
            self.assertNotIn("precheck", receipt(c))
            self.assertNoDecision(c)


if __name__ == "__main__":
    unittest.main()
