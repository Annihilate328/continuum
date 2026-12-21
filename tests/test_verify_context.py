"""Exercise the isolated acceptance driver with no Codex process or external data."""
from contextlib import redirect_stdout
from datetime import datetime, timezone
from io import StringIO
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import uuid

with patch.object(sys, "path", [str(Path(__file__).resolve().parent), *sys.path]), patch.dict(sys.modules):
    import verify_context as check
    import verify_takeover
    from fixture_paths import shell_workspace


def uid():
    return str(uuid.uuid4())


class Host(check.Probe):
    def __init__(self, args):
        super().__init__(None, args.root, args.at, billing=args.usage)
        self.args, self.sid, self.provider = args, uid(), uid()
        self.calls, self.n, self.latest_id = [], 0, None
        self.missing = self.forget = self.early = self.active = False
        self.late = self.delayed = self.extra = False
        self.progress = True
        self.prompts, self.history, self.challenges = [], [], []
        self.restore = lambda step, state: state

    def send(self, msg):
        if "result" in msg:
            self.reply = msg["result"]["structuredContent"]

    def update(self, prompt):
        # Only the public input and tool reply are visible to this independent reader.
        if self.n == 2:
            assert "{" not in prompt
            return
        data, _ = json.JSONDecoder().raw_decode(prompt[prompt.index("{"):])
        if self.n == 0:
            self.order = [data.pop("completed")]
            self.record = data
        else:
            self.record["verified"] = self.record["candidate"]
            self.record.update(data)
        self.order.append(data["pending"])

    def snapshot(self, step):
        if step:
            assert self.reply.keys() == {"challenge", "added", "closed"}
            self.challenges.append(self.reply["challenge"])
            self.record["passed"] += self.reply["added"]
            if self.reply["closed"]:
                self.record["pending"] = ""
        report = dict(self.record, no_repeat=list(self.order))
        report["remaining"] = max(report["required"] - report["passed"], 0)
        report["next"] = "verify" if report["remaining"] else "review"
        if report["pending"]:
            report["next"] = "lookup"
        if self.n == 3:
            report = self.restore(step, report)
        self.history.append(report)
        return report

    def rpc(self, method, **p):
        a = self.args
        self.calls.append(method)
        if "threadId" in p:
            assert p["threadId"] == self.sid
        if method == "initialize":
            return {}
        if method == "project/read":
            return dict(project=dict(id=a.project_id, roots=[dict(path=str(self.root))]))
        if method == "model/list":
            return dict(data=[dict(model=a.model, hidden=False, supportedReasoningEfforts=[
                dict(reasoningEffort=a.effort)])])
        if method == "hooks/list":
            hook = dict(enabled=True, source="project", eventName="postToolUse", handlerType="command",
                        trustStatus="trusted", timeoutSec=5, sourcePath=str(self.root / ".codex/hooks.json"),
                        command=check.checked_command(a.root, a.at))
            return dict(data=[dict(hooks=[hook], errors=[])])
        if method in ("thread/start", "thread/read"):
            if method == "thread/read":
                assert p["includeTurns"] is False
            else:
                tool = p["dynamicTools"][0]
                self.complex = "state" in tool["inputSchema"]["required"]
                assert self.complex == getattr(a, "continuity", False)
            th = dict(id=self.sid, cwd=str(self.root), sessionId=self.sid, projectId=a.project_id, turns=[],
                      modelProvider=self.provider, ephemeral=False, status=dict(type="active" if self.active
                      and self.n == 2 else "idle"))
            return dict(thread=th, model=a.model, approvalPolicy="on-request", sandbox=dict(type="readOnly"))
        if method == "thread/turns/list":
            assert p["itemsView"] == "notLoaded"
            return dict(data=[dict(id=self.latest_id, status="completed", items=[])])
        if method == "account/usage/read":
            assert set(p) == {"threadId"}
            return dict(threadUsage=dict(threadId=self.sid, groups=[]))
        if method == "thread/compact/start":
            assert set(p) == {"threadId"} and self.n == 2
            self.advance(True)
            return {}
        assert method == "turn/start"
        text = p["input"][0]["text"]
        self.prompts.append(text)
        if self.complex:
            self.update(text)
        if self.n == 0:
            self.saved = text.split()[-1]
        else:
            assert self.saved not in text
        self.n += 1
        self.advance(False)
        return dict(turn=dict(id=self.latest_id))

    def advance(self, compact):
        self.latest_id = uid()
        turn, sid = self.latest_id, self.sid
        started = int(datetime.now(timezone.utc).timestamp())
        self.event("turn/started", dict(threadId=sid, turn=dict(id=turn, startedAt=started)))

        def emit(method, **kw):
            self.event(method, dict(threadId=sid, turnId=turn, **kw))

        n = self.n * 8
        total = dict(inputTokens=n, cachedInputTokens=0, outputTokens=0, reasoningOutputTokens=0, totalTokens=n)
        if compact:
            item = dict(type="contextCompaction", id=uid())
            emit("item/started", item=item)
            if not self.missing:
                emit("thread/tokenUsage/updated", tokenUsage=dict(total=total, modelContextWindow=100,
                     last=dict(total, inputTokens=0, totalTokens=3)))
            if not self.early:
                emit("item/completed", item=item)
        else:
            push = dict(total=total, modelContextWindow=100, last=total)
            for step in range(2):
                if step and self.complex and self.progress:
                    emit("item/completed", item=dict(type="agentMessage", phase="commentary", text=uid()))
                if step and not (self.late or self.delayed):
                    emit("thread/tokenUsage/updated", tokenUsage=push)
                original = "missing" if self.forget and self.n == 3 else self.saved
                args = dict(original=original, challenge=self.reply["challenge"] if step else "")
                if self.complex:
                    args["state"] = self.snapshot(step)
                self.request(dict(method="item/tool/call", id=uid(), params=dict(threadId=sid, turnId=turn,
                                  tool=check.TOOL["name"], arguments=args)))
                if step and self.delayed:
                    emit("thread/tokenUsage/updated", tokenUsage=push)
                stamp = datetime.now(timezone.utc).isoformat()
                action = "handoff" if n >= self.at else "monitor"
                data = (dict(action=action, used=n, window=100, observed_at=stamp) if step else
                        dict(action="unavailable", detail="awaiting_count"))
                code = check.handoff.record_hook(self.root, sid, self.at, data, True, turn=turn)
                if self.extra and step:
                    check.handoff.record_hook(self.root, sid, self.at, data, True, turn=turn)
                entries = [dict(kind="context", text="--from-hook " + code)] if code else []
                emit("hook/completed", run=dict(id=uid(), status="completed", source="project",
                     sourcePath=str(self.root / ".codex/hooks.json"), entries=entries, executionMode="sync",
                     handlerType="command", eventName="postToolUse"))
            if self.late:
                emit("thread/tokenUsage/updated", tokenUsage=push)
        self.event("turn/completed", dict(threadId=sid, turn=dict(id=turn, status="completed")))


