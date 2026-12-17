"""Two disposable Python protocol peers. No model, login, configured Hook or Codex process."""
from contextlib import ExitStack, redirect_stdout
from datetime import datetime, timedelta, timezone
from io import StringIO
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import uuid

with patch.object(sys, "path", [str(Path(__file__).resolve().parent), *sys.path]), patch.dict(sys.modules):
    import verify_takeover as check
    import dispatch


def uid():
    return str(uuid.uuid4())


def peer(args):
    root = Path.cwd()
    loaded = set()
    pending = {}
    sequence = 0
    command = check.checked_command(root, args.at)

    def send(**msg):
        print(json.dumps(msg), flush=True)

    def event(method, **fields):
        send(method=method, params=fields)

    def metadata(sid):
        state = json.loads((root / sid).read_text())
        return dict(id=sid, cwd=str(root), sessionId=sid, projectId=args.project_id, ephemeral=False,
                    modelProvider=state["provider"], status=dict(type="idle" if sid in loaded else "notLoaded"),
                    turns=[])

    def flow(sid, turn, prompt):
        if "ticket=" in prompt:
            state = yield "take", "", prompt.split("ticket=")[-1]
            parent, = [j["id"] for j in state["jobs"] if not j["parent"]]
            leaf, = [j["id"] for j in state["jobs"] if j["parent"] == parent]
            for key in parent, leaf:
                yield "reconnect", key, ""
            for key in leaf, parent:
                result = yield "wake", key, ""
                yield "accept", key, result["proof"]
        else:
            if prompt == check.RECOVER:
                yield "readback", "record", ""
                yield "readback", "workers", ""
            else:
                yield "checkpoint", "", ""
                yield "readback", "", ""
            sampled = datetime.now(timezone.utc)
            if prompt == check.RECOVER:
                sampled -= timedelta(minutes=1)
            data = dict(action="handoff", used=args.at, window=100, observed_at=sampled.isoformat())
            code = check.handoff.record_hook(root, sid, args.at, data, audit=True, turn=turn)
            if args.omit:
                return
            run = dict(eventName="postToolUse", status="completed", source="project", handlerType="command",
                       executionMode="sync", entries=[dict(kind="context", text="--from-hook " + code)])
            event("hook/completed", threadId=sid, turnId=turn, run=run)

    def finish(sid, turn, result):
        event("item/completed", threadId=sid, turnId=turn,
              item=dict(type="agentMessage", phase="final_answer", text=result))
        event("turn/completed", threadId=sid, turn=dict(id=turn, status="completed"))

    def step(sid, turn, iterator, reply=None):
        nonlocal sequence
        try:
            action, key, value = iterator.send(reply)
        except StopIteration:
            finish(sid, turn, uid())
            return
        sequence += 1
        pending[sequence] = sid, turn, iterator
        send(id=sequence, method="item/tool/call", params=dict(threadId=sid, turnId=turn, tool="continuity_check",
             arguments=dict(action=action, id=key, value=value)))

    for line in sys.stdin:
        msg = json.loads(line)
        if "method" not in msg:
            step(*pending.pop(msg["id"]), msg["result"]["structuredContent"])
            continue
        op, p = msg["method"], msg["params"]
        if "id" not in msg:
            assert op == "initialized"
            continue
        sid = p.get("threadId")
        path = root / sid if sid else None
        result = {}
        if op == "project/read":
            result = dict(project=dict(id=args.project_id, roots=[dict(path=str(root))]))
        elif op == "model/list":
            result = dict(data=[dict(model=m, hidden=False, supportedReasoningEfforts=[
                dict(reasoningEffort=args.effort)]) for m in (args.worker, args.lead)])
        elif op == "hooks/list":
            hook = dict(eventName="postToolUse", source="project", enabled=True, handlerType="command",
                        sourcePath=str(root / ".codex/hooks.json"), command=command,
                        trustStatus="trusted", timeoutSec=5)
            result = dict(data=[dict(hooks=[hook], errors=[])])
        elif op == "thread/loaded/list":
            result = dict(data=list(loaded))
        elif op in ("thread/start", "thread/resume"):
            if op == "thread/start":
                sid = uid()
                path = root / sid
                path.write_text(json.dumps(dict(provider=uid(), model=p["model"], control=bool(p.get("dynamicTools")))))
            else:
                assert p["excludeTurns"] and path.exists()
            loaded.add(sid)
            result = dict(thread=metadata(sid), sandbox=dict(type="readOnly"),
                          approvalPolicy="on-request", model=json.loads(path.read_text())["model"])
        elif op == "thread/read":
            assert not p["includeTurns"]
            result = dict(thread=metadata(sid))
        elif op == "thread/turns/list":
            assert p["itemsView"] == "notLoaded" and p["limit"] == 1
            result = dict(data=[dict(id=json.loads(path.read_text())["turn"], status="completed", items=[])])
        elif op == "turn/start":
            assert sid in loaded
            turn = uid()
            prompt = p["input"][0]["text"]
            state = json.loads(path.read_text())
            state.update(turn=turn, count=state.get("count", 0) + 1)
            path.write_text(json.dumps(state))
            send(id=msg["id"], result=dict(turn=dict(id=turn, status="inProgress")))
            event("turn/started", threadId=sid, turn=dict(id=turn, startedAt=int(datetime.now(timezone.utc).timestamp())))
            n = args.at * state["count"]
            data = dict(totalTokens=n, inputTokens=n, outputTokens=0, cachedInputTokens=0, reasoningOutputTokens=0)
            event("thread/tokenUsage/updated", threadId=sid, turnId=turn,
                  tokenUsage=dict(last=data, total=data, modelContextWindow=100))
            if state["control"]:
                step(sid, turn, flow(sid, turn, prompt))
            else:
                header, body = prompt.split("\n", 1)
                assert "委派" in header and not any(word in body for word in ("委派", "下级", "转派"))
                nonce = header.split()[-1]
                value = prompt.split()[-1]
                if "saved" in state:
                    assert state["saved"] not in prompt
                    value = state["saved"] + "/" + value
                else:
                    state["saved"] = value
                    path.write_text(json.dumps(state))
                finish(sid, turn, nonce + "\n" + value)
            continue
        elif op == "account/usage/read":
            assert set(p) == {"threadId"}
            state = json.loads(path.read_text())
            n = args.at * state["count"]
            result = dict(threadUsage=dict(threadId=sid, estimatedUsageCreditsMicros=n, groups=[
                dict(model=state["model"], reasoningEffort=args.effort, totalTokens=n)]))
        else:
            assert op == "initialize"
        send(id=msg["id"], result=result)
    assert not pending


