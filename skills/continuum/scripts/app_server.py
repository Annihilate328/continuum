"""Start or wake an authorized, persistent read-only worker on the same local Codex project."""
import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
from threading import Timer

if sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import dispatch
import usage

require = dispatch.require
thread_id = dispatch.handoff.thread_id


class Refused(ValueError):
    pass


class Client:
    """One owner of an App Server stdio connection. No background listener or global changes."""

    def __init__(self, child, root, *, billing=False):
        self.child, self.root, self.billing = child, root, billing
        self.seq, self.responses, self.turns = 0, {}, {}
        self.approvals = 0

    def initialize(self):
        self.rpc("initialize", clientInfo=dict(name="continuum", version="1"),
                 capabilities=dict(experimentalApi=True))
        self.send(dict(method="initialized", params={}))

    def send(self, message):
        self.child.stdin.write(json.dumps(message) + "\n")
        self.child.stdin.flush()

    def rpc(self, method, **params):
        self.seq += 1
        number = self.seq
        self.send(dict(method=method, id=number, params=params))
        while number not in self.responses:
            self.step()
        reply = self.responses.pop(number)
        if "result" not in reply:
            raise Refused(method)
        return reply["result"]

    def request(self, message):
        self.approvals += 1
        self.send(dict(id=message["id"], error=dict(code=-32601, message="no authority for this request")))
        raise dispatch.Blocked("host request outside scope, stop and review")

    def event(self, method, params):
        sid = params.get("threadId")
        current = self.turns.get(sid)
        if not current:
            return
        if "end" in current:
            require(method not in ("turn/started", "turn/completed", "hook/completed"),
                    "unexpected notification after turn completion")
            return
        meter = current["meter"]
        if method == "turn/started":
            require(meter.turn is None, "unexpected second turn start")
        meter.feed(method, params)
        if method == "turn/started" and "response" in current:
            meter.bind(current.pop("response"))
        transfer = current.get("transfer")
        if current.get("watch_hook") and meter.turn:
            _watch_window(current, method, params)
            if method == "hook/completed" and transfer:
                transfer.on_hook(params)
        if method == "item/completed" and meter.turn and params.get("turnId") == meter.turn:
            item = params["item"]
            if item["type"] == "agentMessage" and item.get("phase") in (None, "final_answer"):
                current["answer"] = item["text"]
        if method == "turn/completed":
            end = params["turn"]
            require(meter.turn and end["id"] == meter.turn
                    and (end["status"] != "completed" or end.get("error") is None),
                    "missing or conflicting host turn notifications")
            current["end"] = end
            if transfer:
                transfer.completed = end["status"] == "completed"

    def step(self):
        raw = self.child.stdout.readline()
        require(raw, "connection closed, verify previous action")
        message = json.loads(raw)
        if "method" not in message:
            self.responses[message["id"]] = message
        elif "id" in message:
            self.request(message)
        else:
            self.event(message["method"], message.get("params") or {})

    def run_turn(self, sid, prompt, *, previous=None, fresh=False, watch_hook=False, **options):
        require(sid not in self.turns and thread_id(sid), "one active turn per worker")
        meter = usage.TurnMeter(sid, previous, fresh=fresh)
        current = self.turns[sid] = dict(meter=meter, watch_hook=watch_hook)
        try:
            turn = self.rpc("turn/start", threadId=sid, input=[dict(type="text", text=prompt)],
                            **options)["turn"]
            # An RPC response can also acknowledge input added to an existing turn.
            # Only a real start notification opens the turn for work or transfer.
            if meter.turn:
                meter.bind(turn)
            else:
                current["response"] = dict(id=turn["id"], startedAt=turn.get("startedAt"))
            while "end" not in current:
                self.step()
            require(turn["id"] == meter.turn, "wrong host turn")
            billing = None
            if self.billing:
                try:
                    billing = self.rpc("account/usage/read", threadId=sid)
                except Refused:
                    pass  # Accounting is optional and never justifies repeating a turn.
            checkpoint, sample = meter.finish(current["end"], billing)
            sample["comparison"] = usage.compare(options, sample)
            return checkpoint, sample, current.get("answer", "")
        finally:
            del self.turns[sid]

    def project(self, project):
        meta = self.rpc("project/read", projectId=thread_id(project))["project"]
        require(meta["id"] == project and meta["roots"] == [dict(path=str(self.root))],
                "check the exact local project")

    def latest(self, sid):
        page = self.rpc("thread/turns/list", threadId=sid, sortDirection="desc",
                        itemsView="notLoaded", limit=1)
        if not page["data"]:
            return None
        last, = page["data"]
        require(not last["items"] and last.get("itemsView", "notLoaded") == "notLoaded"
                and usage.label(last["id"]) and usage.label(last["status"]), "check latest turn metadata")
        return dict(turn=last["id"], status=last["status"])

    def read_worker(self, sid, project, provider=None):
        th = self.rpc("thread/read", threadId=sid, includeTurns=False)["thread"]
        check_identity(th, sid, project, self.root, provider)
        return th

    def inspect(self, sid, project, prior=None, *, loaded=False, provider=None):
        th = self.read_worker(sid, project, provider)
        state = th["status"]["type"]
        require(state == "idle" or (not loaded and state == "notLoaded"),
                "thread is active, waiting or unavailable")
        if loaded:
            require(th.get("canAcceptDirectInput") is not False, "thread cannot accept input")
        if prior:
            require(self.latest(sid) == dict(turn=prior, status="completed"),
                    "last completed turn changed")
        return th

    def verify_turn(self, sid, project, sample, requested, *, provider=None):
        """A persisted setting can contradict a request, but cannot prove execution."""
        th = self.inspect(sid, project, sample["turn"], loaded=True, provider=provider)
        config = {name: th[key] for name, key in (("model", "model"), ("effort", "reasoningEffort"))
                  if usage.label(th.get(key))}
        if config:
            sample["configured"] = config
            sample["config_changed"] = any(value != requested[name] for name, value in config.items())

    def acquire(self, run, new):
        project, requested = run["project"], run["requested"]
        if new:
            info = self.rpc("thread/start", cwd=str(self.root), projectId=project,
                            sandbox="read-only", approvalPolicy="on-request",
                            model=requested["model"], ephemeral=False, allowProviderModelFallback=False)
        else:
            info = self.rpc("thread/resume", threadId=run["worker"], excludeTurns=True,
                            sandbox="read-only", approvalPolicy="on-request")
        th = info["thread"]
        sid = thread_id(th["id"]) if new else run["worker"]
        check_identity(th, sid, project, self.root, run.get("provider"))
        check_ready(info, requested["model"])
        if not new:
            self.inspect(sid, project, run["meter"]["turn"], loaded=True, provider=run["provider"])
        return sid, th["modelProvider"]


