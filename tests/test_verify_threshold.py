"""Disposable in-memory App Server peers and a project-local synthetic Hook ledger."""
from contextlib import ExitStack, redirect_stdout
from datetime import datetime, timedelta, timezone
from io import StringIO
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import uuid

with patch.object(sys, "path", [str(Path(__file__).resolve().parent), *sys.path]), patch.dict(sys.modules):
    import verify_threshold as check
    import native_threshold as native
    from fixture_paths import shell_workspace
    native_modules = {k: v for k, v in sys.modules.items()
                      if getattr(v, "__file__", None) and Path(v.__file__).parent == native.ROOT / "desktop/live"}


def uid():
    return str(uuid.uuid4())


class Peer:
    def __init__(self, test):
        self.test, self.sid, self.turn = test, uid(), uid()
        self.pid = len(test.peers) + 1
        self.stdin, self.stdout = StringIO(), StringIO()
        self.returncode = None
        test.peers.append(self)

    def wait(self, timeout):
        assert self.stdin.closed
        self.returncode = int(self.test.fault == f"exit-{self.pid}")
        return self.returncode

    def poll(self):
        return self.returncode

    def kill(self):
        raise AssertionError("unexpected timeout")

    def rpc(self, client, method, p):
        a = self.test.args
        self.test.calls.append(method)
        if method == "initialize":
            return {}
        if method == "project/read":
            return dict(project=dict(id=a.project_id, roots=[dict(path=str(a.root))]))
        if method == "model/list":
            return dict(data=[dict(model=a.model, hidden=False, supportedReasoningEfforts=[
                dict(reasoningEffort=a.effort)])])
        if method == "hooks/list":
            hook = dict(eventName="postToolUse", enabled=True, source="project", handlerType="command",
                        command=check.checked_command(a.root, a.at), sourcePath=str(a.root / ".codex/hooks.json"),
                        timeoutSec=5, trustStatus="trusted" if self.test.fault != "trust" else "unknown")
            return dict(data=[dict(hooks=[hook], errors=[])])
        if method in ("thread/start", "thread/read"):
            sid = p.get("threadId", self.sid)
            if method == "thread/start":
                assert p["sandbox"] == "read-only" and p["approvalPolicy"] == "on-request"
                assert not p["allowProviderModelFallback"] and not p["ephemeral"]
                assert p["projectId"] == a.project_id and p["cwd"] == str(a.root)
            else:
                assert p["includeTurns"] is False
            th = dict(id=sid, sessionId=sid, cwd=str(a.root), ephemeral=False, turns=[],
                      projectId=a.project_id, modelProvider=self.test.provider,
                      status=dict(type="idle" if self.sid == sid else "notLoaded"))
            if (self.test.native and method == "thread/read" and sid in client.turns
                    and "end" not in client.turns[sid]):
                th["status"] = dict(type="active", activeFlags=[])
            return dict(thread=th, sandbox=dict(type="readOnly"), approvalPolicy="on-request", model=a.model)
        if method == "thread/turns/list":
            assert p["itemsView"] == "notLoaded" and p["limit"] == 2
            peer, = [c for c in self.test.peers if c.sid == p["threadId"]]
            turns = [dict(id=peer.turn, status="completed", items=[])]
            if self.test.fault == "extra":
                turns.append(dict(id=uid(), status="completed", items=[]))
            return dict(data=turns)
        if method == "thread/loaded/list":
            if self.test.fault == "expired":
                with check.closing(check.handoff.ledger(a.root)) as db:
                    db.execute("UPDATE relay SET created=1")
            return dict(data=[c.sid for c in self.test.peers if c.poll() is None])
        assert method == "turn/start" and p["threadId"] == self.sid
        assert set(p) == {"threadId", "input", "model", "effort"} and len(p["input"]) == 1
        self.model(client, p["input"][0]["text"])
        return dict(turn=dict(id=self.turn))

    def model(self, client, text):
        a, fault = self.test.args, self.test.fault
        sid, turn = self.sid, self.turn
        now = datetime.now(timezone.utc)

        def emit(method, **kw):
            client.event(method, dict(threadId=sid, turnId=turn, **kw))

        def tool(action, value=""):
            client.request(dict(method="item/tool/call", id=uid(), params=dict(threadId=sid, turnId=turn,
                           callId=sid if fault == "repeat-call" else uid(),
                           namespace="unrelated" if fault == "namespace" else None,
                           tool="continuity_check", arguments=dict(action=action, id="", value=value))))
            return self.reply["result"]["structuredContent"]

        def push(used=80, previous=0):
            counts = dict(inputTokens=used, cachedInputTokens=0, outputTokens=0, reasoningOutputTokens=0,
                          totalTokens=used)
            cumulative = dict(counts, inputTokens=used + previous, totalTokens=used + previous)
            emit("thread/tokenUsage/updated", tokenUsage=dict(last=counts, total=cumulative,
                 modelContextWindow=101 if fault == "window" else a.expect_window))

        def hook(data):
            code = check.handoff.record_hook(a.root, sid, a.at, data, True,
                                             turn=uid() if fault == "foreign-hook" else turn)
            if code:
                self.test.secrets.append(code)
            entries = [dict(kind="context", text="--from-hook " + code)] if code else []
            emit("hook/completed", run=dict(id=sid if fault == "duplicate" else uid(), status="completed",
                 source="project", sourcePath=str(a.root / ".codex/hooks.json"), handlerType="command",
                 executionMode="sync", eventName="postToolUse", entries=entries))

        start = dict(id=turn, startedAt=int(now.timestamp()))
        if fault == "start":
            start.pop("startedAt")
        if fault == "stale":
            start["startedAt"] -= 700
        emit("turn/started", turn=start)
        if self.pid == 1:
            assert text.endswith(native.SAVE if self.test.native else check.SEND) and "ticket=" not in text
            if fault == "approval":
                client.request(dict(method="item/commandExecution/requestApproval", id=uid(), params={}))
            response = tool("checkpoint")
            if fault == "early":
                push()
                hook(dict(action="handoff", observed_at=now.isoformat(), used=80, window=a.expect_window))
            else:
                hook(dict(action="unavailable", detail="awaiting_count"))
            if fault != "batch":
                emit("item/completed", item=dict(type="agentMessage", text=uid(), phase="commentary"))
            if fault == "compact":
                emit("item/started", item=dict(type="contextCompaction", id=uid()))
            if fault != "late":
                push()
            tool("readback", response["check"])
            if fault == "outdated":
                push(81)
            when = now - timedelta(seconds={"stale": 601, "pre-start": 2}.get(fault, 0))
            if fault == "missing":
                hook(dict(action="unavailable", detail="turn"))
            else:
                hook(dict(action="handoff", observed_at=when.isoformat(), used=79 if fault == "low" else 80,
                          window=a.expect_window))
            if fault == "late":
                push()
            if fault == "low-after-grant":
                push(79, 80)
                push(81, 159)
            if fault == "higher-after-grant":
                push(81, 80)
                push(82, 161)
        else:
            assert self.pid == 2 and self.test.peers[0].poll() == 0
            instructions = native.RECEIVE if self.test.native else check.RECEIVE
            assert text.startswith(instructions + "\nticket=")
            ticket = text.split("ticket=")[-1]
            self.test.secrets.append(ticket)
            if fault == "changed":
                path, = a.root.glob("*.md")
                path.write_bytes(path.read_bytes() + b" ")
            response = tool("take", uuid.uuid4().hex if fault == "ticket" else ticket)
            assert response["label"] not in text and response["action"] == "taken" and response.get("operation", "sum") == "sum"
            self.test.secrets.append(response["label"])
            hook(dict(action="unavailable", detail="awaiting_count"))
            push(3)
            result = response["label"] + "/" + str(sum(response["terms"]) + int(fault == "answer"))
            if self.test.native:
                if fault == "early-answer":
                    emit("item/completed", item=dict(type="agentMessage", phase="final_answer", text=result))
                if fault != "omit":
                    assert tool("deliver", result)["action"] == "delivered"
                    hook(dict(action="unavailable", detail="awaiting_count"))
                    if fault == "double-answer":
                        emit("item/completed", item=dict(type="agentMessage", phase="final_answer", text="wrong"))
                    if fault == "overwrite":
                        (a.root / "delivery.json").write_bytes(b"changed")
            emit("item/completed", item=dict(type="agentMessage", phase="final_answer", text=result))
        end = dict(id=uid() if fault == "end" else turn, status="completed")
        if fault == "time":
            end["completedAt"] = start["startedAt"] - 1
        emit("turn/completed", turn=end)


class ThresholdTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(sys, "path", [str(native.ROOT / "desktop/live"), *sys.path]))
        self.stack.enter_context(patch.dict(sys.modules, native_modules, dispatch=check.dispatch))
        self.stack.enter_context(patch.object(check.app_server.Client, "rpc",
                                 lambda client, method, **p: client.child.rpc(client, method, p)))
        self.stack.enter_context(patch.object(check.app_server.Client, "send",
                                 lambda client, msg: setattr(client.child, "reply", msg)))

    def verify(self, fault=None, live=True, at=80, ledger=False, rows=80):
        self.native = ledger
        self.fault, self.peers, self.calls, self.secrets = fault, [], [], []
        self.out, self.provider = StringIO(), uid()
        self.root = Path(self.stack.enter_context(shell_workspace())).resolve()
        self.args = SimpleNamespace(root=self.root, codex=None, project_id=uid(), model=uid(), effort=uid(),
                                    hook_dir=None, at=at, live=live, expect_window=100)
        with redirect_stdout(self.out), patch.object(check, "payload", return_value="0"), ExitStack() as scope:
            job = native.Batch(rows) if ledger else None
            if job:
                import shutil
                def cleanup():
                    if hasattr(job, "directory"):
                        folder = job.directory.resolve(strict=True)
                        assert folder.parent == native.ROOT / "dist" and folder.name.startswith("native-check-")
                        shutil.rmtree(folder)
                self.addCleanup(cleanup)
            check.run(self.args, scope, self.launch, job=job)

    def launch(self, exe, root):
        self.assertIsNone(exe)
        self.assertEqual(root, self.root)
        return Peer(self)

    def events(self, name):
        return [row for row in map(json.loads, self.out.getvalue().splitlines()) if row["event"] == name]

    def test_native_takeover_and_delivery(self):
        original = native.dialogue.DB
        for fault in (None, "early"):
            self.verify(fault, ledger=True)
            report, = self.events("verified")
            self.assertEqual(report["task_version"], 3)
            self.assertEqual(report["task"], self.events("native_task")[0]["task"])
            self.assertTrue(report["retired_owner_blocked"])
            self.assertEqual(report["calls"], {"thread/start": 2, "turn/start": 2})
            self.assertEqual(report["deliveries"], 1)
            self.assertEqual(report["accepted_count"], 1)
            raw = (self.root / report["delivery"]).read_bytes()
            self.assertEqual(report["sha256"], native.digest(raw))
            self.assertEqual(json.loads(raw)["owner"], report["target"])
            self.assertEqual(native.dialogue.DB, original)
            for value in self.secrets:
                self.assertNotIn(value, self.out.getvalue())

    def test_native_line_input_and_oversize_preflight(self):
        self.verify(ledger=True, rows=40)
        self.assertEqual(self.events("batch")[0]["layout"], "lines")
        self.assertEqual(self.events("verified")[0]["rows"], 40)
        with self.assertRaisesRegex(ValueError, "input too long"):
            native.Batch(374000).preflight(SimpleNamespace(root=self.root, expect_window=475000))

    def test_native_independent_file_checks(self):
        original = native.write_once
        for field in ("terms", "owner", "result", "delivery_turn", "request"):
            def change(path, data):
                if field in data:
                    data[field] = [1, 39] if field == "terms" else uid()
                return original(path, data)
            with self.subTest(field=field), patch.object(native, "write_once", change), patch.object(
                    native.random, "choices", return_value="000" * 40 + "999" * 40), self.assertRaises(ValueError):
                self.verify(ledger=True)
            self.assertFalse(self.events("verified"))

    def test_native_invalid_or_missing_delivery_never_passes(self):
        for fault in ("changed", "answer", "omit", "overwrite", "ticket", "low-after-grant",
                      "early-answer", "double-answer"):
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                self.verify(fault, ledger=True)
            self.assertFalse(self.events("verified"))
            if fault not in ("overwrite", "double-answer"):
                self.assertFalse((self.root / "delivery.json").exists())

    def test_input_is_runtime_digits_and_instructions_once(self):
        text = check.prompt()
        prefix, digits, instructions = text.split("\n", 2)
        self.assertTrue(prefix and digits.isascii() and digits.isdigit())
        self.assertEqual(len(digits), 597_000)
        self.assertEqual(instructions, check.SEND)

    def test_no_model_or_marker_in_preflight_and_no_lower_threshold(self):
        self.verify(live=False)
        self.assertEqual(self.calls, ["initialize", "project/read", "hooks/list", "model/list"])
        self.assertFalse(list(self.root.iterdir()))
        with self.assertRaises(ValueError):
            self.verify(at=79)
        self.assertFalse(self.peers)

    def test_exact_threshold_two_exits_one_receipt_and_no_replay(self):
        self.verify()
        self.assertEqual([p.poll() for p in self.peers], [0, 0])
        result, = self.events("verified")
        self.assertEqual(result["calls"], {"thread/start": 2, "turn/start": 2})
        self.assertEqual(result["threshold"], 80)
        self.assertEqual(result["signals"], 1)
        self.assertEqual(result["approval_requests"], 0)
        self.assertNotIn("account/usage/read", self.calls)
        self.assertNotIn("thread/resume", self.calls)
        self.assertEqual(check.handoff.pending(self.root), {"action": "clear"})
        record, = self.root.glob("*.md")
        prefix, board, _ = check.dispatch.decode(record.read_bytes(), self.root, record.name)
        pending = json.loads(prefix)
        expected = pending["label"] + "/" + str(pending["terms"][0] + pending["terms"][1])
        self.assertEqual(check.app_server.digest(expected), result["result_sha256"])
        self.assertEqual(board["receipt"]["sha256"], result["checkpoint"])
        self.assertEqual(board["receipt"]["proof"], result["target_turn"])
        self.assertEqual(board["jobs"], {})
        for value in self.secrets:
            self.assertNotIn(value, self.out.getvalue())
        with self.assertRaises(FileExistsError), ExitStack() as scope:
            check.run(self.args, scope, self.launch)
        self.assertEqual(len(self.peers), 2)

    def test_first_hook_is_consumed_only_once_and_missing_stage_is_reported(self):
        self.verify("early")
        self.assertEqual(len(self.events("signal")), 1)
        self.assertEqual(self.events("verified")[0]["remaining"], 0)
        with self.assertRaises(ValueError):
            self.verify("missing")
        diagnostic, = self.events("missing_signal")
        self.assertEqual(diagnostic["hook_tail_bytes"], 2 * 1024 * 1024)
        self.assertEqual(diagnostic["audit"]["stage"], "turn")

    def test_no_reservation_with_a_missing_or_conflicting_witness(self):
        for fault in ("trust", "start", "approval", "batch", "compact", "window", "missing", "stale", "pre-start",
                      "foreign-hook", "late", "outdated", "low", "duplicate", "repeat-call", "namespace"):
            with self.subTest(fault=fault):
                with self.assertRaises(ValueError):
                    self.verify(fault)
                self.assertEqual(len(self.peers), 1)
                self.assertEqual(check.handoff.pending(self.root), {"action": "clear"})
                self.assertFalse(self.events("verified"))
                self.assertEqual(self.peers[0].poll(), 0)

    def test_newer_push_can_stop_but_never_restart_a_reserved_transfer(self):
        with self.assertRaises(ValueError):
            self.verify("low-after-grant")
        self.assertEqual(len(self.peers), 1)
        self.assertEqual(self.calls.count("thread/start"), 1)
        self.assertEqual(check.handoff.pending(self.root)["stage"], "reserved")
        self.assertFalse(self.events("verified"))
        self.verify("higher-after-grant")
        self.assertEqual(self.events("verified")[0]["signals"], 1)
        self.assertEqual(len(self.peers), 2)

    def test_no_unverified_receipt_or_result(self):
        for fault, turns, stage in (("end", 1, "reserved"), ("time", 1, "reserved"), ("extra", 1, "reserved"),
                                    ("exit-1", 1, "bound"), ("expired", 1, "bound"), ("changed", 2, "bound"),
                                    ("ticket", 2, "bound"), ("answer", 2, None), ("exit-2", 2, None)):
            with self.subTest(fault=fault):
                with self.assertRaises(ValueError):
                    self.verify(fault)
                self.assertEqual(self.calls.count("turn/start"), turns)
                self.assertEqual(check.handoff.pending(self.root).get("stage"), stage)
                self.assertFalse(self.events("verified"))
