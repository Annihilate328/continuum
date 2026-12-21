"""Two disposable Python protocol peers. No model, login, configured Hook or Codex process."""
from contextlib import ExitStack, redirect_stdout
from datetime import datetime, timezone
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import uuid

with patch.object(sys, "path", [str(Path(__file__).resolve().parent), *sys.path]), patch.dict(sys.modules):
    import verify_takeover as check
    import verify_context
    import dispatch
    from fixture_paths import shell_workspace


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

    def notice(sid, turn, *records):
        home = root / "offline"
        path = home / "sessions/2025/02/01" / f"rollout-2025-02-01T12-00-00-{sid}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("ab") as stream:
            for payload in records:
                entry = dict(type="event_msg", timestamp=datetime.now(timezone.utc).isoformat(), payload=payload)
                stream.write(json.dumps(entry).encode() + b"\n")
        fields = dict(hook_event_name="PostToolUse", session_id=sid, turn_id=turn,
                      cwd=str(root), transcript_path=str(path))
        with patch.dict(os.environ, CODEX_HOME=str(home)), patch.dict(sys.modules, handoff=check.handoff):
            return check.context_hook.project_notice(fields, root, args.at, True)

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
            start = dict(type="task_started", turn_id=turn)
            info = dict(last_token_usage=dict(total_tokens=args.at), model_context_window=100,
                        total_token_usage=dict(total_tokens=args.at))
            if prompt == check.RECOVER:
                yield "readback", "record", ""
                # An unchanged usage report in a new turn cannot renew the old code.
                assert notice(sid, turn, start, dict(type="token_count", info=info)) is None
                assert check.handoff.health(root, sid)["stage"] == "replay"
                event("hook/completed", threadId=sid, turnId=turn,
                      run=dict(eventName="postToolUse", status="completed", source="project",
                               handlerType="command", executionMode="sync", entries=[]))
                yield "readback", "workers", ""
                info["total_token_usage"]["total_tokens"] += args.at
                result = notice(sid, turn, dict(type="token_count", info=info))
            else:
                yield "checkpoint", "", ""
                assert notice(sid, turn, start) is None
                assert check.handoff.health(root, sid)["stage"] == "awaiting_count"
                event("hook/completed", threadId=sid, turnId=turn,
                      run=dict(eventName="postToolUse", status="completed", source="project",
                               handlerType="command", executionMode="sync", entries=[]))
                yield "readback", "", ""
                result = notice(sid, turn, dict(type="token_count", info=info))
            context = result["hookSpecificOutput"]["additionalContext"]
            if args.omit:
                return
            run = dict(eventName="postToolUse", status="completed", source="project", handlerType="command",
                       executionMode="sync", entries=[dict(kind="context", text=context)])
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
                  tokenUsage=dict(last=dict(data, inputTokens=args.at, totalTokens=args.at),
                                  total=data, modelContextWindow=100))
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
                finish(sid, turn, nonce + "\r\n" + value + "\r\n")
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

    def test_resume_prepared_controller_and_no_extra_threads(self):
        self.relay(False, prepared=True)

    def relay(self, recover, prepared=False):
        with shell_workspace() as work, ExitStack() as stack, patch.dict(sys.modules, dispatch=dispatch):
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
            if prepared:
                sid, prior, provider = uid(), uid(), uid()
                total = dict(inputTokens=4, outputTokens=0, totalTokens=4, reasoningOutputTokens=0,
                             cachedInputTokens=0)
                with redirect_stdout(StringIO()):
                    source = SimpleNamespace(**vars(args), model=args.lead)
                    digest = verify_context.prepare(source, dict(thread=sid, turn=prior, total=total), provider)
                args.after_context = sid, prior, digest
                (args.root / sid).write_text(json.dumps(dict(provider=provider, model=args.lead, turn=prior,
                                                           control=True, count=4)))
            if recover:
                with redirect_stdout(StringIO()), ExitStack() as stopped, self.assertRaises(ValueError):
                    check.run(args, stopped, launch)
                self.assertEqual(len(spawned), 1)
                self.assertEqual(spawned[0].poll(), 0)
                name, = args.root.glob("*.md")
                old = dispatch.process(args.root, name.name)
                self.assertTrue(old["frozen"])
                self.assertEqual(check.handoff.pending(args.root)["action"], "clear")
                with self.assertRaises(FileExistsError):
                    check.claim(args.root, None)
                sid = old["board"]["owner"]
                args.recover = (name.name, old["sha256"], sid, json.loads((args.root / sid).read_text())["turn"])
            with redirect_stdout(output):
                check.run(args, stack, launch)
                stack.close()
            events = [json.loads(line) for line in output.getvalue().splitlines()]
            self.assertEqual(len(spawned), 3 if recover else 2)
            self.assertEqual(spawned[-2].poll(), 0)
            self.assertNotEqual(spawned[-2].pid, spawned[-1].pid)
            done, = [e for e in events if e["event"] == "verified"]
            self.assertEqual([e["status"] for e in events if e["event"] == "exit"], [0, 0])
            self.assertIs(done["predates_turn"], False)
            self.assertGreaterEqual(done["sample_age_seconds"], 0)
            self.assertEqual(done["calls"]["thread/start"], 1 if recover else 3 if prepared else 4)
            self.assertEqual(done["totals"]["turns"], 4 if recover else 6)
            covered = 3 if recover else 5 if prepared else 6
            self.assertEqual(done["totals"]["attributed"], covered)
            self.assertEqual(done["totals"]["tokens"]["totalTokens"], 3 if recover else 6)
            self.assertTrue(done["host_sample_match"])
            self.assertEqual(done["source_hooks"], 2)
            self.assertEqual(done["signals"], 1)
            self.assertEqual(done["candidates"], 1)
            self.assertEqual(done["target_candidates"], 0)
            self.assertNotEqual(done["checkpoint"], done["sha256"])
            name, = args.root.glob("*.md")
            state = dispatch.process(args.root, name.name)
            self.assertEqual(done["sha256"], state["sha256"])
            self.assertEqual(state["board"]["usage"]["turns"], 4)
            self.assertEqual(len(state["board"]["jobs"]), 2)
            self.assertEqual(len([j for j in state["board"]["jobs"].values() if "parent" in j]), 1)
            with self.assertRaises(FileExistsError):
                check.claim(args.root, None)
            source = next(e["thread"] for e in events if e["event"] == "source")
            with self.assertRaisesRegex(ValueError, "reserved"):
                check.claim(args.root, (name.name, done["checkpoint"], source, uid()))


if __name__ == "__main__":
    peer(SimpleNamespace(**json.loads(sys.argv[1])))