def check_identity(thread, sid, project, root, provider=None):
    require(thread["id"] == thread_id(sid) and thread["sessionId"] == sid
            and thread.get("parentThreadId") is None and thread.get("attachedToThreadId") is None
            and thread.get("forkedFromId") is None and thread["ephemeral"] is False
            and thread["projectId"] == project and Path(thread["cwd"]) == root and not thread["turns"]
            and usage.label(thread["modelProvider"]) and provider in (None, thread["modelProvider"]),
            "only an independent persistent worker on this project can be resumed")


def check_ready(info, model):
    """Check the actual launch or resume response before sending any input."""
    thread = info["thread"]
    require(info["sandbox"]["type"] == "readOnly" and info["approvalPolicy"] == "on-request"
            and info["model"] == model and thread.get("canAcceptDirectInput") is not False
            and thread["status"]["type"] == "idle", "check the loaded thread, model and permissions")


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _watch_window(current, method, params):
    """A push can contradict a grant, never create one. Keep only this turn's latest pair."""
    if params.get("turnId") not in (None, current["meter"].turn):
        return
    transfer = current.get("transfer")
    if method == "thread/tokenUsage/updated" and params.get("turnId"):
        data = params.get("tokenUsage")
        last = data.get("last") if isinstance(data, dict) else None
        used = last.get("totalTokens") if isinstance(last, dict) else None
        window = data.get("modelContextWindow") if isinstance(data, dict) else None
        valid = usage.count(used) and usage.count(window) and 0 < window and used <= window
        current["window"] = (used, window) if valid else None
        if transfer and transfer.grant and (not valid or window != transfer.grant["window"]
                                           or used * 100 < transfer.threshold * window):
            transfer.invalidated = True
    elif (method == "thread/compacted" or
          (method in ("item/started", "item/completed") and params["item"]["type"] == "contextCompaction") or
          (method == "turn/completed" and any(item["type"] == "contextCompaction"
                                              for item in params["turn"].get("items") or ()))):
        current["window"] = None
        if transfer:
            transfer.invalidated = True