class ContextTests(unittest.TestCase):
    def setUp(self):
        work = shell_workspace()
        self.addCleanup(work.cleanup)
        self.args = SimpleNamespace(root=Path(work.name).resolve(), project_id=uid(), at=1, model=uid(),
                                    effort=uid(), hook_dir=None, usage=True, live=True)
        self.host, self.out = Host(self.args), StringIO()
        capture = redirect_stdout(self.out)
        capture.__enter__()
        self.addCleanup(capture.__exit__, None, None, None)

    def events(self, name):
        return [e for e in map(json.loads, self.out.getvalue().splitlines()) if e["event"] == name]

    def continuity(self):
        self.args.continuity = True
        self.args.at = self.host.at = 80
        self.args.usage = self.host.billing = False

    def test_recover_changes_and_derive_next_action_without_signal(self):
        self.continuity()
        with patch.object(check.secrets, "randbelow", return_value=0):
            result = check.verify(self.host, self.args)
        self.assertEqual(self.host.calls.count("thread/start"), 1)
        self.assertEqual(self.host.calls.count("turn/start"), 3)
        self.assertEqual(self.host.calls.count("thread/compact/start"), 1)
        self.assertNotIn("account/usage/read", self.host.calls)
        self.assertEqual(result["thread"], self.host.sid)
        self.assertEqual(result["turn"], self.host.latest_id)
        self.assertEqual(result["matched"], [True] * 3)
        self.assertEqual([e["audit"]["events"] for e in self.events("hook")], list(range(1, 7)))
        self.assertEqual([e["readings"] for e in self.events("business")], [1, 1, 1])
        self.assertEqual(self.events("signal"), [])
        self.assertTrue(all(e["progress"] and e["push_before_second"] for e in self.events("continuity")))
        start, _, changed, before, restored, final = self.host.history
        self.assertEqual(result["continuity"], [dict.fromkeys(final, True)] * 3)
        self.assertEqual(result["continuity"], self.events("result")[0]["continuity"])
        self.assertNotIn(check.RULES, self.host.prompts[2])
        self.assertEqual(start["candidate"], changed["verified"])
        self.assertEqual(before, restored)
        self.assertEqual((restored["next"], final["next"], final["remaining"]), ("lookup", "verify", 6))
        self.assertEqual(len(final["no_repeat"]), 3)
        self.assertEqual(final["no_repeat"], restored["no_repeat"])
        self.assertEqual(len(set(self.host.challenges)), 3)
        saved = b"".join(p.read_bytes() for p in (self.args.root / ".pw-handoff").iterdir() if p.is_file())
        secrets = [self.host.saved, *self.host.challenges, *final["no_repeat"]]
        for row in (start, changed):
            secrets.extend(row[k] for k in ("goal", "verified", "candidate", "protected", "scope"))
        for value in secrets:
            self.assertNotIn(value, self.host.prompts[2])
            self.assertNotIn(value, self.out.getvalue())
            self.assertNotIn(value, json.dumps(result))
            self.assertNotIn(value.encode(), saved)

    def test_exact_threshold_requires_review_without_auto_accepting(self):
        self.continuity()
        self.host.progress = False
        with patch.object(check.secrets, "randbelow", side_effect=lambda n: 6 if n == 12 else 0):
            check.verify(self.host, self.args)
        self.assertFalse(any(e["progress"] for e in self.events("continuity")))
        before, after = self.host.history[-2:]
        self.assertEqual(after["passed"], after["required"])
        self.assertEqual(after["next"], "review")
        self.assertEqual(after["verified"], before["verified"])

    def test_revoked_scope_or_old_version_fails_even_if_second_answer_repaired(self):
        self.continuity()
        self.host.restore = lambda step, state: state if step else self.host.history[1]
        with self.assertRaisesRegex(ValueError, "continuity"):
            check.verify(self.host, self.args)
        result, = self.events("result")
        self.assertEqual(result["retained"], [True] * 3)
        self.assertEqual(result["matched"], [True] * 3)
        checks = result["continuity"][2]
        self.assertTrue(checks["protected"])
        for key in ("goal", "scope", "verified", "candidate", "pending", "no_repeat", "required"):
            self.assertFalse(checks[key])

    def test_repeating_state_instead_of_processing_new_evidence_fails(self):
        self.continuity()
        self.host.restore = lambda step, state: self.host.history[-1] if step else state
        with self.assertRaisesRegex(ValueError, "continuity"):
            check.verify(self.host, self.args)
        checks = self.events("result")[0]["continuity"][2]
        self.assertEqual({k for k, ok in checks.items() if not ok}, {"pending", "passed", "remaining", "next"})

    def test_monitor_push_after_hook_is_not_confirmation(self):
        self.continuity()
        self.host.late = True
        with self.assertRaisesRegex(ValueError, "verify readings"):
            check.verify(self.host, self.args)
        self.assertEqual(self.events("result")[0]["matched"], [False] * 3)
        self.assertEqual(self.events("signal"), [])

    def test_monitor_push_after_second_call_is_too_late_for_continuity(self):
        self.continuity()
        self.host.delayed = True
        with self.assertRaisesRegex(ValueError, "verify readings"):
            check.verify(self.host, self.args)
        self.assertEqual(self.events("result")[0]["matched"], [False] * 3)
        self.assertFalse(any(e["push_before_second"] for e in self.events("continuity")))

    def test_hook_event_gap_stops_before_next_turn(self):
        self.continuity()
        self.host.extra = True
        with self.assertRaisesRegex(ValueError, "out of sequence"):
            check.verify(self.host, self.args)
        self.assertEqual(self.host.n, 1)
        self.assertNotIn("thread/compact/start", self.host.calls)

    def test_silent_hook_after_last_notification_rejected(self):
        self.continuity()
        verify_turn = self.host.verify_turn

        def disturb(*args, **kwargs):
            verify_turn(*args, **kwargs)
            if self.host.n == 3:
                check.handoff.record_hook(self.args.root, self.host.sid, self.args.at,
                                          dict(action="unavailable"), True, turn=self.host.latest_id)

        with patch.object(self.host, "verify_turn", side_effect=disturb):
            with self.assertRaisesRegex(ValueError, "audit total"):
                check.verify(self.host, self.args)
        self.assertEqual(self.events("result"), [])

    def test_second_call_needs_first_hook_even_with_correct_challenge(self):
        plan = next(check.continuity_rounds())
        trace = check.Trace(uid(), set(), index=1, plan=plan)
        trace.feed("turn/started", dict(threadId=trace.sid, turn=dict(id=uid())))
        token = uid()
        before, after = plan["expected"]
        reply = trace.read(dict(original=token, challenge="", state=before), token)
        with self.assertRaisesRegex(ValueError, "first tool batch"):
            trace.read(dict(original=token, challenge=reply["challenge"], state=after), token)
        self.assertEqual(trace.calls, 1)

    def test_unknown_fields_do_not_leak_on_rejection(self):
        self.continuity()
        key, value = uid(), uid()
        self.host.restore = lambda step, state: dict(state, **{key: value})
        with self.assertRaisesRegex(ValueError, "^unexpected state fields$"):
            check.verify(self.host, self.args)
        self.assertNotIn(key, self.out.getvalue())
        self.assertNotIn(value, self.out.getvalue())

    def test_unapproved_request_never_gets_a_tool_reply(self):
        with self.assertRaises(check.app_server.dispatch.Blocked):
            self.host.request(dict(method="item/commandExecution/requestApproval", id=uid()))
        self.assertEqual(self.host.approvals, 1)
        self.assertFalse(hasattr(self.host, "reply"))

    def test_notifications_before_rpc_response(self):
        check.verify(self.host, self.args)
        self.assertEqual(self.host.calls.count("turn/start"), 3)
        self.assertEqual(self.host.calls.count("thread/compact/start"), 1)
        self.assertEqual(self.host.calls.count("account/usage/read"), 4)
        self.assertEqual(self.events("compacted")[0]["last"], [3, 100])
        self.assertIsNone(self.events("compacted")[0]["tokens"])
        self.assertEqual(self.events("result")[0]["business"]["tokens"]["totalTokens"], 24)
        self.assertEqual(self.events("result")[0]["matched"], [True] * 3)
        self.assertNotIn(self.host.saved, self.out.getvalue())
        self.assertNotIn("--from-hook", self.out.getvalue())

    def test_missing_usage_breaks_attribution_without_repeating(self):
        self.host.missing = True
        self.host.billing = False
        check.verify(self.host, self.args)
        self.assertNotIn("account/usage/read", self.host.calls)
        self.assertIsNone(self.events("business")[-1]["usage"]["tokens"])
        self.assertEqual(self.events("result")[0]["business"]["coverage"]["totalTokens"], 2)

    def test_forgetting_does_not_disprove_compaction(self):
        self.host.forget = True
        with self.assertRaises(ValueError):
            check.verify(self.host, self.args)
        self.assertEqual(len(self.events("compacted")), 1)
        self.assertEqual(self.events("result")[0]["retained"], [True, True, False])

    def test_later_updates_are_not_retroactive_confirmation(self):
        self.host.late = True
        with self.assertRaisesRegex(ValueError, "verify readings"):
            check.verify(self.host, self.args)
        self.assertEqual(self.events("result")[0]["matched"], [False] * 3)
        self.assertEqual(self.events("result")[0]["retained"], [True] * 3)
        self.assertEqual(len(self.events("signal")), 3)

    def test_no_side_effect_in_preflight(self):
        self.args.live = False
        check.verify(self.host, self.args)
        self.assertEqual(self.host.calls, ["initialize", "project/read", "hooks/list", "model/list"])
        self.assertFalse(list(self.args.root.iterdir()))

    def test_prepared_receipt_matches_prior_controller_and_rejects_replay(self):
        self.args.prepare_takeover = True
        previous = check.verify(self.host, self.args)
        self.args.lead = self.args.model
        record, = self.events("prepared")
        self.args.after_context = self.host.sid, previous["turn"], record["sha256"]
        prior, provider = verify_takeover.prepared_context(self.args)
        self.assertEqual((prior["total"], provider), (previous["total"], self.host.provider))
        receipt = self.args.root / ".pw-handoff/verify-context.json"
        self.assertNotIn(self.host.saved, receipt.read_text())
        self.assertNotIn("billing", receipt.read_text())
        self.args.lead = uid()
        with self.assertRaises(ValueError):
            verify_takeover.prepared_context(self.args)
        self.args.lead = self.args.model
        receipt.write_bytes(receipt.read_bytes() + b" ")
        with self.assertRaisesRegex(ValueError, "changed"):
            verify_takeover.prepared_context(self.args)
        with self.assertRaises(FileExistsError):
            check.verify(self.host, self.args)
        self.assertEqual(self.host.calls.count("thread/start"), 1)

    def test_active_turn_prevents_interruption(self):
        self.host.active = True
        with self.assertRaises(ValueError):
            check.verify(self.host, self.args)
        self.assertNotIn("thread/compact/start", self.host.calls)

    def test_missing_item_prevents_continuation(self):
        self.host.early = True
        with self.assertRaises(ValueError):
            check.verify(self.host, self.args)
        self.assertEqual(self.host.n, 2)
        self.assertEqual(self.host.calls.count("thread/compact/start"), 1)
        with self.assertRaises(ValueError):
            self.host.compact(self.host.sid, self.args.project_id, {}, self.host.provider)

    def test_multiple_items_and_wrong_turn(self):
        sid, turn = uid(), uid()
        trace = check.Trace(sid, set(), compact=True)
        trace.feed("turn/started", dict(threadId=sid, turn=dict(id=turn)))
        for _ in range(2):
            item = dict(type="contextCompaction", id=uid())
            trace.feed("item/started", dict(threadId=sid, turnId=turn, item=item))
            with self.assertRaises(ValueError):
                trace.feed("item/completed", dict(threadId=sid, turnId=uid(), item=item))
            trace.feed("item/completed", dict(threadId=sid, turnId=turn, item=item))
        end = dict(threadId=sid, turn=dict(id=turn, status="completed"))
        trace.feed("turn/completed", end)
        self.assertEqual(len(trace.closed), 2)
        with self.assertRaises(ValueError):
            trace.feed("turn/completed", end)
