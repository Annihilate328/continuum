"""The portable drill's failure cases, without Codex, network or a real project."""
from contextlib import redirect_stdout
from datetime import datetime, timezone
import importlib.util
import io
import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import Mock, patch
import uuid


SCRIPT = Path(__file__).resolve().parents[1] / "skills/personal-workflow/scripts/verify_hooks.py"
SPEC = importlib.util.spec_from_file_location("verify_hooks", SCRIPT)
drill = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(drill)
A, B = (str(uuid.uuid4()) for _ in range(2))


class VerificationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.host = drill.Drill(None, self.root, "demo", "approved", 3)
        self.entry = dict(source="project", enabled=True, eventName="postToolUse",
                          sourcePath=str(self.root / ".codex/hooks.json"), command="approved",
                          trustStatus="trusted")
        self.log = io.StringIO()
        output = redirect_stdout(self.log)
        output.__enter__()
        self.addCleanup(output.__exit__, None, None, None)
        never = patch.object(drill.handoff, "sample", side_effect=AssertionError("active sample"))
        never.start()
        self.addCleanup(never.stop)

    def initial(self):
        self.host.source = A
        self.host.seen[A] = set()
        for action in ("rules", "roster"):
            self.host.act(A, action, "")
        self.host.act(A, "checkpoint", "规则已复核，交出写入权。")

    def signal(self):
        return drill.handoff.record_hook(self.root, A, 3, {
            "action": "handoff", "used": 300, "window": 10000,
            "observed_at": datetime.now(timezone.utc).isoformat(),
        })

    def event(self, code, kind="context"):
        return dict(eventName="postToolUse", status="completed", durationMs=10,
                    entries=[dict(kind=kind, text="--from-hook " + code)])

    def test_dry_run_never_starts_a_thread(self):
        self.host.send = Mock()
        self.host.rpc = Mock(side_effect=[{}, {"data": [dict(hooks=[self.entry], errors=[])]},
                                          {"project": {"roots": [{"path": str(self.root)}]}}])
        self.host.run(False)
        self.assertEqual([c.args[0] for c in self.host.rpc.call_args_list],
                         ["initialize", "hooks/list", "project/read"])
        self.assertFalse(list(self.root.iterdir()))

    def test_require_exact_scope_and_single_enabled_command(self):
        for override in [dict(enabled=False), dict(command="changed"), dict(trustStatus="modified"),
                         dict(source="user"), dict(eventName="stop"), dict(sourcePath="elsewhere")]:
            with self.assertRaises(ValueError):
                drill.check_hook(dict(hooks=[dict(self.entry, **override)], errors=[]), self.root, "approved")
        for entry in [dict(hooks=[self.entry]*2, errors=[]), dict(hooks=[self.entry], errors=["bad"])]:
            with self.assertRaises(ValueError):
                drill.check_hook(entry, self.root, "approved")

    def test_unique_project_can_be_discovered_without_a_sidebar_id(self):
        item = {"id": "lab", "roots": [{"path": str(self.root)}]}
        other = {"id": "parent", "roots": [{"path": str(self.root.parent)}, *item["roots"]]}
        rpc = Mock(side_effect=[{"data": [other], "nextCursor": "more"}, {"data": [item]}])
        self.assertEqual(drill.find_project(rpc, self.root), "lab")
        for wrong in [[], [other]]:
            with self.assertRaisesRegex(ValueError, "no exact App Server root"):
                drill.find_project(Mock(return_value={"data": wrong}), self.root)
        with self.assertRaisesRegex(ValueError, "multiple App Server projects"):
            drill.find_project(Mock(return_value={"data": [item, dict(item, id="second")]}), self.root)
        with self.assertRaises(ValueError):
            drill.find_project(Mock(return_value={"data": [], "nextCursor": "same"}), self.root)

    def test_missing_warning_only_wrong_code_and_repeat(self):
        self.initial()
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

    def test_fail_closed_on_tool_or_host_errors(self):
        self.initial()
        self.host.cli = SimpleNamespace(stdin=io.StringIO(), stdout=io.StringIO(
            json.dumps(dict(id=1, method="item/commandExecution/requestApproval", params=dict(threadId=A)))+"\n"))
        with self.assertRaises(ValueError):
            self.host.step()
        self.assertIn("error", json.loads(self.host.cli.stdin.getvalue()))
        with self.assertRaises(ValueError):
            self.host.act(A, "create_next", "no permission")
        with self.assertRaises(ValueError):
            self.host.act(A, "deliver", "{}")
        with self.assertRaises(ValueError):
            self.host.observe(A, dict(eventName="postToolUse", status="failed"))

    def test_one_child_bind_before_accept_and_readback(self):
        self.initial()
        code = self.signal()
        self.host.observe(A, self.event(code))
        ticket = self.host.act(A, "reserve", code)["ticket"]
        data = dict(ticket=ticket, attendees=4, seats=6, room="中厅", next="先查旧预约")
        def accept(sid, task):
            self.assertEqual(sid, B)
            self.assertNotIn(code, task)
            self.assertEqual(drill.handoff.update(self.root, A, ticket, "status")["action"], "bound")
            self.host.seen[B] = set()
            with self.assertRaises(ValueError):
                self.host.act(B, "accept", ticket)
            for action in ("rules", "roster", "checkpoint"):
                self.host.act(B, action, "")
            self.assertEqual(self.host.act(B, "accept", ticket)["action"], "accepted")
            self.host.act(B, "deliver", json.dumps(data))
            with self.assertRaises(ValueError):
                self.host.act(B, "deliver", json.dumps(data))
            self.host.done[B] = "completed"
        self.host.new_thread = Mock(return_value=B)
        self.host.turn = accept
        self.host.act(A, "create_next", "核对名单，仅写建议")
        with self.assertRaises(ValueError):
            self.host.act(A, "create_next", "again")
        self.host.new_thread.assert_called_once_with(True)
        self.assertEqual(self.host.act(A, "receipt", "")["action"], "accepted")
        self.assertEqual(self.host.act(A, "result", ""), data)
        for key in data:
            with self.assertRaises(ValueError):
                drill.check_result({**data, key: None}, ticket)

    def test_ascii_only_status_is_portable(self):
        drill.log("test", text="降幅 −37.5%，下一步")
        self.log.getvalue().encode("ascii")
        self.assertIn("−", json.loads(self.log.getvalue())["text"])


if __name__ == "__main__":
    unittest.main()