def _signal_from_event(root, params, thread, turn):
    """Only examine this notification. The model never has to copy a code."""
    run = params["run"]
    if (params["threadId"] != thread or params.get("turnId") not in (None, turn) or not turn
            or run["eventName"] != "postToolUse" or run["status"] != "completed"
            or run["source"] != "project" or run["handlerType"] != "command"
            or run["executionMode"] != "sync"
            or (run.get("sourcePath") and Path(run["sourcePath"]) != root / ".codex/hooks.json")):
        return None
    matches = [value for item in run["entries"] if item["kind"] == "context"
               for value in re.findall(r"--from-hook ([0-9a-f]{32})\b", item["text"])]
    return matches[0] if len(matches) == 1 else None


class Transfer:
    """One approved App Server handoff between two independently managed processes."""

    def __init__(self, source, sid, project, record, expected, threshold, *, authority):
        require(type(threshold) is int and 1 <= threshold <= 100 and sid in source.turns
                and dispatch.text(authority) and not source.approvals, "check handoff permission")
        active = source.turns[sid]
        require(active.get("watch_hook") and "transfer" not in active and active["meter"].turn
                and "end" not in active, "check the current monitored turn")
        source.project(project)
        thread = source.rpc("thread/read", threadId=sid, includeTurns=False)["thread"]
        check_identity(thread, sid, project, source.root)
        self.source, self.sid, self.project = source, sid, project
        self.record, self.expected, self.threshold = record, expected, threshold
        self.source_turn = active["meter"].turn
        self.target = self.recipient = self.grant = None
        self.begun = self.completed = self.invalidated = False
        self.check_record()
        active["transfer"] = self

    def check_record(self):
        state = dispatch.process(self.source.root, self.record, self.sid)
        require(state["sha256"] == self.expected and state["frozen"] and not state["global_hold"]
                and not state.get("waking") and not state["check_lead"] and state["board"]["owner"] == self.sid
                and state["board"]["target"] == "ticket", "verify the frozen record")

    def reserve(self, code, started_at):
        return dispatch.handoff.reserve(self.source.root, self.sid, self.record, 1,
                                        dict(threshold=self.threshold), code,
                                        hook_turn=self.source_turn, started_at=started_at)

    def on_hook(self, params):
        current = self.source.turns[self.sid]
        require(current.get("transfer") is self and current["meter"].turn == self.source_turn
                and "end" not in current and not self.source.approvals, "inactive handoff")
        code = _signal_from_event(self.source.root, params, self.sid, self.source_turn)
        if code is None or self.grant:
            return
        root = self.source.root
        require(not self.invalidated, "compaction interrupted handoff")
        if "window" in current:
            with closing(dispatch.handoff.ledger(root, readonly=True)) as db:
                reading = dispatch.handoff.hook_measurement(db, root, self.sid, self.threshold, code,
                                                            self.source_turn, current["meter"].started_at)
            require(current["window"] == (reading["used"], reading["window"]),
                    "hook conflicts with the latest turn push")
        require(dispatch.handoff.fingerprint(root, self.record)[1] == self.expected, "record changed")
        self.grant = self.reserve(code, current["meter"].started_at)
        require(self.grant["action"] == "create_once" and self.grant["sha256"] == self.expected
                and self.grant["trigger"] == "PostToolUse", "no new grant")

    def bind(self, target, model, tools):
        root = self.source.root
        require(not self.invalidated, "window changed after reservation, check pending ticket")
        require(self.grant and self.grant["action"] == "create_once" and self.completed
                and not self.source.approvals and not target.approvals and self.target is None
                and self.source.child.poll() is None and target.root == root
                and self.source.child.pid != target.child.pid and usage.label(model),
                "verify a separate receiving process")
        self.target = target
        target.project(self.project)
        dispatch.handoff.verify_pending(root, self.sid, self.grant)
        info = target.rpc("thread/start", cwd=str(root), projectId=self.project,
                          sandbox="read-only", approvalPolicy="on-request", ephemeral=False,
                          model=model, allowProviderModelFallback=False, dynamicTools=tools)
        thread = info["thread"]
        check_identity(thread, thread["id"], self.project, root)
        check_ready(info, model)
        receipt = dispatch.handoff.update(root, self.sid, self.grant["ticket"], "bind", thread["id"])
        require(receipt["action"] == "bound" and receipt["target"] == thread["id"])
        self.recipient, self.model = thread["id"], model
        return self.recipient

    def begin(self, completed, instructions, effort):
        """No message or callback to the previous controller after this point."""
        require(self.recipient and not self.begun and self.source.child.poll() == 0
                and completed["turn"] == self.source_turn and completed["status"] == "completed"
                and not self.source.approvals and not self.target.approvals,
                "verify normal exit, approvals and source turn")
        self.begun = True
        dispatch.handoff.verify_pending(self.target.root, self.sid, self.grant, self.recipient)
        return self.target.run_turn(self.recipient, instructions + "\nticket=" + self.grant["ticket"],
                                    fresh=True, model=self.model, effort=effort)


