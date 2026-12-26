"""Test protocol verification in isolation without using Codex or the network."""
from contextlib import redirect_stdout
from datetime import datetime, timezone
import importlib.util
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import Mock, patch
import uuid

if __package__:
    from .fixture_paths import shell_workspace
else:
    from fixture_paths import shell_workspace


SCRIPT = Path(__file__).resolve().parent / "verify_hooks.py"
SPEC = importlib.util.spec_from_file_location("verify_hooks", SCRIPT)
verifier = importlib.util.module_from_spec(SPEC)
with patch.object(sys, "path", sys.path.copy()), patch.dict(sys.modules):
    SPEC.loader.exec_module(verifier)
A, B = (str(uuid.uuid4()) for _ in range(2))


class VerificationTests(unittest.TestCase):
    def test_repository_driver_checks_the_actual_skill_scripts(self):
        expected = SCRIPT.parents[1] / "skills/continuum/scripts"
        self.assertEqual(Path(verifier.context_hook.__file__), expected / "context_hook.py")
        self.assertEqual(Path(verifier.handoff.__file__), expected / "handoff.py")
        self.assertFalse((expected / SCRIPT.name).exists())

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.host = verifier.HookCheck(None, self.root, str(uuid.uuid4()), "approved", 3)
        self.entry = dict(source="project", enabled=True, eventName="postToolUse",
                          sourcePath=str(self.root / ".codex/hooks.json"), command="approved",
                          handlerType="command", timeoutSec=5, trustStatus="trusted")
        self.log = io.StringIO()
        output = redirect_stdout(self.log)
        output.__enter__()
        self.addCleanup(output.__exit__, None, None, None)
        never = patch.object(verifier.handoff, "sample", side_effect=AssertionError("active sample"))
        never.start()
        self.addCleanup(never.stop)

    def initial(self):
        self.host.source = A
        self.host.seen[A] = set()
        self.started(A)
        self.host.act(A, "checkpoint", "")

    def started(self, sid):
        started = int(datetime.now(timezone.utc).timestamp())
        turn = dict(id=uuid.uuid4().hex, startedAt=started)
        message = dict(method="turn/started", params=dict(threadId=sid, turn=turn))
        self.host.cli = SimpleNamespace(stdout=io.StringIO(json.dumps(message) + "\n"))
        self.host.step()

    def push(self, used=300, window=10000, turn=None):
        usage = dict(last=dict(totalTokens=used), total=dict(totalTokens=98765), modelContextWindow=window)
        msg = dict(method="thread/tokenUsage/updated",
                   params=dict(threadId=A, turnId=turn or self.host.meters[A].turn, tokenUsage=usage))
        self.host.cli = SimpleNamespace(stdout=io.StringIO(json.dumps(msg) + "\n"))
        self.host.step()

    def signal(self):
        return verifier.handoff.record_hook(self.root, A, 3, {
            "action": "handoff", "used": 300, "window": 10000,
            "observed_at": datetime.now(timezone.utc).isoformat(),
        }, turn=self.host.meters[A].turn)

    def event(self, code, kind="context"):
        return dict(eventName="postToolUse", status="completed", durationMs=10,
                    handlerType="command", source="project", executionMode="sync",
                    entries=[dict(kind=kind, text="--from-hook " + code)])

    def test_dry_run_never_starts_a_thread(self):
        self.host.send = Mock()
        self.host.rpc = Mock(side_effect=[{}, {"data": [dict(hooks=[self.entry], errors=[])]},
                                          {"project": {"roots": [{"path": str(self.root)}]}}])
        self.host.run(False)
        self.assertEqual([c.args[0] for c in self.host.rpc.call_args_list],
                         ["initialize", "hooks/list", "project/read"])
        self.assertFalse(list(self.root.iterdir()))

    def test_passive_usage_event_is_diagnostic_only(self):
        self.initial()
        self.push(432, 1000)
        self.assertEqual(self.host.usage, (432, 1000))
        self.assertFalse(self.host.codes)
        with self.assertRaises(ValueError):
            self.host.act(A, "reserve", uuid.uuid4().hex)

    def test_model_routing_notice_is_diagnostic_only(self):
        self.initial()
        source, target = uuid.uuid4().hex, uuid.uuid4().hex
        event = dict(method="model/rerouted", params=dict(threadId=A, fromModel=source, toModel=target))
        self.host.cli = SimpleNamespace(stdout=io.StringIO(json.dumps(event) + "\n"))
        self.host.step()
        self.assertEqual(self.host.routing, {A: [(source, target)]})
        self.assertFalse(self.host.codes)

    def test_wrong_turn_cannot_match_or_reserve(self):
        self.initial()
        wrong = uuid.uuid4().hex
        code = verifier.handoff.record_hook(self.root, A, 3, dict(action="handoff", used=300, window=10000,
                    observed_at=datetime.now(timezone.utc).isoformat()), turn=wrong)
        data = dict(last=dict(totalTokens=300), modelContextWindow=10000)
        events = [dict(method="thread/tokenUsage/updated", params=dict(threadId=A, turnId=wrong, tokenUsage=data)),
                  dict(method="hook/completed", params=dict(threadId=A, turnId=wrong, run=self.event(code)))]
        self.host.cli = SimpleNamespace(stdout=io.StringIO("".join(json.dumps(e) + "\n" for e in events)))
        self.host.step()
        self.assertFalse(self.host.usage)
        with self.assertRaisesRegex(ValueError, "wrong hook turn"):
            self.host.step()
        self.assertFalse(self.host.codes)
        with self.assertRaisesRegex(ValueError, "different hook turn"):
            self.host.observe(A, self.event(code))
        self.assertFalse(self.host.reservation)
        self.assertNotIn(code, self.log.getvalue())

    def test_earlier_matching_push_cannot_corroborate_a_signal(self):
        self.initial()
        self.push()
        self.push(301)
        code = self.signal()
        with self.assertRaisesRegex(ValueError, "latest same-turn"):
            self.host.observe(A, self.event(code))
        self.assertFalse(self.host.codes)
        self.assertFalse(self.host.reservation)
        self.assertFalse(json.loads(self.log.getvalue().splitlines()[-1])["host_sample_match"])
        self.assertNotIn(code, self.log.getvalue())

    def test_missing_same_turn_push_cannot_be_repaired_after_signal(self):
        self.initial()
        self.push(turn=uuid.uuid4().hex)
        code = self.signal()
        with self.assertRaisesRegex(ValueError, "latest same-turn"):
            self.host.observe(A, self.event(code))
        self.assertIsNone(json.loads(self.log.getvalue().splitlines()[-1])["host_sample_match"])
        self.push()
        with self.assertRaisesRegex(ValueError, "no matching event"):
            self.host.act(A, "reserve", code)
        self.assertFalse(self.host.attempted)
        self.assertFalse(self.host.reservation)

    def test_invalid_update_cannot_leave_an_earlier_match_active(self):
        self.initial()
        self.push()
        with self.assertRaisesRegex(ValueError, "invalid context"):
            self.push(True)

    def test_compaction_invalidates_a_prior_push(self):
        self.initial()
        self.push()
        params = dict(threadId=A, turnId=self.host.meters[A].turn, item=dict(type="contextCompaction"))
        for method in ("item/started", "item/completed", "thread/compacted"):
            msg = dict(method=method, params=params)
            self.host.cli = SimpleNamespace(stdout=io.StringIO(json.dumps(msg) + "\n"))
            with self.assertRaisesRegex(ValueError, "compaction"):
                self.host.step()

    def test_conflicting_window_or_lower_count_after_signal_stops_relay(self):
        self.initial()
        self.push()
        self.host.observe(A, self.event(self.signal()))
        self.push(310)
        self.assertEqual(self.host.usage, (300, 10000))
        for used, window in [(300, 9000), (299, 10000)]:
            with self.assertRaisesRegex(ValueError, "signal no longer"):
                self.push(used, window)

    def test_unresolved_handoff_prevents_a_live_attempt(self):
        self.reserve()
        self.host.send = Mock()
        self.host.rpc = Mock(side_effect=[{}, {"data": [dict(hooks=[self.entry], errors=[])]},
                                          {"project": {"roots": [{"path": str(self.root)}]}}])
        self.host.new_thread = Mock()
        with self.assertRaisesRegex(ValueError, "unresolved"):
            self.host.run(True)
        self.host.new_thread.assert_not_called()

    def test_controller_checks_both_receipts_and_ledger_offline(self):
        host = self.host
        ids = iter((A, B))
        scope = dict(projectId=host.project, cwd=str(self.root), forkedFromId=None)

        def rpc(method, **params):
            if method in ("initialize", "thread/name/set"):
                return {}
            if method == "hooks/list":
                return {"data": [dict(hooks=[self.entry], errors=[])]}
            if method == "project/read":
                self.assertEqual(params["projectId"], host.project)
                return {"project": {"roots": [{"path": str(self.root)}]}}
            if method == "thread/start":
                sid = next(ids)
                self.assertEqual(params["sandbox"], "read-only")
                self.assertEqual(params["approvalPolicy"], "on-request")
                self.assertEqual(params["dynamicTools"], [verifier.tool_spec(sid == B)])
                return {"thread": dict(scope, id=sid, turns=[])}
            if method == "thread/read":
                self.assertFalse(params["includeTurns"])
                return {"thread": dict(scope, id=params["threadId"])}
            self.fail(method)

        def turn(sid, protocol):
            self.started(sid)
            if sid == B:
                self.assertTrue(protocol.startswith(verifier.RECEIVER_PROTOCOL + "\n"))
                return self.accept_and_confirm(sid, protocol)
            self.assertEqual((sid, protocol), (A, verifier.SENDER_PROTOCOL))
            host.act(A, "checkpoint", "")
            self.push(301)
            self.push()
            self.push()
            code = self.signal()
            host.observe(A, self.event(code))
            host.act(A, "reserve", code)
            for action in ("create_next", "receipt", "result"):
                host.act(A, action, "")
            host.done[A] = "completed"
            self.assertNotIn(code, self.log.getvalue())

        host.send = Mock()
        host.rpc = Mock(side_effect=rpc)
        host.turn = turn
        with patch.object(verifier.subprocess, "Popen", side_effect=AssertionError("external process")):
            host.run(True)
        self.assertEqual([c.kwargs["threadId"] for c in host.rpc.call_args_list
                          if c.args[0] == "thread/read"], [A, B])
        final = json.loads(self.log.getvalue().splitlines()[-1])
        self.assertEqual((final["event"], final["signals"]), ("verified", 1))
        self.assertEqual(final["host_sample_count"], 3)
        self.assertIs(final["host_sample_match"], True)
        self.assertNotIn(host.reservation["ticket"], self.log.getvalue())

    def test_require_exact_scope_and_single_enabled_command(self):
        for override in [dict(enabled=False), dict(command="changed"), dict(trustStatus="modified"),
                         {"async": True}, dict(matcher="^Bash$"), dict(timeoutSec=1), dict(handlerType="agent"),
                         dict(source="user"), dict(eventName="stop"), dict(sourcePath="elsewhere")]:
            with self.assertRaises(ValueError):
                verifier.check_hook(dict(hooks=[dict(self.entry, **override)], errors=[]), self.root, "approved")
        for entry in [dict(hooks=[self.entry]*2, errors=[]), dict(hooks=[self.entry], errors=["bad"])]:
            with self.assertRaises(ValueError):
                verifier.check_hook(entry, self.root, "approved")

    def test_reviewed_path_uses_the_same_quoting_as_the_installed_script(self):
        with shell_workspace() as home:
            root = Path(home).resolve()
            with self.assertRaises(ValueError):
                verifier.checked_command(root, self.host.at, root.parent)
            for name in (uuid.uuid4().hex, "运行 脚本"):
                folder = root / name
                folder.mkdir()
                for member in ("context_hook.py", "context_meter.py", "handoff.py"):
                    shutil.copyfile(verifier.SCRIPTS / member, folder / member)
                actual = verifier.checked_command(root, self.host.at, folder)
                emitted = subprocess.check_output(
                    [sys.executable, "-I", "-B", "-S", folder / "context_hook.py", "--print-config",
                     "--project", root, "--at", str(self.host.at), "--audit"], cwd=root, timeout=10)
                self.assertEqual(actual, json.loads(emitted)["hooks"]["PostToolUse"][0]["hooks"][0]["command"])
                (folder / "handoff.py").write_bytes(uuid.uuid4().bytes)
                with self.assertRaisesRegex(ValueError, "different scripts"):
                    verifier.checked_command(root, self.host.at, folder)

    def test_unique_project_can_be_discovered_without_a_sidebar_id(self):
        item = {"id": "lab", "roots": [{"path": str(self.root)}]}
        other = {"id": "parent", "roots": [{"path": str(self.root.parent)}, *item["roots"]]}
        rpc = Mock(side_effect=[{"data": [other], "nextCursor": "more"}, {"data": [item]}])
        self.assertEqual(verifier.find_project(rpc, self.root), "lab")
        for wrong in [[], [other]]:
            with self.assertRaisesRegex(ValueError, "no exact App Server root"):
                verifier.find_project(Mock(return_value={"data": wrong}), self.root)
        with self.assertRaisesRegex(ValueError, "multiple App Server projects"):
            verifier.find_project(Mock(return_value={"data": [item, dict(item, id="second")]}), self.root)
        with self.assertRaises(ValueError):
            verifier.find_project(Mock(return_value={"data": [], "nextCursor": "same"}), self.root)

    def test_missing_warning_only_wrong_code_and_repeat(self):
        self.initial()
        self.push()
        code = self.signal()
        for step in range(3):
            with self.assertRaises(ValueError):
                self.host.act(A, "reserve", code if step < 2 else "bad")
            if step == 0:
                self.host.observe(A, self.event(code, "warning"))
            elif step == 1:
                self.host.observe(A, self.event(code))
        self.assertEqual(self.host.act(A, "reserve", code)["trigger"], "PostToolUse")
        self.assertNotIn(code, self.log.getvalue())
        with self.assertRaises(ValueError):
            self.host.observe(A, self.event(code))
        with self.assertRaises(ValueError):
            self.host.observe(B, self.event(code))

    def test_cold_start_allows_one_readback_without_generating_a_signal(self):
        self.initial()
        before = self.host.record.read_bytes()
        result = self.host.act(A, "readback", "")
        self.assertEqual(result["sha256"], self.host.verify_record())
        self.assertEqual(self.host.record.read_bytes(), before)
        self.assertFalse(self.host.codes)
        with self.assertRaises(ValueError):
            self.host.act(A, "readback", "")
        with self.assertRaises(ValueError):
            self.host.act(A, "reserve", uuid.uuid4().hex)
        self.push()
        code = self.signal()
        self.host.observe(A, self.event(code))
        self.assertEqual(self.host.act(A, "reserve", code)["action"], "create_once")

    def test_fail_closed_on_tool_or_host_errors(self):
        self.initial()
        self.host.cli = SimpleNamespace(stdin=io.StringIO(), stdout=io.StringIO(
            json.dumps(dict(id=1, method="item/commandExecution/requestApproval", params=dict(threadId=A)))+"\n"))
        with self.assertRaises(ValueError):
            self.host.step()
        self.assertIn("error", json.loads(self.host.cli.stdin.getvalue()))
        with self.assertRaises(ValueError):
            self.host.act(A, "create_next", "")
        with self.assertRaises(ValueError):
            self.host.act(A, "confirm", "")
        with self.assertRaises(ValueError):
            self.host.observe(A, dict(eventName="postToolUse", status="failed"))

    def reserve(self):
        self.initial()
        self.push()
        code = self.signal()
        self.host.observe(A, self.event(code))
        self.assertEqual(self.host.act(A, "reserve", code)["action"], "create_once")
        return self.host.reservation["ticket"], code

    def accept_and_confirm(self, sid, task):
        ticket = json.loads(task.splitlines()[-1])["ticket"]
        self.assertEqual(sid, B)
        self.assertEqual(verifier.handoff.update(self.root, A, ticket, "status")["action"], "bound")
        self.host.seen[B] = set()
        with self.assertRaises(ValueError):
            self.host.act(B, "confirm", "")
        with self.assertRaises(ValueError):
            self.host.act(B, "accept", uuid.uuid4().hex)
        self.assertEqual(self.host.act(B, "accept", ticket)["action"], "accepted")
        self.host.act(B, "confirm", "")
        with self.assertRaises(ValueError):
            self.host.act(B, "confirm", "")
        self.host.done[B] = "completed"

    def bound(self):
        ticket, code = self.reserve()
        self.host.new_thread = Mock(return_value=B)
        self.host.turn = Mock(side_effect=self.accept_and_confirm)
        self.host.act(A, "create_next", "")
        self.assertNotIn(code, self.host.turn.call_args.args[1])
        return ticket, code

    def test_one_child_bind_before_accept_and_readback(self):
        ticket, code = self.bound()
        with self.assertRaises(ValueError):
            self.host.act(A, "create_next", "")
        self.host.new_thread.assert_called_once_with(True)
        with self.assertRaises(ValueError):
            self.host.act(A, "result", "")
        status = self.host.act(A, "receipt", "")
        self.assertEqual(status["action"], "accepted")
        self.assertEqual(status["sha256"], self.host.verify_record())
        self.assertTrue(self.host.act(A, "result", "")["verified"])
        actual = verifier.handoff.update(self.root, A, ticket, "status")
        self.assertEqual(json.loads(self.host.result.read_bytes()), actual)
        for value in (code, ticket):
            self.assertNotIn(value, self.log.getvalue())
        self.assertNotIn(code, self.host.record.read_text("utf-8"))

    def test_cannot_supply_free_form_contents(self):
        self.host.source = A
        self.host.seen[A] = set()
        with self.assertRaises(ValueError):
            self.host.act(A, "checkpoint", uuid.uuid4().hex)
        self.assertFalse(list(self.root.iterdir()))
        self.reserve()
        with self.assertRaises(ValueError):
            self.host.act(A, "create_next", uuid.uuid4().hex)
        self.assertFalse(self.host.attempted)

    def test_check_detects_changed_checkpoint_before_creation(self):
        self.reserve()
        self.host.record.write_bytes(uuid.uuid4().bytes)
        self.host.new_thread = Mock()
        with self.assertRaises(ValueError):
            self.host.act(A, "create_next", "")
        self.host.new_thread.assert_not_called()

    def test_result_requires_matching_receipt_and_unchanged_checkpoint(self):
        self.bound()
        self.host.act(A, "receipt", "")
        for member in (self.host.result, self.host.record):
            with self.subTest(member=member.name):
                original = member.read_bytes()
                member.write_bytes(original + b" ")
                with self.assertRaises(ValueError):
                    self.host.act(A, "result", "")
                member.write_bytes(original)
        self.assertTrue(self.host.act(A, "result", "")["verified"])

    def test_ascii_only_status_is_portable(self):
        verifier.log("test", text="核验 − 状态")
        self.log.getvalue().encode("ascii")
        self.assertIn("−", json.loads(self.log.getvalue())["text"])


if __name__ == "__main__":
    unittest.main()
