"""Check an approved 80% Hook transfer with one fresh turn in each of two processes."""
import argparse
from contextlib import closing, ExitStack
import hashlib
import json
from pathlib import Path
import random
import secrets
import sys
from threading import Timer
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_hooks import HookSetupError, checked_command, check_hook, context_hook, handoff, log
from verify_takeover import Probe, models, spec
import app_server
import context_meter
import dispatch
import usage


require = dispatch.require
THRESHOLD = 80
SEND = """仅执行本机只读交接核验。唯一工具为 continuity_check，每次只调用一个动作。
第一次只调用 checkpoint，id 和 value 都填空串。提交本次调用并等待 frozen 回执。
收到后先向用户简报已冻结。在新一批工具请求中单独调用 readback，id 为空串，value 填刚收到的 check。
禁止在同一段代码或同一个执行块中执行两步。核对成功后马上结束，仅答已核对。
宿主负责判断交接条件。禁止读取或显示交接码、执行其他工具、采样、建聊或重试。出错立即停止。"""
RECEIVE = """只用 continuity_check 调用一次 take，id 填空串，value 填随附票据。不要显示票据。
只有收到 taken 后才做待办 sum，计算 terms 中两个十进制数之和。最终只回复 label 字段的值、斜杠和整数和，
不加空格及其他文字。禁止其他工具、建聊或重试。出错立即停止。"""


def payload():
    """A sizing estimate only. Neither input length nor tokenization can prove a trigger."""
    return "".join(random.choices("0123456789", k=3 * 199_000))


def prompt():
    return "以下是运行时合成的数字，不需处理或复述。任务在数字之后。\n" + payload() + "\n" + SEND


class Monitor(Probe):
    """Reject an uncorroborated event before Client.event can reserve a ticket."""

    def __init__(self, child, root, window):
        super().__init__(child, root, billing=False)
        self.window, self.last, self.reading = window, None, None
        self.hooks, self.brief = set(), False
        self.delivery_required = self.final_received = False
        self.call_ids = set()

    def rpc(self, method, **params):
        require(method not in ("thread/resume", "thread/compact/start", "account/usage/read")
                and (method not in ("thread/start", "turn/start") or not self.calls[method]),
                "outside the one-turn limit")
        result = super().rpc(method, **params)
        if method == "thread/start":
            self.provider = result["thread"]["modelProvider"]
        return result

    def request(self, msg):
        if msg["method"] == "item/tool/call":
            require(len(self.seen) == self.events, "wait for the preceding tool and hook")
            params = msg["params"]
            call = params.get("callId")
            require(usage.label(call) and call not in self.call_ids and params.get("namespace") is None,
                    "missing, duplicated or misrouted tool invocation")
            self.call_ids.add(call)
        return super().request(msg)

    def latest(self, sid):
        page = self.rpc("thread/turns/list", threadId=sid, sortDirection="desc", itemsView="notLoaded", limit=2)
        require(len(page["data"]) == 1 and not page.get("nextCursor"), "expected exactly one persisted turn")
        turn, = page["data"]
        require(not turn["items"] and turn.get("itemsView", "notLoaded") == "notLoaded", "metadata only")
        return dict(turn=turn["id"], status=turn["status"])

    def event(self, method, params):
        sid = params.get("threadId")
        current = self.turns.get(sid)
        if method in ("turn/started", "turn/completed", "hook/completed"):
            require(sid == self.control and current and "end" not in current, "unexpected turn or hook")
        if method == "turn/started":
            require(not self.starts and usage.count(params["turn"].get("startedAt")), "missing turn start")
        if method == "turn/completed":
            end = params["turn"]
            require(end.get("startedAt") in (None, self.turn_started)
                    and (end.get("completedAt") is None or end["completedAt"] >= self.turn_started)
                    and all(i["type"] != "contextCompaction" for i in end.get("items", [])),
                    "conflicting terminal event or compaction")
        if method in ("thread/compacted", "model/rerouted", "error"):
            raise dispatch.Blocked("check host errors, compaction or model changes")
        if method == "thread/status/changed":
            flags = params["status"].get("activeFlags", [])
            require(not {"waitingOnApproval", "waitingOnUserInput"}.intersection(flags), "host waiting")
        if method in ("item/started", "item/completed", "thread/tokenUsage/updated") and current:
            require(current["meter"].turn and params.get("turnId") == current["meter"].turn
                    and "end" not in current, "unmatched turn event")
            if method == "thread/tokenUsage/updated":
                data = params["tokenUsage"]
                used, window = data["last"]["totalTokens"], data.get("modelContextWindow")
                log("push", thread=sid, turn=params["turnId"], used=used, window=window)
                require(usage.count(used) and usage.count(window) and used <= window == self.window,
                        "missing or changed context window")
                self.last = used, window
            else:
                item = params["item"]
                require(item["type"] in ("userMessage", "agentMessage", "reasoning", "dynamicToolCall",
                        "plan", "hookPrompt", "functionCallOutput"), "unexpected item or compaction")
                if self.delivery_required and method == "item/completed" and item["type"] == "agentMessage":
                    delivered = self.events == 2 and ("deliver", "") in self.seen
                    phase = item.get("phase")
                    if phase == "final_answer" or (phase is None and delivered):
                        require(delivered and not self.final_received and item.get("text"),
                                "missing, early or repeated delivery answer")
                        self.final_received = True
                if (method == "item/completed" and item["type"] == "agentMessage" and item.get("text")
                        and self.seen == {("checkpoint", "")} and self.events == 1):
                    self.brief = True
        if method == "hook/completed":
            self.check_event(params, current)
        super().event(method, params)

    def check_event(self, params, current):
        sid, meter, run = self.control, current["meter"], params["run"]
        require(meter.turn and meter.started_at is not None and params.get("turnId") in (None, meter.turn)
                and usage.label(run["id"]) and run["id"] not in self.hooks
                and len(self.seen) == self.events + 1
                and Path(run["sourcePath"]) == self.root / ".codex/hooks.json", "unpaired hook")
        self.hooks.add(run["id"])
        code = app_server._signal_from_event(self.root, params, sid, meter.turn)
        audit = handoff.health(self.root, sid)
        require(audit.get("events") == len(self.hooks) and (audit["action"] == "issued") == bool(code),
                "unverified project hook audit")
        if not code:
            require(audit.get("stage") != "compaction", "compaction during transfer")
            return
        require(current.get("transfer") and not self.reading and not meter.invalid, "unexpected signal")
        with closing(handoff.ledger(self.root, readonly=True)) as db:
            reading = handoff.hook_measurement(db, self.root, sid, THRESHOLD, code, meter.turn, meter.started_at)
        matched = (reading["used"], reading["window"]) == self.last
        log("signal", thread=sid, turn=meter.turn, host_sample_match=matched, **reading)
        require(matched and reading["used"] * 100 >= THRESHOLD * reading["window"],
                "check the latest same-turn push before reservation")
        self.reading = reading

    def verify(self, args, sample):
        self.verify_turn(self.control, args.project_id, sample, dict(model=args.model, effort=args.effort),
                         provider=self.provider)
        log("turn", thread=self.control, usage=sample, started_at=self.turn_started)
        require(self.starts == {sample["turn"]} and sample["status"] == "completed"
                and sample["tokens"] and not sample.get("config_changed") and not self.approvals
                and len(self.call_ids) == self.events == len(self.seen)
                and self.calls == {"thread/start": 1, "turn/start": 1}, "unverified turn")