class TakeoverTests(unittest.TestCase):
    def test_two_peer_processes(self):
        self.relay(False)

    def test_exit_before_reservation_reuses_frozen_workers(self):
        self.relay(True)

    def relay(self, recover):
        with tempfile.TemporaryDirectory() as work, ExitStack() as stack, patch.dict(sys.modules, dispatch=dispatch):
            args = SimpleNamespace(root=Path(work).resolve(), codex=None, project_id=uid(), at=1,
                                   lead=uid(), worker=uid(), effort=uid(), usage=True, hook_dir=None, live=True)
            spawned = []

            def launch(exe, root):
                options = {k: v for k, v in vars(args).items() if k in ("project_id", "at", "lead", "worker", "effort")}
                options["omit"] = recover and not spawned
                proc = subprocess.Popen([sys.executable, "-I", "-B", "-S", str(Path(__file__).resolve()),
                                         json.dumps(options)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        text=True, encoding="utf8", cwd=root)
                spawned.append(proc)
                return proc

            output = StringIO()
            if recover:
                with ExitStack() as stopped, redirect_stdout(StringIO()), self.assertRaises(ValueError):
                    check.run(args, stopped, launch)
                self.assertEqual(len(spawned), 1)
                self.assertEqual(spawned[0].poll(), 0)
                name, = args.root.glob("*.md")
                old = dispatch.process(args.root, name.name)
                self.assertTrue(old["frozen"])
                self.assertEqual(check.handoff.pending(args.root)["action"], "clear")
                sid = old["board"]["owner"]
                args.recover = (name.name, old["sha256"], sid, json.loads((args.root / sid).read_text())["turn"])
            with redirect_stdout(output):
                check.run(args, stack, launch)
            events = [json.loads(line) for line in output.getvalue().splitlines()]
            self.assertEqual(len(spawned), 3 if recover else 2)
            self.assertEqual(spawned[-2].poll(), 0)
            self.assertNotEqual(spawned[-2].pid, spawned[-1].pid)
            done = events[-1]
            self.assertEqual(done["event"], "verified")
            self.assertIs(done["predates_turn"], recover)
            self.assertGreaterEqual(done["sample_age_seconds"], 0)
            self.assertEqual(done["calls"]["thread/start"], 1 if recover else 4)
            self.assertEqual(done["totals"]["turns"], 4 if recover else 6)
            self.assertEqual(done["totals"]["attributed"], 3 if recover else 6)
            self.assertEqual(done["totals"]["tokens"]["totalTokens"], 3 if recover else 6)
            if not recover:
                self.assertTrue(done["host_sample_match"])
            self.assertNotEqual(done["checkpoint"], done["sha256"])
            name, = args.root.glob("*.md")
            state = dispatch.process(args.root, name.name)
            self.assertEqual(done["sha256"], state["sha256"])
            self.assertEqual(state["board"]["usage"]["turns"], 4)
            self.assertEqual(len(state["board"]["jobs"]), 2)
            self.assertEqual(len([j for j in state["board"]["jobs"].values() if "parent" in j]), 1)


if __name__ == "__main__":
    peer(SimpleNamespace(**json.loads(sys.argv[1])))