def take_control(client, sid, ticket, proof):
    """Finish only the designated transfer, including a restart between acceptance and take."""
    require(sid in client.turns and client.turns[sid]["meter"].turn and "end" not in client.turns[sid]
            and not client.approvals and dispatch.text(proof))
    status = dispatch.handoff.update(client.root, sid, ticket, "status")
    require(status["action"] in ("bound", "accepted") and status["target"] == sid)
    if status["action"] == "bound":
        status = dispatch.handoff.update(client.root, sid, ticket, "accept")
        require(status["action"] == "accepted", "verify handoff receipt")
    name = status["checkpoint"]
    current = dispatch.process(client.root, name, sid)
    board = current["board"]
    if board["owner"] == sid:
        receipt = board["receipt"]
        require(not current["frozen"] and receipt["op"] == "take" and receipt["target"] == sid
                and receipt["source"] == status["source"] and receipt["sha256"] == status["sha256"])
    else:
        dispatch.process(client.root, name, sid, status["sha256"], dict(op="take", ticket=ticket, proof=proof))
    return name, dispatch.process(client.root, name, sid)


def preflight(root, record, owner, expected, event, instruction):
    key, op = event["id"], event["op"]
    require(op in ("launch", "wake", "reconnect", "usage", "inspect"))
    prior = dispatch.process(root, record, owner)
    board = prior["board"]
    require(board and prior["sha256"] == expected and board["owner"] == thread_id(owner)
            and not prior["frozen"] and not prior["check_lead"] and key not in prior["inbox"],
            "check current owner, pending feedback and digest")
    job = board["jobs"][key]
    if op == "inspect":
        dispatch.fields(event, "op id")
        require(instruction == "" and job["state"] in ("sent", "running"), "check active binding")
    elif op == "usage":
        dispatch.fields(event, "op id")
        require(instruction == "" and job["state"] == "running" and not dispatch.pending_wake(job)
                and "baseline" in job["run"]["meter"], "no pending usage")
    elif op == "reconnect":
        dispatch.fields(event, "op id proof")
        require(instruction == "" and key in prior["recheck"] and not dispatch.held(board, key)
                and "guidance" not in job["run"], "check parent and current decision")
    else:
        require(isinstance(instruction, str) and instruction.strip() and len(instruction.encode()) <= 65536
                and dispatch.text(event.get("authority")), "check scope and instructions")
    if op == "wake":
        dispatch.fields(event, "op id authority")
        require(key in prior.get("wakeable", ()), "check original worker and renewed authority")
    if op == "launch":
        require(event["channel"] == "server" and not job["writes"] and key in prior["ready"],
                "only a ready, read-only assignment may start")
        dispatch.change(board, owner, event, root, record, expected, host=True)
    run = job["run"]
    require(run["channel"] == "server" and not job["writes"], "verify the server assignment")
    return run


def check_permission(run, op, billing):
    require(billing or (op != "usage" and (op in ("reconnect", "inspect") or not run.get("verify_route"))),
            "thread accounting permission needed for this operation")


