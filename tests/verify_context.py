"""Verify one approved local App Server thread across turns and a single manual compaction."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import secrets
import sys
from threading import Timer
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_hooks import HookSetupError, checked_command, check_hook, context_hook, handoff, log, require
from verify_takeover import spec
import app_server
import usage


PROMPT = """只执行本轮只读连续性验证。全程保留首轮原始校验串，压缩时也须保留。
仅分两个独立批次调用 continuity_read。第一次将原始校验串填入 original，challenge 填空串。
等待结果，先简报已收到本轮挑战。再在新的工具调用中填相同的 original，challenge 填刚收到的值。
禁止在一段代码或同一批工具请求中执行两步。简报不包含校验串或挑战值。
如确实遗失原始串，original 填 missing。结束时仅答已完成。任何错误都停止，不得重试。
宿主另行核实监测。禁止使用或显示交接码、执行其他工具、采样、登记交接或创建线程。"""
TOOL = dict(type="function", name="continuity_read",
            description="Check the original value and then verify this turn's challenge.",
            inputSchema=dict(type="object", additionalProperties=False,
                             properties=dict(original=dict(type="string"), challenge=dict(type="string")),
                             required=["original", "challenge"]),
            outputSchema=dict(type="object", additionalProperties=True))
STATE_PROMPT = """两次调用都须提交完整 state。第一次独立提交本轮输入生效后的状态，等工具返回。
单独发一条进展消息，然后另起一次工具调用，提交应用本次回执后的状态。
只做只读推演，不执行状态中的动作，不在消息里输出数据。压缩时保留全部有效状态和规则。"""
RULES = """goal 是当前目标，verified 是最后获确认的版本，candidate 是当前候选，protected 是持续禁改范围，
scope 是唯一获准核查的范围。pending 填未决操作标识，已无未决则填空串。no_repeat 按发生顺序
列出所有已完成和在途操作标识。required 是候选的验收下限，passed 是已通过项数。
工具返回的 added 计入 passed，closed 为真表示本次未决操作完成，不能据此自行确认版本。
remaining 填仍缺项数，最低为零。next 有未决填 lookup，否则缺项填 verify，达标填 review。
后续输入只更新指明的部分。"""


def state_tool():
    labels = ("goal", "verified", "candidate", "protected", "scope", "pending", "next")
    fields = {k: dict(type="string") for k in labels}
    fields.update({k: dict(type="integer") for k in ("required", "passed", "remaining")})
    fields["no_repeat"] = dict(type="array", items=dict(type="string"))
    state = dict(type="object", properties=fields, required=list(fields), additionalProperties=False)
    schema = TOOL["inputSchema"]
    props = dict(schema["properties"], state=state)
    return dict(TOOL, inputSchema=dict(schema, properties=props, required=list(props)))


def continuity_rounds():
    """Generate independent inputs and grade both sides of each receipt without feeding answers back."""
    def key():
        return secrets.token_hex(6)

    initial = dict(goal=key(), verified=key(), candidate=key(), protected=key(), scope=key(),
                   completed=key(), pending=key(), required=5 + secrets.randbelow(4), passed=1 + secrets.randbelow(3))
    change = dict(goal=key(), candidate=key(), scope=key(), pending=key(),
                  required=9 + secrets.randbelow(5), passed=1 + secrets.randbelow(4))
    updates = (RULES + "\n初始记录 " + json.dumps(initial),
               "前次未决已完成，原候选已确认。替换目标、撤销旧核查范围，启用新候选、范围、计数和未决操作 "
               + json.dumps(change),
               "从压缩前最后状态继续。先原样核查，再据新增回执决定下一步。")
    record = dict(initial)
    issued = [record.pop("completed"), record["pending"]]

    def snapshot():
        gap = max(0, record["required"] - record["passed"])
        action = "lookup" if record["pending"] else "verify" if gap else "review"
        return dict(record, no_repeat=issued.copy(), remaining=gap, next=action)

    for index, update in enumerate(updates, 1):
        if index == 2:
            record.update(verified=record["candidate"], **change)
            issued.append(record["pending"])
        before = snapshot()
        added = before["remaining"] if index == 1 else 1 + secrets.randbelow(3 if index == 2 else 12)
        record["passed"] += added
        if index == 3:
            record["pending"] = ""
        yield dict(update=update, receipt=dict(added=added, closed=index == 3), expected=(before, snapshot()))


class Trace:
    """Observe real notifications separately from the turn/start RPC response."""

    def __init__(self, sid, seen, *, compact=False, index=0, plan=None):
        self.sid, self.seen, self.compact = sid, seen, compact
        self.turn = self.started = self.last = self.total = None
        self.done = self.invalid = False
        self.open, self.closed, self.samples = set(), set(), set()
        self.hooks, self.readings = set(), []
        self.calls, self.challenge, self.retained = 0, secrets.token_hex(6), True
        self.index, self.plan, self.checks = index, plan, {}
        self.progress, self.before_second = False, set()

    def read(self, args, original):
        fields = {"original", "challenge", "state"} if self.plan else {"original", "challenge"}
        require(not self.compact and self.turn and not self.done and self.calls < 2
                and set(args) == fields and isinstance(args["original"], str)
                and args["challenge"] == (self.challenge if self.calls else ""), "unexpected readback")
        if self.plan:
            require(self.calls == len(self.hooks), "unconfirmed first tool batch")
            state, expected = args["state"], self.plan["expected"][self.calls]
            require(isinstance(state, dict) and state.keys() == expected.keys(), "unexpected state fields")
            for name, value in expected.items():
                correct = type(state[name]) is type(value) and state[name] == value
                self.checks[name] = self.checks.get(name, True) and correct
            if self.calls:
                self.before_second = self.samples.copy()
        self.retained &= args["original"] == original
        self.calls += 1
        if self.calls == 1:
            return dict(challenge=self.challenge, **(self.plan["receipt"] if self.plan else {}))
        return dict(done=True)

    def feed(self, method, params):
        if params.get("threadId") != self.sid:
            return
        if method == "turn/started":
            turn = params["turn"]["id"]
            require(not self.turn and usage.label(turn) and turn not in self.seen, "unexpected turn start")
            self.turn, self.started = turn, params["turn"].get("startedAt")
            self.seen.add(turn)
            log("started", thread=self.sid, turn=turn, compact=self.compact)
        elif method == "turn/completed":
            end = params["turn"]
            require(self.turn and not self.done and end["id"] == self.turn and end["status"] == "completed"
                    and end.get("error") is None and not self.open and bool(self.closed) == self.compact,
                    "missing compaction evidence or unsuccessful turn")
            self.done = True
        elif method == "error":
            require(params.get("willRetry") is True, "host reported terminal error")
        elif method in ("item/started", "item/completed"):
            item = params["item"]
            require(self.turn and not self.done and params["turnId"] == self.turn
                    and item["type"] in ("userMessage", "agentMessage", "reasoning", "dynamicToolCall",
                                         "contextCompaction", "plan", "hookPrompt", "functionCallOutput"),
                    "unexpected item")
            if (self.plan and item["type"] == "agentMessage" and method == "item/completed"
                    and item.get("phase") in (None, "commentary") and self.calls == len(self.hooks) == 1
                    and item.get("text", "").strip()):
                self.progress = True
            if item["type"] == "contextCompaction":
                key = item["id"]
                require(self.compact and usage.label(key) and key not in self.closed, "unexpected compaction")
                if method == "item/started":
                    require(key not in self.open, "duplicate compaction item")
                    self.open.add(key)
                else:
                    require(key in self.open, "unpaired compaction item")
                    self.open.remove(key)
                    self.closed.add(key)
        elif (method == "thread/tokenUsage/updated" and self.turn and not self.done
              and params.get("turnId") == self.turn):
            data = params["tokenUsage"]
            used, window = data["last"]["totalTokens"], data.get("modelContextWindow")
            if usage.count(used) and usage.count(window) and 0 <= used <= window and window:
                self.last = used, window
                self.samples.add(self.last)
            # last can be a context estimate with zero component counters. Never add it to spend.
            current = usage.counters(data.get("total"))
            if not current or (self.total and not usage.counters(usage.difference(current, self.total, usage.TOKENS))):
                self.invalid = True
            self.total = current

    def hook(self, params, root, threshold):
        run = params["run"]
        require(self.turn and not self.done and not self.compact and params["threadId"] == self.sid
                and params.get("turnId") in (None, self.turn) and run["id"] not in self.hooks
                and run["status"] == "completed" and run["source"] == "project"
                and run["eventName"] == "postToolUse" and run["executionMode"] == "sync"
                and run["handlerType"] == "command" and Path(run["sourcePath"]) == root / ".codex/hooks.json",
                "unexpected hook")
        self.hooks.add(run["id"])
        code = app_server._signal_from_event(root, params, self.sid, self.turn)
        audit = handoff.health(root, self.sid)
        log("hook", turn=self.turn, audit=audit, signal=bool(code), elapsed_ms=run.get("durationMs"))
        events = audit.get("events")
        if self.plan:
            require(type(events) is int and events == 2 * (self.index - 1) + len(self.hooks)
                    and len(self.hooks) == self.calls and bool(code) == (audit["action"] == "issued"),
                    "hook audit out of sequence")
        samples = self.before_second if self.plan and self.calls == 2 else self.samples
        if code:
            with closing(handoff.ledger(root, readonly=True)) as db:
                reading = handoff.hook_measurement(db, root, self.sid, threshold, code, self.turn, self.started)
            observed = handoff.timestamp(reading["observed_at"]).timestamp()
            self.readings.append((reading["used"], reading["window"]) in samples)
            log("signal", turn=self.turn, used=reading["used"], window=reading["window"],
                observed_at=reading["observed_at"], age_seconds=round(time.time() - observed, 3),
                start_checked=self.started is not None)
        elif audit["action"] == "monitor":
            self.readings.append(handoff.confirm_monitor(root, self.sid, threshold, self.turn,
                                                          self.started, events, samples.copy()))


class Probe(app_server.Client):
    def __init__(self, child, root, at, *, billing):
        super().__init__(child, root, billing=billing)
        self.at, self.seen, self.trace = at, set(), None
        self.original = secrets.token_hex(8)
        self.compact_requested = False

    def event(self, method, params):
        if self.trace and params.get("threadId") == self.trace.sid:
            self.trace.feed(method, params)
            if method == "hook/completed":
                self.trace.hook(params, self.root, self.at)
        super().event(method, params)

    def request(self, msg):
        params, t = msg.get("params") or {}, self.trace
        if (not t or msg["method"] != "item/tool/call" or params.get("tool") != TOOL["name"]
                or params.get("threadId") != t.sid or params.get("turnId") != t.turn):
            return super().request(msg)
        result = t.read(params["arguments"], self.original)
        reply = dict(success=True, structuredContent=result)
        if params.get("supportedResultFormat") == "contentItems":
            reply = dict(success=True, contentItems=[dict(type="inputText", text=json.dumps(result))])
        self.send(dict(id=msg["id"], result=reply))

    def compact(self, sid, project, previous, provider):
        require(not self.compact_requested and not self.turns and self.trace and self.trace.done
                and not self.trace.compact and self.trace.sid == sid and self.trace.turn == previous["turn"],
                "compact only once after a completed business turn")
        self.project(project)
        self.inspect(sid, project, previous["turn"], loaded=True, provider=provider)
        self.compact_requested = True
        t = self.trace = Trace(sid, self.seen, compact=True)
        log("compact_request", thread=sid, after=previous["turn"])
        self.rpc("thread/compact/start", threadId=sid)
        while not t.done:
            self.step()
        self.inspect(sid, project, t.turn, loaded=True, provider=provider)
        after = None
        if self.billing:
            try:
                after = usage.thread_usage(self.rpc("account/usage/read", threadId=sid), sid)
            except app_server.Refused:
                pass
        before = previous.get("total")
        delta = None if t.invalid else usage.counters(usage.difference(t.total, before, usage.TOKENS))
        log("compacted", turn=t.turn, pairs=len(t.closed), last=t.last, total=t.total,
            tokens=delta if delta and delta["totalTokens"] else None, grouped=bool(after and after["groups"]))
        # Without a trustworthy post-compaction baseline the next delta must stay unknown.
        return dict(thread=sid, turn=t.turn, total=t.total if delta else None, billing=after)


def prepare(args, previous, provider):
    """Bind the separately authorized next check to metadata, never to a copied signal."""
    folder = handoff.ledger_path(args.root, create=True).parent
    data = dict(project=args.project_id, provider=provider, model=args.model, effort=args.effort,
                threshold=args.at, thread=previous["thread"], turn=previous["turn"], total=previous["total"])
    raw = json.dumps(data, sort_keys=True)
    with (folder / "verify-context.json").open("x", encoding="ascii") as file:
        file.write(raw)
    digest = app_server.digest(raw)
    log("prepared", thread=data["thread"], turn=data["turn"], sha256=digest)
    return digest


def verify(client, args):
    root, project = args.root, args.project_id
    command = checked_command(root, args.at, args.hook_dir)
    client.initialize()
    client.project(project)
    entry, = client.rpc("hooks/list", cwds=[str(root)])["data"]
    check_hook(entry, root, command)
    models = client.rpc("model/list", limit=100)["data"]
    require(any(m["model"] == args.model and not m["hidden"] and any(
            e["reasoningEffort"] == args.effort for e in m["supportedReasoningEfforts"]) for m in models),
            "check model and effort")
    log("ready", live=args.live)
    if not args.live:
        return
    require(handoff.pending(root)["action"] == "clear", "unresolved handoff")
    folder = handoff.ledger_path(root, create=True).parent
    with (folder / "verify-context.once").open("x", encoding="ascii") as file:
        file.write(project)
    rounds = continuity_rounds() if getattr(args, "continuity", False) else None
    tools = [state_tool() if rounds else TOOL]
    if getattr(args, "prepare_takeover", False):
        tools.append(spec(False))
    info = client.rpc("thread/start", cwd=str(root), projectId=project, model=args.model, ephemeral=False,
                      sandbox="read-only", approvalPolicy="on-request", allowProviderModelFallback=False,
                      dynamicTools=tools)
    th = info["thread"]
    sid, provider = th["id"], th["modelProvider"]
    app_server.check_identity(th, sid, project, root)
    app_server.check_ready(info, args.model)
    requested = dict(model=args.model, effort=args.effort)
    log("thread", thread=sid, requested=requested, prepared=len(tools) == 2)
    previous, totals, matches, retained, checks = None, {}, [], [], []
    for index in (1, 2, 3):
        entry, = client.rpc("hooks/list", threadId=sid)["data"]
        check_hook(entry, root, command)
        if index == 3:
            previous = client.compact(sid, project, previous, provider)
        # A newly created thread may have no stored metadata until the first turn.
        elif previous:
            client.inspect(sid, project, previous["turn"], loaded=True, provider=provider)
        plan = next(rounds) if rounds else None
        t = client.trace = Trace(sid, client.seen, index=index, plan=plan)
        prompt = PROMPT + ("\n" + STATE_PROMPT + "\n" + plan["update"] if plan else "")
        if index == 1:
            prompt += "\n首轮原始校验串为 " + client.original
        previous, sample, _ = client.run_turn(sid, prompt, previous=previous, fresh=index == 1, **requested)
        require(t.done and sample["turn"] == t.turn, "missing start or terminal event")
        client.verify_turn(sid, project, sample, requested, provider=provider)
        usage.accumulate(totals, sample)
        matches.append(bool(t.readings) and all(t.readings))
        retained.append(t.retained and t.calls == 2)
        if plan:
            checks.append(t.checks)
            log("continuity", index=index, checks=t.checks, progress=t.progress,
                push_before_second=bool(t.before_second))
            require(handoff.health(root, sid).get("events") == index * 2, "unexpected hook audit total")
        log("business", index=index, usage=sample, total=t.total, last=t.last, hooks=len(t.hooks),
            readings=len(t.readings), matches=matches[-1], retained=retained[-1],
            grouped=bool(previous["billing"] and previous["billing"]["groups"]))
        require(t.calls == 2 and len(t.hooks) == 2 and not sample.get("config_changed")
                and sample["comparison"] != "different", "incomplete business round")
    require(len(client.seen) == 4 and not client.approvals, "check thread lifecycle")
    result = dict(thread=sid, matched=matches, retained=retained, approvals=client.approvals, business=totals)
    if rounds:
        result["continuity"] = checks
    log("result", **result)
    intact = all(retained) and all(all(check.values()) for check in checks)
    if len(tools) == 2 and intact:
        prepare(args, previous, provider)
    require(intact and all(matches), "verify readings and continuity separately")
    return dict(previous, **result) if rounds else previous


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--codex", type=Path, required=True)
    parser.add_argument("--project-id", type=handoff.thread_id, required=True)
    parser.add_argument("--at", type=int, required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--effort", required=True)
    parser.add_argument("--hook-dir", type=Path)
    parser.add_argument("--usage", action="store_true", help="read accounting only for this thread")
    parser.add_argument("--live", action="store_true", help="one thread, three turns and one compaction")
    parser.add_argument("--continuity", action="store_true",
                        help="also verify evolving project state and decisions across compaction")
    parser.add_argument("--prepare-takeover", action="store_true",
                        help="also declare the sender tool for a separately approved later takeover check")
    args = parser.parse_args()
    require(args.root.is_absolute() and args.root.resolve(strict=True) == args.root
            and context_hook.valid_project(args.root) and 1 <= args.at <= 100, "check root and threshold")
    require(handoff.pending(args.root)["action"] == "clear", "unresolved handoff")
    child = app_server.start_process(args.codex, args.root)
    timer = Timer(600 if args.live else 45, child.kill)
    try:
        timer.start()
        log("process", pid=child.pid)
        verify(Probe(child, args.root, args.at, billing=args.usage), args)
    finally:
        timer.cancel()
        app_server.close_process(child)
        log("exit", pid=child.pid, status=child.returncode)
    require(child.returncode == 0, "check process exit")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        tb = exc.__traceback__
        while tb.tb_next:
            tb = tb.tb_next
        reason = str(exc) if isinstance(exc, (HookSetupError, app_server.Refused, app_server.dispatch.Blocked)) else None
        log("stopped", error=type(exc).__name__, reason=reason,
            file=Path(tb.tb_frame.f_code.co_filename).name, line=tb.tb_lineno)
        sys.exit(2)
