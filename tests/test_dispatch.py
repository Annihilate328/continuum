"""Temporary records and simulated host events. No Agent or desktop calls."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Barrier
import unittest
from unittest.mock import patch
import uuid

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/continuum/scripts"
with patch.object(sys, "path", [str(SCRIPTS), *sys.path]), patch.dict(sys.modules):
    import dispatch

handoff = dispatch.handoff


def uid():
    return str(uuid.uuid4())


def task(**overrides):
    event = dict(op="plan", id=uid(), goal=uid(), inputs=uid(), check=uid(), limits=uid(),
                 needs=[], writes=[], limit=3)
    event.update(overrides)
    return event


class DispatchCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.sid = uid()
        self.name = "记录 " + uid() + ".md"
        self.file = self.root / self.name
        self.original = ("# " + uid() + "\r\n").encode("utf-8-sig")
        self.file.write_bytes(self.original)
        self.digest = self.read()["sha256"]

    def read(self):
        return dispatch.process(self.root, self.name)

    def apply(self, **event):
        result = dispatch.process(self.root, self.name, self.sid, self.digest, event)
        self.digest = result["sha256"]
        self.assertEqual(self.digest, hashlib.sha256(self.file.read_bytes()).hexdigest())
        return result

    def reject(self, **event):
        original = self.file.read_bytes()
        with self.assertRaises((ValueError, KeyError)):
            dispatch.process(self.root, self.name, self.sid, self.digest, event)
        self.assertEqual(original, self.file.read_bytes())

    def plan(self, **kwargs):
        data = task(**kwargs)
        self.apply(**data)
        return data["id"]

    def send(self, key, **kwargs):
        result = self.apply(op="launch", id=key, channel="native", **kwargs)
        self.assertEqual(result["action"], "dispatch_once")
        msg = dict(id=key, worker=result.get("worker", uid()), token=result["token"])
        if "worker" not in result:
            self.apply(op="bind", **msg)
        return msg

    def reserve(self):
        with patch.dict(sys.modules, dispatch=dispatch):
            return handoff.reserve(self.root, self.sid, self.name, 1, {"action": "handoff"})


class DispatchTests(DispatchCase):
    def test_owner_reviews_before_unblocking_dependencies(self):
        first = self.plan()
        second = self.plan(needs=[first])
        self.reject(op="launch", id=second, channel="native")
        msg = self.send(first)
        self.apply(op="ack", **msg, proof=uid())
        self.reject(op="accept", id=first, reason=uid(), proof=uid())
        self.reject(op="submit", **msg, result=uid(), proof=uid())
        result = self.apply(op="submit", **msg, confirmed=True, stopped=uid(), result=uid(), proof=uid())
        self.assertEqual(result["blocked"][second], ["needs:" + first])
        self.apply(op="rework", id=first, reason=uid(), proof=uid())
        next_msg = self.send(first, route="continue", reason=uid())
        self.assertEqual(msg["worker"], next_msg["worker"])
        self.assertNotEqual(msg["token"], next_msg["token"])
        self.reject(op="submit", **msg, confirmed=True, stopped=uid(), result=uid(), proof=uid())
        self.apply(op="submit", **next_msg, confirmed=True, stopped=uid(), result=uid(), proof=uid())
        self.reject(op="accept", id=first, reason=uid())
        ready = self.apply(op="accept", id=first, reason=uid(), proof=uid())["ready"]
        self.assertEqual(ready, [second])
        self.reject(op="cancel", id=first, reason=uid(), proof=uid())
        self.assertEqual(self.read()["board"]["jobs"][first]["state"], "accepted")

    def test_issue_human_hold_refusal_and_independent_work(self):
        first = self.plan()
        dependent = self.plan(needs=[first])
        independent = self.plan()
        msg = self.send(first)
        self.reject(op="issue", **msg, problem=uid(), proof=uid(), confirmed=True, stopped=uid())
        self.apply(op="issue", **msg, confirmed=True, stopped=uid(), problem=uid(), tried=uid(), proposal=uid(), proof=uid())
        result = self.apply(op="ask", id=first, scope="local", question=uid())
        self.assertEqual((result["waiting"], result["ready"]), ([first], [independent]))
        self.reject(op="decide", id=first, reason=uid(), proof=uid())
        self.reject(op="answer", id=first, question_id=result["question_id"], answer=uid(), outcome="return")
        self.reject(op="cancel", id=first, reason=uid(), proof=uid())
        question = result["question_id"]
        result = self.apply(op="launch", id=independent, channel="self")
        self.assertEqual(result["worker"], self.sid)
        result = self.apply(op="answer", id=first, question_id=question, answer=uid(), source=uid(), outcome="cancel")
        self.assertFalse(result["waiting"])
        self.assertEqual(result["blocked"][dependent], ["needs:" + first])
        self.reject(op="launch", id=dependent, channel="native")

    def test_all_pause_waits_for_stop_even_if_user_answers_first(self):
        key = self.plan()
        active = self.send(self.plan())
        queued = self.plan()
        result = self.apply(op="ask", id=key, scope="all", question=uid())
        self.assertEqual(result["stopping"], [active["id"]])
        self.assertEqual(result["ready"], [])
        self.reject(op="launch", id=queued, channel="native")
        self.apply(op="ack", **active, proof=uid())
        self.apply(op="answer", id=key, question_id=result["question_id"], answer=uid(), source=uid(), outcome="return")
        self.assertTrue(self.read()["global_hold"])
        self.reject(op="launch", id=queued, channel="native")
        result = self.apply(op="stopped", **active, confirmed=True, stopped=uid(), proof=uid())
        self.assertEqual(result["ready"], [key, queued])
        self.assertFalse(result["global_hold"])
        self.reject(op="launch", id=active["id"], channel="native", route="new", reason=uid())
        result = self.apply(op="resume", id=active["id"], reason=uid(), proof=uid())
        self.assertIn(active["id"], result["ready"])

    def test_concurrent_pauses_do_not_release_each_other(self):
        a, b, c = self.plan(), self.plan(), self.plan()
        for key in (a, b):
            self.apply(op="ask", id=key, scope="all", question=uid())
        question = self.read()["board"]["jobs"][a]["question_id"]
        result = self.apply(op="answer", id=a, question_id=question, source=uid(), answer=uid(), outcome="return")
        self.assertEqual((result["waiting"], result["ready"]), ([b], []))
        self.reject(op="launch", id=c, channel="native")

    def test_local_hold_stops_an_overlapping_writer_only(self):
        folder = uid()
        writer = self.send(self.plan(writes=[folder]))
        next_key = self.plan(writes=[folder + "/" + uid()])
        other = self.send(self.plan(writes=[folder + uid()]))
        result = self.apply(op="ask", id=next_key, scope="local", question=uid())
        self.assertEqual(result["stopping"], [writer["id"]])
        self.apply(op="stopped", **writer, confirmed=True, proof=uid(), stopped=uid())
        self.reject(op="resume", id=writer["id"], reason=uid(), proof=uid())
        self.apply(op="submit", **other, confirmed=True, result=uid(), proof=uid(), stopped=uid())
        self.apply(op="accept", id=other["id"], proof=uid(), reason=uid())
        self.apply(op="answer", id=next_key, question_id=result["question_id"],
                   answer=uid(), source=uid(), outcome="cancel")
        self.apply(op="resume", id=writer["id"], proof=uid(), reason=uid())

    def test_new_question_cannot_consume_old_answer_or_release_held_scope(self):
        scope = uid()
        key = self.plan(writes=[scope])
        other = self.plan(writes=[scope + "/" + uid()])
        event = dict(op="ask", id=key, scope="local", question=uid())
        first = self.apply(**event)
        self.assertEqual(first["blocked"][other], ["writes:" + key])
        self.reject(op="launch", id=other, channel="self")
        answer = dict(op="answer", id=key, question_id=first["question_id"],
                      source=uid(), answer=uid(), outcome="return")
        self.apply(**answer)
        second = self.apply(**dict(event, scope="all", question=uid()))
        self.reject(**answer)
        self.assertTrue(self.read()["global_hold"])
        self.apply(**dict(answer, question_id=second["question_id"], source=uid(), answer=uid()))
        decisions = self.read()["board"]["jobs"][key]["decisions"]
        self.assertEqual([d["question_id"] for d in decisions],
                         [first["question_id"], second["question_id"]])

    def test_live_problem_does_not_confirm_stop_or_allow_reassignment(self):
        key = self.plan()
        msg = self.send(key)
        event = dict(op="issue", **msg, proof=uid(), stopped=uid(), tried=uid(),
                     problem=uid(), proposal=uid())
        self.reject(**event)
        for bad in ("true", 1, None):
            self.reject(**event, confirmed=bad)
        self.apply(op="pause", id=key, reason=uid())
        result = self.apply(**event, confirmed=False)
        self.assertEqual((result["live"], result["stopping"]), ([key], [key]))
        self.reject(op="decide", id=key, reason=uid(), proof=uid())
        self.reject(op="stopped", **msg, proof=uid(), stopped=uid(), confirmed=False)
        self.reject(op="unsent", id=key, token=msg["token"], proof=uid(), confirmed=True)
        self.reject(op="launch", id=key, channel="native", route="new", reason=uid())
        result = self.apply(op="stopped", **msg, confirmed=True, proof=uid(), stopped=uid())
        self.assertEqual(result["unresolved"], {key: "blocked"})
        self.assertEqual(self.read()["board"]["jobs"][key]["run"]["alert"]["problem"], event["problem"])
        self.apply(op="decide", id=key, reason=uid(), proof=uid())
        second = self.send(key, route="continue", reason=uid())
        self.apply(op="submit", **second, confirmed=True, proof=uid(), stopped=uid(), result=uid())
        self.apply(op="accept", id=key, reason=uid(), proof=uid())
        self.assertEqual([d["op"] for d in self.read()["board"]["jobs"][key]["decisions"]],
                         ["decide", "accept"])

    def test_report_proves_followup_was_sent_even_without_ack(self):
        key = self.plan()
        first = self.send(key)
        self.apply(op="stopped", **first, confirmed=True, stopped=uid(), proof=uid())
        self.apply(op="resume", id=key, reason=uid(), proof=uid())
        msg = self.send(key, route="continue", reason=uid())
        self.apply(op="issue", **msg, proof=uid(), stopped=uid(), tried=uid(),
                   problem=uid(), proposal=uid(), confirmed=False)
        self.reject(op="unsent", id=key, token=msg["token"], proof=uid(), confirmed=True)
        self.assertEqual(self.read()["stopping"], [key])

    def test_duplicate_and_ambiguous_launch_cannot_reassign(self):
        folder = uid()
        a = self.plan(writes=[folder])
        b = self.plan(writes=[folder.upper() + "\\" + uid()])
        c = self.plan(writes=[folder + uid()])
        d = self.plan()
        run = self.apply(op="launch", id=a, channel="native")
        self.assertEqual(run["blocked"], {b: ["writes:" + a]})
        self.assertEqual(run["ready"], [c, d])
        self.assertEqual(self.read()["action"], "inspect")
        self.reject(op="launch", id=a, channel="native")
        self.reject(op="cancel", id=a, reason=uid(), proof=uid())
        self.apply(op="pause", id=a, reason=uid())
        self.reject(op="launch", id=b, channel="native")
        msg = dict(id=a, token=run["token"], worker=uid())
        self.apply(op="bind", **msg)
        self.reject(op="bind", **msg)
        other = self.apply(op="launch", id=c, channel="native")
        self.reject(op="bind", id=c, token=other["token"], worker=msg["worker"])
        self.reject(op="ack", **dict(msg, worker=uid()), proof=uid())
        self.apply(op="stopped", **msg, proof=uid(), confirmed=True, stopped=uid())
        self.reject(op="launch", id=b, channel="native")
        self.apply(op="cancel", id=a, reason=uid(), proof=uid())
        self.assertIn(b, self.read()["ready"])

    def test_desktop_authority_for_each_attempt_and_retry_ceiling(self):
        key = self.plan(limit=2)
        event = dict(op="launch", id=key, channel="desktop")
        self.reject(**event)
        result = self.apply(**event, authority=uid())
        self.reject(op="unsent", id=key, token=result["token"])
        self.apply(op="unsent", id=key, token=result["token"], confirmed=True, proof=uid())
        self.apply(op="resume", id=key, reason=uid(), proof=uid())
        self.reject(**event, route="continue", reason=uid(), authority=uid())
        self.reject(**event, route="new", reason=uid())
        result = self.apply(**event, route="new", reason=uid(), authority=uid())
        msg = dict(id=key, token=result["token"], worker=uid())
        self.reject(op="bind", **dict(msg, worker=uid().replace("-", "")))
        self.apply(op="bind", **msg)
        self.apply(op="issue", **msg, problem=uid(), tried=uid(), proposal=uid(), confirmed=True, stopped=uid(), proof=uid())
        result = self.apply(op="decide", id=key, reason=uid(), proof=uid())
        self.assertEqual(result["blocked"][key], ["limit"])
        self.reject(**event, route="continue", reason=uid(), authority=uid())

    def test_transfer_preserves_holds_and_old_root_handles(self):
        owner, target = self.sid, uid()
        key = self.plan(writes=[uid()])
        pending = self.plan()
        msg = self.send(key)
        self.apply(op="ask", id=pending, scope="local", question=uid())
        self.reject(op="freeze", target=target, proof=uid())
        self.apply(op="pause", id=key, reason=uid())
        before = self.apply(op="freeze", target=target, proof=uid())
        self.assertTrue(before["frozen"])
        self.reject(op="stopped", **msg, proof=uid(), confirmed=True, stopped=uid())
        self.sid = uid()
        self.reject(op="take", proof=uid())
        self.sid = target
        state = self.apply(op="take", proof=uid())
        self.assertEqual((state["waiting"], state["stopping"]), ([pending], [key]))
        self.reject(op="take", proof=uid())
        self.sid = owner
        self.reject(op="stopped", **msg, proof=uid(), confirmed=True, stopped=uid())
        self.sid = target
        self.apply(op="stopped", **msg, proof=uid(), confirmed=True, stopped=uid())
        self.apply(op="resume", id=key, reason=uid(), proof=uid())
        self.reject(op="launch", id=key, channel="native", route="continue", reason=uid())
        new = self.send(key, route="new", reason=uid())
        self.reject(op="submit", **msg, result=uid(), proof=uid(), confirmed=True, stopped=uid())
        self.apply(op="submit", **new, result=uid(), proof=uid(), confirmed=True, stopped=uid())
        self.assertEqual(self.read()["board"]["receipt"]["sha256"], before["sha256"])

    def test_desktop_contact_after_transfer_requires_new_authority_and_token(self):
        key = self.plan()
        launch = dict(op="launch", id=key, channel="desktop")
        first = self.apply(**launch, authority=uid())
        msg = dict(id=key, token=first["token"], worker=uid())
        self.apply(op="bind", **msg)
        self.apply(op="issue", **msg, confirmed=True, stopped=uid(), tried=uid(),
                   proof=uid(), problem=uid(), proposal=uid())
        target = uid()
        self.apply(op="freeze", target=target, proof=uid())
        self.sid = target
        self.apply(op="take", proof=uid())
        self.apply(op="decide", id=key, proof=uid(), reason=uid())
        self.reject(**launch, route="continue", reason=uid())
        second = self.apply(**launch, route="continue", reason=uid(), authority=uid())
        self.assertEqual((second["worker"], second["sender"]), (msg["worker"], target))
        self.assertNotEqual(second["token"], msg["token"])
        self.reject(op="ack", **msg, proof=uid())
        self.apply(op="ack", **dict(msg, token=second["token"]), proof=uid())

    def test_accepted_ticket_binds_project_file_owner_and_version(self):
        key = self.plan()
        old, target = self.sid, uid()
        with self.assertRaises(ValueError):
            self.reserve()
        self.apply(op="freeze", target="ticket", proof=uid())
        saved = self.file.read_bytes()
        ticket = self.reserve()["ticket"]
        self.reject(op="thaw", authority=uid(), proof=uid())
        handoff.update(self.root, old, ticket, "bind", target)
        self.sid = target
        self.reject(op="take", ticket=ticket, proof=uid())
        receipt = handoff.update(self.root, target, ticket, "accept")
        self.assertEqual(receipt["action"], "accepted")
        self.assertEqual(handoff.update(self.root, target, ticket, "accept")["action"], "already_accepted")
        self.assertEqual(handoff.update(self.root, target, ticket, "status"), receipt)
        self.assertTrue(receipt["accepted_at"])
        self.sid = old
        self.reject(op="thaw", authority=uid(), proof=uid())
        self.sid = target
        self.file.write_bytes(saved + b" ")
        self.digest = self.read()["sha256"]
        self.reject(op="take", ticket=ticket, proof=uid())
        self.file.write_bytes(saved)
        self.digest = self.read()["sha256"]
        self.reject(op="take", ticket=uid(), proof=uid())
        self.apply(op="take", ticket=ticket, proof=uid())
        result = self.read()
        self.assertEqual(result["ready"], [key])
        self.assertEqual(result["board"]["owner"], target)
        self.assertNotIn(ticket.encode(), self.file.read_bytes())
        self.reject(op="take", ticket=ticket, proof=uid())
        self.sid = old
        self.reject(op="launch", id=key, channel="self")

    def test_closed_ticket_only_allows_confirmed_recovery(self):
        self.plan()
        self.apply(op="freeze", target="ticket", proof=uid())
        ticket = self.reserve()["ticket"]
        handoff.update(self.root, self.sid, ticket, "close", confirmed_stopped=True)
        self.reject(op="thaw", proof=uid())
        result = self.apply(op="thaw", authority=uid(), proof=uid())
        self.assertFalse(result["frozen"])

    def test_first_delegation_cannot_overwrite_an_existing_handoff(self):
        old, new = self.sid, uid()
        ticket = self.reserve()["ticket"]
        self.reject(**task())
        handoff.update(self.root, old, ticket, "bind", new)
        self.sid = new
        self.reject(**task())
        handoff.update(self.root, new, ticket, "accept")
        self.sid = old
        self.reject(**task())
        self.sid = new
        self.plan()
        self.assertEqual(self.read()["board"]["owner"], new)

    def test_one_dispatch_across_concurrent_updates(self):
        key = self.plan()
        barrier = Barrier(5)

        def send(_):
            barrier.wait(timeout=5)
            try:
                return dispatch.process(self.root, self.name, self.sid, self.digest,
                                        dict(op="launch", id=key, channel="native"))["action"]
            except (ValueError, OSError):
                return None
        with ThreadPoolExecutor(max_workers=5) as pool:
            results = list(pool.map(send, range(5)))
        self.assertEqual(results.count("dispatch_once"), 1)
        self.assertEqual(self.read()["live"], [key])
        self.reject(op="launch", id=key, channel="native")

    def test_preserve_surrounding_text_and_reject_damage_or_migration(self):
        self.plan()
        original = self.file.read_bytes()
        self.assertTrue(original.startswith(self.original))
        suffix = ("\r\n" + uid()).encode()
        self.file.write_bytes(original + suffix)
        self.reject(**task())
        self.digest = self.read()["sha256"]
        self.plan()
        raw = self.file.read_bytes()
        self.assertTrue(raw.endswith(suffix))
        other = self.root / (uid() + ".md")
        other.write_bytes(raw)
        with self.assertRaises(ValueError):
            dispatch.process(self.root, other.name)
        for damage in (raw.replace(b"planned", b"accepted"), raw + raw, raw[:raw.find(b"v1:")+8]):
            self.file.write_bytes(damage)
            with self.assertRaises(ValueError):
                self.read()

    def test_interrupted_writes_keep_current_record_and_foreign_lock(self):
        pending = self.file.with_name(self.file.name + ".dispatching")
        pending.write_bytes(os.urandom(42))
        other = pending.read_bytes()
        self.reject(**task())
        self.assertEqual(pending.read_bytes(), other)
        pending.unlink()
        with patch.object(Path, "replace", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.plan()
        self.assertFalse(pending.exists())
        self.assertEqual(self.file.read_bytes(), self.original)
        with patch.object(handoff, "fingerprint", return_value=(self.name, uid())):
            self.reject(**task())
        self.assertFalse(pending.exists())
        self.file.write_bytes(b"x" * 1048575)
        self.digest = self.read()["sha256"]
        self.reject(**task())

    def test_invalid_plans_cannot_claim_scope_or_modify_the_record(self):
        for name in [self.name.upper(), "..", "x/../y", ".PRIVATE/file", ".git/logs",
                     "x/.", "x  ", "C:/path", "/abs", r"\\server\dir", "x:stream", "*.md", "NUL"]:
            with self.subTest(name=name):
                self.reject(**task(writes=[name]))
        for arg in [dict(needs=[uid()]), dict(limit=True), dict(goal=" "), dict(writes=uid()),
                    dict(limit=0), dict(inputs=None), dict(id=".. /"), dict(extra=uid())]:
            self.reject(**task(**arg))
        key = self.plan()
        self.reject(**task(id=key))
        self.reject(**task(needs=[key, key]))

    def test_multiple_links_are_rejected_before_reading(self):
        alias = self.root / (uid() + ".md")
        try:
            os.link(self.file, alias)
        except (PermissionError, NotImplementedError):
            # Some hosts disallow creating hard links even in temporary directories.
            self.skipTest("host does not allow hard links")
        with self.assertRaises(ValueError):
            self.read()

    def test_cli_isolated_mode_stale_owner_and_invalid_events(self):
        argv = [sys.executable, "-I", "-B", "-S", SCRIPTS / "dispatch.py", self.name]
        def run(raw, sid=None, ok=False, flags=()):
            args = [*argv, *flags] if raw is None else [*argv, *flags, "--expect", self.digest]
            proc = subprocess.run(args, input=raw, capture_output=True, timeout=10, cwd=self.root,
                                  env=dict(os.environ, CODEX_THREAD_ID=sid or ""))
            self.assertEqual(proc.returncode, 0 if ok else 2, proc.stderr)
            self.assertFalse(proc.stderr)
            self.assertNotIn(self.original, proc.stdout)
            return json.loads(proc.stdout)
        self.assertEqual(run(None, ok=True)["board"], None)
        key = uid()
        event = json.dumps(task(id=key)).encode()
        for data in [b"{", b"[]", b'{"op":1,"op":2}', b" " * 65537, b"\xff"]:
            self.assertEqual(run(data, self.sid)["action"], "blocked")
        self.assertEqual(run(event)["action"], "blocked")
        self.digest = run(event, self.sid, ok=True)["sha256"]
        self.assertEqual(run(json.dumps(task()).encode(), uid())["action"], "blocked")
        self.assertEqual(run(None, ok=True)["board"]["owner"], self.sid)
        self.plan()
        brief = run(None, ok=True, flags=("--brief",))
        self.assertNotIn("jobs", brief["board"])
        self.assertEqual(len(brief["ready"]), 2)
        one = run(None, ok=True, flags=("--job", key))
        self.assertEqual(list(one["board"]["jobs"]), [key])
        self.assertEqual(brief["sha256"], one["sha256"])
        self.assertEqual(run(None, flags=("--job", uid()))["action"], "blocked")