def execute(client, record, owner, expected, event, instruction):
    """Execute one authorized call. A missing response never grants another send."""
    root = client.root
    run = preflight(root, record, owner, expected, event, instruction)
    key, op = event["id"], event["op"]
    check_permission(run, op, client.billing)
    client.project(run["project"])
    if op == "inspect":
        sid = run["worker"]
        thread = client.read_worker(sid, run["project"], run.get("provider"))
        latest = client.latest(sid)
        require(dispatch.process(root, record, owner)["sha256"] == expected, "record changed during inspection")
        return dict(action="inspect", sha256=expected, worker=sid, state=thread["status"]["type"],
                    recorded=run.get("meter", {}).get("turn"), latest=latest, retry=False)
    new = op == "launch"
    if new:
        saved = dispatch.process(root, record, owner, expected, event, host=True)
        require(saved["action"] == "dispatch_once")
        run = saved
        nonce = run["token"]
    else:
        client.inspect(run["worker"], run["project"], run["meter"]["turn"], provider=run["provider"])
        if op == "reconnect":
            command = dict(event, worker=run["worker"], token=run["token"])
            return dispatch.process(root, record, owner, expected, command, host=True)
        if op == "usage":
            raw = client.rpc("account/usage/read", threadId=run["worker"])
            client.inspect(run["worker"], run["project"], run["meter"]["turn"], provider=run["provider"])
            command = dict(event, worker=run["worker"], token=run["token"], turn=run["meter"]["turn"],
                           billing=usage.thread_usage(raw, run["worker"]))
            return dispatch.process(root, record, owner, expected, command, host=True)
        command = dict(event, prior=run["meter"]["turn"], worker=run["worker"], token=run["token"],
                       message_hash=digest(instruction))
        saved = dispatch.process(root, record, owner, expected, command, host=True)
        require(saved["action"] == "wake_once")
        nonce = saved["nonce"]
    sid, provider = client.acquire(run, new)
    identity = dict(id=key, token=run["token"], worker=sid)
    if new:
        saved = dispatch.process(root, record, owner, saved["sha256"], dict(op="bind", **identity), host=True)
    current = dispatch.process(root, record, owner)
    require(current["sha256"] == saved["sha256"] and key not in current["inbox"],
            "state changed before sending, reconcile first")
    prompt = ("只在已授权的只读范围内处理以下任务。禁止新建会话、委派、外发或修改文件。"
              "只使用获准的工具，工具范围为 " + json.dumps(run["requested"]["tools"]) + "。"
              "回复首行只写本次回执标识，后续行写实际结果或阻塞。回执标识为 " + nonce + "\n" + instruction)
    request = run["requested"]
    meter, sample, answer = client.run_turn(sid, prompt, previous=run.get("meter"), fresh=new,
                                            model=request["model"], effort=request["effort"])
    first, _, result = answer.strip().partition("\n")
    verified = sample["status"] == "completed" and first.strip() == nonce and bool(result.strip())
    if verified:
        client.verify_turn(sid, run["project"], sample, request, provider=provider)
    event = dict(op="park" if new else "woke", proof=digest(answer), verified=verified,
                 sample=sample, meter=meter, nonce=nonce, provider=provider, **identity)
    saved = dispatch.process(root, record, owner, saved["sha256"], event, host=True)
    ok = verified and key not in saved["stopping"] and key not in saved["unverified"]
    return dict(action="review" if ok else "check",
                worker=sid, token=run["token"], sha256=saved["sha256"], receipt=verified,
                pending_usage="baseline" in meter,
                requested=request, usage=sample, proof=event["proof"], result=result.strip() if verified else None)


def start_process(exe, root):
    require(exe.is_absolute() and exe.is_file() and (os.name != "nt" or exe.suffix.lower() == ".exe"),
            "verify an absolute Codex executable")
    return subprocess.Popen([str(exe), "app-server", "--stdio"], cwd=root, text=True,
                            encoding="utf-8", stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL)


def close_process(child):
    try:
        child.stdin.close()
        child.wait(8)
    except (subprocess.TimeoutExpired, BrokenPipeError):
        child.kill()
        child.wait()
    finally:
        child.stdout.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("record")
    parser.add_argument("--expect", required=True)
    parser.add_argument("--codex", type=Path, required=True, help="approved executable, starts one local process")
    parser.add_argument("--usage", action="store_true", help="allow a usage lookup for this worker only")
    parser.add_argument("--timeout", type=int, required=True, help="maximum wait in seconds")
    args = parser.parse_args()
    root = Path.cwd().resolve()
    owner = thread_id(os.environ.get("CODEX_THREAD_ID"))
    require(args.timeout > 0 and root != Path(root.anchor) and root != Path.home().resolve())
    raw = sys.stdin.buffer.read(65537)
    require(len(raw) <= 65536)
    payload = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=dispatch.unique)
    require(payload.keys() == {"event", "instruction"})
    run = preflight(root, args.record, owner, args.expect, **payload)
    check_permission(run, payload["event"]["op"], args.usage)
    child = start_process(args.codex, root)
    timer = Timer(args.timeout, child.kill)
    timer.start()
    try:
        client = Client(child, root, billing=args.usage)
        client.initialize()
        return execute(client, args.record, owner, args.expect, **payload)
    finally:
        timer.cancel()
        close_process(child)


if __name__ == "__main__":
    try:
        print(json.dumps(main(), ensure_ascii=True))
    except (OSError, ValueError, sqlite3.Error, TypeError, LookupError, ArithmeticError,
            AttributeError, RuntimeError, subprocess.SubprocessError) as exc:
        reason = str(exc) if isinstance(exc, (dispatch.Blocked, Refused)) else "check record and host state"
        print(json.dumps(dict(action="blocked", reason=reason, retry=False)))
        sys.exit(2)