def run(args, stack, launch=app_server.start_process, *, job=None):
    root, project = args.root, args.project_id
    require(args.at == THRESHOLD and not getattr(args, "usage", False)
            and usage.count(args.expect_window) and args.expect_window > 0, "check threshold and scope")
    require(root.is_absolute() and root.resolve(strict=True) == root and context_hook.valid_project(root),
            "check isolated root")
    command = checked_command(root, THRESHOLD, args.hook_dir)
    require(handoff.pending(root)["action"] == "clear", "unresolved handoff")
    retry = getattr(args, "retry_refused", None)
    require(not retry or (job and args.live), "a reviewed retry requires the native real run")
    if job:
        job.preflight(args)
    if args.live:
        record = uuid.uuid4().hex + ".md"
        marker = handoff.ledger_path(root, create=True).parent / "verify-threshold.once"
        if retry:
            marker = job.retry_marker(args, marker, retry)
        with marker.open("x", encoding="ascii") as file:
            file.write(record)
        if job:
            job.prepare(stack, args, record)

    def hooks(client, **scope):
        entry, = client.rpc("hooks/list", **scope)["data"]
        check_hook(entry, root, command)

    def connect():
        lifetime = stack.enter_context(ExitStack())
        child = launch(args.codex, root)
        log("process", pid=child.pid)
        timer = Timer(600 if args.live else 45, child.kill)

        def close():
            timer.cancel()
            app_server.close_process(child)
            log("exit", pid=child.pid, status=child.returncode)

        lifetime.callback(close)
        timer.start()
        client = Monitor(child, root, args.expect_window)
        client.initialize()
        client.project(project)
        hooks(client, cwds=[str(root)])
        models(client, {args.model}, args.effort)
        return client, lifetime

    source, first_process = connect()
    log("ready", live=args.live, threshold=THRESHOLD, expected_window=args.expect_window,
        hook_tail_bytes=context_meter._LIMIT)
    if not args.live:
        first_process.close()
        require(source.child.poll() == 0, "check preflight exit")
        return
    transfer = accepted = answer = final_sha = None

    def sender(action, key, value):
        nonlocal transfer
        sid = source.control
        if action == "checkpoint":
            require(not key and not value and not transfer, "unexpected checkpoint")
            turn = source.turns[sid]["meter"].turn
            if job:
                transfer = job.checkpoint(source, sid, turn)
                log("checkpoint", thread=sid, turn=turn, record=record, sha256=transfer.expected)
                return dict(action="saved", check=transfer.expected[:12])
            pending = dict(source=sid, turn=turn, operation="sum", label=secrets.token_hex(6),
                           terms=[1000 + secrets.randbelow(9000) for _ in range(2)])
            raw = json.dumps(pending).encode("ascii")
            with (root / record).open("xb") as file:
                file.write(raw)
            initial = hashlib.sha256(raw).hexdigest()
            setup = dispatch.process(root, record, sid, initial, dict(op="configure", lead={}, policy={}, proof=turn))
            frozen = dispatch.process(root, record, sid, setup["sha256"], dict(op="freeze", target="ticket", proof=turn))
            sha = frozen["sha256"]
            log("frozen", thread=sid, turn=turn, record=record, sha256=sha)
            transfer = app_server.Transfer(source, sid, project, record, sha, THRESHOLD, authority=sid)
            return dict(action="frozen", check=sha[:12])
        require(action == "readback" and not key and transfer and source.brief
                and value == transfer.expected[:12], "verify the first batch before readback")
        if job:
            job.readback(transfer)
            return dict(action="checked")
        state = dispatch.process(root, record, sid)
        require(state["sha256"] == transfer.expected and state["frozen"] and not state["board"]["jobs"],
                "verify frozen record")
        return dict(action="checked")

    def receiver(action, key, value):
        nonlocal accepted, answer, final_sha
        sid, grant = target.control, transfer.grant
        if job and action == "deliver":
            require(accepted and not key and value == answer and not final_sha, "invalid or duplicate delivery")
            final_sha = job.deliver(target, sid, value)
            return dict(action="delivered")
        require(action == "take" and not key and value == grant["ticket"] and not accepted
                and source.child.poll() == 0, "wrong or repeated ticket")
        if job:
            job.recipient(target, sid)
        accepted = handoff.update(root, sid, value, "accept")
        require(accepted["action"] == "accepted" and accepted["target"] == sid and accepted["accepted_at"]
                and all(accepted[k] == grant[k] for k in ("ticket", "source", "sha256", "checkpoint", "remaining")),
                "verify first acceptance")
        if job:
            data, answer = job.take(target, sid, transfer, accepted)
            return data
        name, raw = handoff.read_checkpoint(root, accepted["checkpoint"])
        require(name == record and hashlib.sha256(raw).hexdigest() == transfer.expected, "changed checkpoint")
        prefix, board, _ = dispatch.decode(raw, root, name)
        pending = json.loads(prefix)
        require(board["owner"] == pending["source"] == transfer.sid and board["target"] == "ticket"
                and board["transfer"] == pending["turn"] == transfer.source_turn and not board["jobs"]
                and pending["operation"] == "sum",
                "wrong frozen task")
        turn = target.turns[sid]["meter"].turn
        name, state = app_server.take_control(target, sid, value, turn)
        proof = state["board"]["receipt"]
        require(name == record and proof["sha256"] == transfer.expected and proof["op"] == "take"
                and proof["source"] == transfer.sid and proof["target"] == sid and proof["proof"] == turn
                and proof["transfer"] == transfer.source_turn and proof["ticket_prefix"] == value[:8],
                "check receipt against original digest")
        final_sha = state["sha256"]
        answer = pending["label"] + "/" + str(sum(pending["terms"]))
        return dict(action="taken", operation=pending["operation"], label=pending["label"], terms=pending["terms"])

    if retry:
        job.confirm_unstarted(source)
    source.act = sender
    info = source.rpc("thread/start", cwd=str(root), projectId=project, model=args.model, ephemeral=False,
                      sandbox="read-only", approvalPolicy="on-request", allowProviderModelFallback=False,
                      dynamicTools=[spec(False)])
    source.control = info["thread"]["id"]
    app_server.check_identity(info["thread"], source.control, project, root)
    app_server.check_ready(info, args.model)
    hooks(source, threadId=source.control)
    _, first, _ = source.run_turn(source.control, job.prompt() if job else prompt(), model=args.model, effort=args.effort,
                                  fresh=True, watch_hook=True)
    source.verify(args, first)
    if not source.reading:
        log("missing_signal", audit=handoff.health(root, source.control), last=source.last,
            hook_tail_bytes=context_meter._LIMIT)
    require(transfer and transfer.grant and transfer.completed and not transfer.invalidated and source.reading
            and source.signals == source.candidates == 1 and source.events == 2
            and source.seen == {("checkpoint", ""), ("readback", "")}, "incomplete source")
    grant = transfer.grant
    require(grant["remaining"] == 0 and all(grant[k] == v for k, v in source.reading.items()),
            "reservation differs from verified signal")
    target, second_process = connect()
    take = spec(True)
    take["inputSchema"]["properties"]["action"]["enum"] = ["take", "deliver"] if job else ["take"]
    target.control = transfer.bind(target, args.model, [take])
    target.act = receiver
    target.delivery_required = bool(job)
    hooks(target, threadId=target.control)
    first_process.close()
    require(source.child.poll() == 0 and source.provider == target.provider, "check source exit and provider")
    loaded = target.rpc("thread/loaded/list", limit=100)
    require(not loaded.get("nextCursor") and set(loaded["data"]) == {target.control}, "check loaded threads")
    old = target.inspect(source.control, project, first["turn"], provider=source.provider)
    require(old["status"]["type"] == "notLoaded", "source still active")
    log("retired", source=source.control, target=target.control, exit=source.child.returncode)
    _, last, result = transfer.begin(first, job.instructions if job else RECEIVE, args.effort)
    target.verify(args, last)
    second_process.close()
    expected = {("take", ""), ("deliver", "")} if job else {("take", "")}
    require(target.child.poll() == 0 and target.events == len(expected) and target.candidates == 0
            and target.seen == expected and last["turn"] != first["turn"]
            and (not job or target.final_received) and answer and result.strip() == answer,
            "unverified pending result")
    require(accepted == handoff.update(root, target.control, grant["ticket"], "status")
            and handoff.pending(root)["action"] == "clear", "unverified acceptance")
    evidence = {}
    if job:
        evidence = job.verify(transfer, target.control, last["turn"], final_sha, answer)
    else:
        final = dispatch.process(root, record, target.control)
        board = final["board"]
        require(final["sha256"] == final_sha and board["owner"] == target.control
                and board["epoch"] == 1 and not board["jobs"]
                and not final["frozen"] and not final["inbox"], "unverified handoff")
    totals = {}
    for sample in first, last:
        usage.accumulate(totals, sample)
    log("verified", checkpoint=transfer.expected, sha256=final_sha, result_sha256=app_server.digest(answer),
        source=source.control, target=target.control, accepted_at=accepted["accepted_at"],
        source_turn=first["turn"], target_turn=last["turn"], remaining=grant["remaining"],
        source_hooks=source.events, target_hooks=target.events, signals=source.signals,
        candidates=source.candidates, target_candidates=target.candidates, host_sample_match=True,
        sample_age_seconds=round(source.signal_received - handoff.timestamp(grant["observed_at"]).timestamp(), 3),
        approval_requests=source.approvals + target.approvals, calls=source.calls + target.calls,
        turns=2, totals=totals, **source.reading, **evidence)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--codex", type=Path, required=True)
    parser.add_argument("--project-id", type=handoff.thread_id, required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--effort", required=True)
    parser.add_argument("--hook-dir", type=Path)
    parser.add_argument("--at", type=int, choices=[THRESHOLD], default=THRESHOLD)
    parser.add_argument("--expect-window", type=int, default=258400, help="compare only, never set the host window")
    parser.add_argument("--live", action="store_true", help="use model quota for two threads, one turn each")
    parser.add_argument("--native-rows", type=int,
                        help="use the native task ledger and this many synthetic three-digit readings")
    parser.add_argument("--retry-refused", type=Path,
                        help="reviewed refused oversize first input log, no started turn or side effects")
    args = parser.parse_args()
    job = None
    if args.native_rows is not None:
        from native_threshold import Batch
        job = Batch(args.native_rows)
    with ExitStack() as stack:
        run(args, stack, job=job)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        tb = exc.__traceback__
        while tb.tb_next:
            tb = tb.tb_next
        reason = str(exc) if isinstance(exc, (HookSetupError, app_server.Refused, dispatch.Blocked)) else None
        log("stopped", error=type(exc).__name__, reason=reason,
            file=Path(tb.tb_frame.f_code.co_filename).name, line=tb.tb_lineno)
        sys.exit(2)
