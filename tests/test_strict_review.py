"""Exercise strict desktop review in isolated CLI processes with synthetic events."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
import json
import sqlite3
import unittest
from uuid import uuid4

if __package__:
    from .test_desktop_precheck import A, B, PROJECT, desktop, issued, receipt
else:
    from test_desktop_precheck import A, B, PROJECT, desktop, issued, receipt


STRICT = "--strict-review"


def invoke(case, mode="review", **changes):
    event = case.pre if mode == "precheck" else case.event
    return case.invoke(mode, STRICT, "--audit", data=json.dumps(dict(event, **changes)).encode())


class StrictReviewTests(unittest.TestCase):
    def assertReview(self, response, behavior):
        self.assertEqual(set(response), {"hookSpecificOutput"})
        output = response["hookSpecificOutput"]
        self.assertEqual(set(output), {"hookEventName", "decision"})
        self.assertEqual(output["hookEventName"], "PermissionRequest")
        decision = output["decision"]
        self.assertEqual(decision["behavior"], behavior)
        self.assertLessEqual(set(decision), {"behavior", "message"})

    def test_strict_is_opt_in_for_review_and_optional_precheck_only(self):
        with issued() as c:
            project = dict(hostId="local", projectKind="local", path=str(c.root),
                           projectId=PROJECT, rootPaths=[str(c.root)])
            data = json.dumps(dict(projects=[project])).encode()
            for mode in ("prepare", "request", "receipt"):
                self.assertEqual(c.invoke(mode, STRICT, data=data, code=2)["action"], "blocked")
            args = ("prepare", "--review-create", "--audit")
            normal = c.invoke(*args, "--guard-create", data=data)["hooks"]
            strict = c.invoke(*args, STRICT, "--guard-create", data=data)["hooks"]
            review = c.invoke(*args, STRICT, data=data)["hooks"]
            self.assertEqual(set(review), {"PostToolUse", "PermissionRequest"})
            self.assertEqual(strict["PostToolUse"], normal["PostToolUse"])
            self.assertEqual(strict["PermissionRequest"], review["PermissionRequest"])
            self.assertEqual(c.invoke("config", STRICT, "--audit")["hooks"],
                             {"PermissionRequest": review["PermissionRequest"]})
            for name in ("PermissionRequest", "PreToolUse"):
                entry, = strict[name]
                self.assertEqual(entry["matcher"], "^mcp__codex_app__create_thread$")
                handler, = entry["hooks"]
                self.assertFalse(handler.get("async"))
                self.assertIn(STRICT, handler["command"].split())
                self.assertNotIn(STRICT, normal[name][0]["hooks"][0]["command"])
            self.assertFalse((c.root / ".codex").exists())

    def test_strict_denies_malformed_input_and_bad_cli_scope(self):
        with issued() as c:
            data = json.dumps(c.event).encode()
            for raw in (b"{", b"\xff", b"[]", b"null", b'{"turn_id":"x",' + data[1:],
                        data + b" " * desktop.MAX_INPUT):
                with self.subTest(size=len(raw)):
                    self.assertReview(c.invoke("review", STRICT, data=raw), "deny")
                    self.assertIsNone(c.invoke("review", data=raw))
            self.assertReview(c.invoke("review", STRICT, data=data, cwd=c.home), "deny")
            self.assertReview(c.invoke("review", STRICT, "--at", "0", data=data), "deny")
            self.assertEqual(receipt(c)["decision"], "unverified")
            self.assertNotIn("permission", receipt(c)["session_audit"])

    def test_strict_denies_unrelated_events_and_untrusted_identity(self):
        with issued() as c:
            for change in (dict(hook_event_name="PreToolUse"), dict(tool_name="Bash"),
                           dict(agent_id=B), dict(agent_type="worker"), dict(session_id=B),
                           dict(turn_id="other"), dict(cwd=str(c.home)), dict(transcript_path=None),
                           dict(permission_mode="plan"), dict(permission_mode=None), dict(tool_input=[])):
                with self.subTest(fields=list(change)):
                    self.assertReview(invoke(c, **change), "deny")
            self.assertEqual(receipt(c)["decision"], "unverified")

    def test_changed_template_and_ordinary_deferral(self):
        with issued() as c:
            for edit in (dict(target=dict(c.payload["target"], projectId=B)),
                         dict(target=dict(c.payload["target"], environment={"type": "worktree"})),
                         dict(title="changed"), dict(prompt=c.payload["prompt"] + " "), dict(model="extra")):
                with self.subTest(fields=list(edit)):
                    self.assertReview(invoke(c, tool_input=dict(c.payload, **edit)), "deny")
            status = receipt(c)
            self.assertEqual(status["decision"], "unverified")
            self.assertEqual(status["session_audit"]["permission"]["last"], "denied")
            self.assertEqual(status["session_audit"]["permission"]["reason"], "not the fixed request")
            bad = dict(c.event, tool_input=dict(c.payload, model="extra"))
            self.assertIsNone(c.invoke("review", "--audit", data=json.dumps(bad).encode()))
            self.assertEqual(receipt(c)["session_audit"]["permission"]["last"], "deferred")
            self.assertReview(invoke(c), "allow")

    def test_concurrent_processes_grant_once_and_deny_replay(self):
        with issued() as c:
            with ThreadPoolExecutor(max_workers=4) as pool:
                outputs = list(pool.map(lambda _: invoke(c), range(4)))
            self.assertCountEqual(outputs, [desktop.DECISION] + [desktop.REFUSAL] * 3)
            self.assertReview(invoke(c), "deny")
            status = c.invoke("receipt", "--ticket", c.ticket)
            self.assertEqual(status["decision"], "allowed")
            self.assertTrue(status["matches_template"])
            self.assertEqual(status["request_hash"], desktop.request_hash(c.payload))
            last = status["session_audit"]["permission"]
            self.assertEqual((last["last"], last["reason"]), ("denied", "already reviewed"))
            with closing(sqlite3.connect(c.db)) as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM desktop_decision").fetchone()[0], 1)

    def test_audit_stores_hashes_and_allowlisted_details_only(self):
        with issued() as c:
            marker = uuid4().hex
            changed = dict(c.payload, prompt=marker)
            denied = invoke(c, tool_input=changed, turn_id=marker, permission_mode=marker)
            self.assertReview(denied, "deny")
            self.assertReview(invoke(c), "allow")
            with closing(sqlite3.connect(c.db)) as db, db:
                events = db.execute("""SELECT source, turn_hash, request_hash, mode, status, reason
                                       FROM desktop_review_events ORDER BY rowid""").fetchall()
                self.assertEqual(events, [
                    (A, desktop.handoff.turn_digest(c.root, A, marker), desktop.request_hash(changed),
                     None, "denied", "unsupported permission mode"),
                    (A, desktop.handoff.turn_digest(c.root, A, c.event["turn_id"]),
                     desktop.request_hash(c.payload), "default", "allowed", None),
                ])
                self.assertNotIn(marker, str(db.execute("SELECT * FROM desktop_audit").fetchall()))
                db.execute("UPDATE desktop_audit SET reason=?,status='denied'", (marker,))
            status = receipt(c)
            self.assertEqual(status["session_audit"]["permission"]["reason"], "unverified")
            for secret in (marker, c.payload["prompt"], str(c.root), c.pre["tool_use_id"]):
                self.assertNotIn(secret, str((denied, status, events)))

    def test_strict_precheck_rejects_noninteractive_modes_and_preserves_legacy(self):
        for mode in ("dontAsk", "bypassPermissions"):
            with self.subTest(mode=mode), issued() as c:
                self.assertEqual(invoke(c, "precheck", permission_mode=mode), desktop.DENIED)
                self.assertReview(invoke(c, permission_mode=mode), "deny")
                self.assertNotIn("precheck", receipt(c))
                data = json.dumps(dict(c.pre, permission_mode=mode)).encode()
                self.assertIsNone(c.invoke("precheck", data=data))
                self.assertEqual(receipt(c)["decision"], "unverified")

    def test_precheck_and_permission_are_separate_and_recheck_live_state(self):
        for mode in ("default", "acceptEdits"):
            with self.subTest(mode=mode), issued() as c:
                self.assertIsNone(invoke(c, "precheck", permission_mode=mode))
                before = receipt(c)
                self.assertEqual(before["decision"], "unverified")
                self.assertEqual(before["precheck"]["call_hash"],
                                 sha256(c.pre["tool_use_id"].encode()).hexdigest())
                c.sample(79)
                self.assertReview(invoke(c, permission_mode=mode), "deny")
                c.sample(83)
                self.assertReview(invoke(c, permission_mode=mode), "allow")
                after = receipt(c)
                self.assertEqual(after["request_hash"], before["precheck"]["request_hash"])
                self.assertEqual(after["session_audit"]["permission"]["events"], 2)
                self.assertEqual(invoke(c, "precheck", permission_mode=mode), desktop.DENIED)


if __name__ == "__main__":
    unittest.main()
