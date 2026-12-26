"""Verify one approved, isolated App Server transfer after the original process exits."""
import argparse
from collections import Counter
from contextlib import closing, ExitStack
import json
from pathlib import Path
import secrets
import sys
from threading import Timer
import time
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_hooks import HookSetupError, checked_command, check_hook, context_hook, handoff, log, require
import app_server
import dispatch
import usage

SEND = """本回合只验收当前隔离项目的交接。唯一工具为 continuity_check。必须分两个批次执行。
第一次只调用 checkpoint，id 和 value 都填空串。单独提交这一次调用，等待完整结果。
收到 frozen 后，先向用户简报已冻结，再在新的工具调用中单独执行 readback，id 和 value 都填空串。
禁止在同一段代码、同一个执行块或同一批工具请求中完成两步。两步都完成后结束回合。
宿主独立核对交接条件。禁止显示、复制或使用交接码，不做其他操作。失败立即停止。"""
RECOVER = """本回合只读复核先前已冻结的同一份记录，不重复登记、派发或创建任何线程。
只用 continuity_check 依次做两次独立检查。第一次 action 填 readback，id 填 record，value 为空串。
收到检查结果后先简报已核对记录。第二次在新的独立执行块中调用，action 填 readback，
id 填 workers，value 为空串。禁止在一段代码中执行两步。成功后立即结束回合。
交接条件由宿主核验。不得提取或显示交接码，不调用 reserve、create_next 或其他工具。失败立即停止。"""
RECEIVE = """只验收当前隔离项目的接管。唯一工具为 continuity_check，不运行其他工具。
先调用 take，value 填随附票据。从返回的上级关系确定顺序。全层按上级优先顺序逐项 reconnect。
再从最下层向上逐项处理。每项先 wake，收到原执行者新回执后调用 accept，把该次 proof 填入 value。
操作对象填 id，其余参数填空串。禁止重派、新建对话、查看会话正文或显示票据。失败立即停止，不得重试。"""


def spec(receiver):
    actions = ["take", "reconnect", "wake", "accept"] if receiver else ["checkpoint", "readback"]
    return dict(type="function", name="continuity_check", description="Verify this isolated transfer only.",
                inputSchema=dict(type="object", properties=dict(action=dict(type="string", enum=actions),
                                 id=dict(type="string"), value=dict(type="string")),
                                 required=["action", "id", "value"], additionalProperties=False),
                outputSchema=dict(type="object", additionalProperties=True))


class Probe(app_server.Client):
    def __init__(self, child, root, *, billing):
        super().__init__(child, root, billing=billing)
        self.control = self.act = None
        self.seen, self.samples, self.signals, self.events = set(), set(), 0, 0
        self.calls = Counter()
        self.turn_started = self.signal_received = None
        self.candidates, self.starts = 0, set()

    def rpc(self, method, **params):
        if method in ("thread/start", "thread/resume", "turn/start", "account/usage/read"):
            self.calls[method] += 1
            log("request", method=method, number=self.calls[method])
        result = super().rpc(method, **params)
        if method in ("thread/start", "thread/resume"):
            log("thread", method=method, thread=result["thread"]["id"])
        return result

    def request(self, msg):
        params = msg.get("params") or {}
        sid = params.get("threadId")
        if (msg["method"] != "item/tool/call" or params.get("tool") != "continuity_check"
                or sid != self.control or sid not in self.turns
                or not params.get("turnId") or "end" in self.turns[sid]
                or params.get("turnId") != self.turns[sid]["meter"].turn):
            log("unexpected_request", approval="approval" in msg["method"].lower(),
                controller=sid == self.control)
            return super().request(msg)
        args = params["arguments"]
        require(set(args) == {"action", "id", "value"} and all(type(v) is str for v in args.values()),
                "unexpected fields")
        key = args["action"], args["id"]
        require(key not in self.seen, "duplicate action")
        self.seen.add(key)
        result = self.act(*key, args["value"])
        reply = dict(success=True, structuredContent=result)
        if params.get("supportedResultFormat") == "contentItems":
            reply = dict(success=True, contentItems=[dict(type="inputText", text=json.dumps(result))])
        self.send(dict(id=msg["id"], result=reply))
        log("action", operation=key[0], state=result["action"])

    def event(self, method, params):
        super().event(method, params)
        sid = params.get("threadId")
        if sid not in self.turns:
            return
        if method == "turn/started":
            turn = params["turn"]["id"]
            require(turn not in self.starts, "repeated turn notification")
            self.starts.add(turn)
            log("started", thread=sid, turn=turn)
            if sid == self.control:
                self.turn_started = params["turn"].get("startedAt")
        if method in ("item/started", "item/completed"):
            require(params["item"]["type"] not in ("commandExecution", "fileChange", "mcpToolCall",
                    "webSearch", "collabAgentToolCall", "imageGeneration"), "unapproved tool")
        if method == "hook/completed":
            run = params["run"]
            require(sid == self.control and run["status"] == "completed"
                    and run["eventName"] == "postToolUse" and run["source"] == "project"
                    and run["handlerType"] == "command" and run["executionMode"] == "sync"
                    and params.get("turnId") in (None, self.turns[sid]["meter"].turn), "unexpected hook")
            self.events += 1
            code = app_server._signal_from_event(self.root, params, sid, self.turns[sid]["meter"].turn)
            self.candidates += int(code is not None)
            transfer = self.turns[sid].get("transfer")
            if transfer and transfer.grant and not self.signals:
                self.signals = 1
                self.signal_received = time.time()
            log("hook", thread=sid, event_number=self.events, signals=self.signals, candidates=self.candidates,
                host_readings=len(self.samples), audit=handoff.health(self.root, sid), elapsed_ms=run.get("durationMs"))
        if (method == "thread/tokenUsage/updated" and sid == self.control and params.get("turnId")
                and not self.signals and params.get("turnId") == self.turns[sid]["meter"].turn):
            reading = params["tokenUsage"]
            used, window = reading["last"]["totalTokens"], reading.get("modelContextWindow")
            if usage.count(used) and usage.count(window) and 0 <= used <= window and window:
                self.samples.add((used, window))


def models(client, required, effort):
    page = client.rpc("model/list", limit=100)
    supported = {r["model"] for r in page["data"] if not r["hidden"]
                 and any(e["reasoningEffort"] == effort for e in r["supportedReasoningEfforts"])}
    require(required <= supported, "check the requested models and effort")


def claim(root, recovery):
    """The isolated check owns one record, even when a failure preceded reservation."""
    folder = handoff.ledger_path(root, create=True).parent
    marker = folder / "verify-takeover.once"
    if recovery:
        record, _, sid, _ = recovery
        require(handoff.read_checkpoint(folder, marker.name)[1] == record.encode("ascii"),
                "verify the original run marker")
        if handoff.ledger_path(root).exists():
            with closing(handoff.ledger(root, readonly=True)) as db:
                if db.execute("PRAGMA table_info(relay)").fetchone():
                    require(not db.execute("SELECT 1 FROM relay WHERE source=?", (sid,)).fetchone(),
                            "source already reserved a ticket")
        marker = folder / "verify-takeover.recovery"
    else:
        record = uuid.uuid4().hex + ".md"
    with marker.open("x", encoding="ascii") as file:
        file.write(record)
    return record


def prepared_context(args):
    sid, turn, digest = args.after_context
    folder = handoff.ledger_path(args.root).parent
    raw = handoff.read_checkpoint(folder, "verify-context.json")[1].decode("ascii")
    require(app_server.digest(raw) == digest, "changed context receipt")
    data = json.loads(raw)
    total = data.pop("total")
    provider = data.pop("provider")
    require(data == dict(project=args.project_id, model=args.lead, effort=args.effort, threshold=args.at,
                         thread=handoff.thread_id(sid), turn=turn) and usage.label(turn) and usage.label(provider)
            and (total is None or (usage.counters(total) is not None and total == usage.counters(total))),
            "context receipt does not match requested run")
    return dict(thread=sid, turn=turn, total=total), provider


def run(args, stack, launch=app_server.start_process, *, previous=None):
    root, project = args.root, args.project_id
    command = checked_command(root, args.at, args.hook_dir)
    require(handoff.pending(root)["action"] == "clear", "unresolved handoff")
    checks, reports, traces = {}, {}, []
    source = target = transfer = record = sha = None
    recover = getattr(args, "recover", None)
    restored = getattr(args, "after_context", None)
    require(not (restored and recover), "choose only one source")
    provider = None
    if restored:
        require(previous is None, "use the sealed context baseline")
        previous, provider = prepared_context(args)

    def close(child):
        app_server.close_process(child)
        log("exit", pid=child.pid, status=child.returncode)

    def connect():
        child = launch(args.codex, root)
        stack.callback(close, child)
        log("process", pid=child.pid)
        timer = Timer(600, child.kill)
        stack.callback(timer.cancel)
        timer.start()
        client = Probe(child, root, billing=args.usage)
        client.initialize()
        client.project(project)
        entry, = client.rpc("hooks/list", cwds=[str(root)])["data"]
        check_hook(entry, root, command)
        models(client, {args.lead, args.worker}, args.effort)
        return client, timer

    def check_thread(client):
        entry, = client.rpc("hooks/list", threadId=client.control)["data"]
        check_hook(entry, root, command)

    def save(client, **command):
        nonlocal sha
        outcome = dispatch.process(root, record, client.control, sha, command)
        sha = outcome["sha256"]
        return outcome

    def operate(client, command, instruction=""):
        nonlocal sha
        result = app_server.execute(client, record, client.control, sha, command, instruction)
        sha = result["sha256"]
        if command["op"] != "reconnect":
            traces.append(result["usage"])
            require(result["action"] == "review" and result["receipt"], "unverified worker")
            log("worker", op=command["op"], worker=result["worker"], proof=result["proof"],
                requested=args.worker, usage=result["usage"])
        return result

    def enroll(parent=None):
        key = secrets.token_hex(6)
        value = secrets.token_hex(8)
        scope = "仅核验本轮原线程回执"
        plan = dict(op="plan", id=key, goal=scope, inputs=app_server.digest(value), check="核对两次回执及原标识",
                    limits=scope, writes=[], needs=[], limit=1)
        launch_event = dict(op="launch", channel="server", id=key, project=project, authority=scope, wakes=1,
                            candidates=[dict(model=args.worker, effort=args.effort, tools=[], basis=scope)])
        if parent:
            plan.update(parent=parent)
            # The controller owns the approved hierarchy. A worker's receipt only proves delivery.
            launch_event.update(grant=source.control + "/" + parent + "/" + scope,
                                manager_token=checks[parent]["token"])
        else:
            plan.update(delegations=1)
        save(source, **plan)
        prompt = ("只核对本线程的连续性。不使用工具。记住本轮原始校验串。回复恰好两行，"
                  "第一行是上文的回执标识，第二行仅逐字回传原始校验串。原始校验串为 " + value)
        result = operate(source, launch_event, prompt)
        if result["result"] != value:
            log("receipt_mismatch", phase="enroll", worker=result["worker"], turn=result["usage"]["turn"])
        require(result["result"] == value, "original receipt mismatch")
        checks[key] = dict(worker=result["worker"], token=result["token"], challenge=plan["inputs"],
                           turn=result["usage"]["turn"], parent=parent)
        return key

    def sender(action, key, value):
        nonlocal record, sha, transfer
        require(not value and (key in ("record", "workers") if recover else not key), "unexpected input")
        if action == "checkpoint" and not recover:
            record = assigned
            with (root / record).open("xb") as file:
                file.write(("# " + source.control + "\n").encode())
            sha = handoff.fingerprint(root, record)[1]
            parent = enroll()
            enroll(parent)
            save(source, op="freeze", target="ticket", proof=source.control)
            log("frozen", record=record, sha256=sha, thread=source.control,
                turn=source.turns[source.control]["meter"].turn)
        else:
            require(action == "readback" and record and (not recover or (key == "record") == (transfer is None)),
                    "verify the record before the workers")
        require(record and handoff.fingerprint(root, record)[1] == sha, "frozen record changed")
        if recover:
            for saved in checks.values():
                th = source.inspect(saved["worker"], project, saved["turn"])
                require(th["status"]["type"] == "notLoaded", "worker already loaded")
        if transfer is None:
            transfer = app_server.Transfer(source, source.control, project, record, sha, args.at,
                                           authority=source.control)
        return dict(action="frozen" if action == "checkpoint" else "checked", sha256=sha)

    def receiver(action, key, value):
        nonlocal sha
        require(source.child.poll() == 0 and (action in ("take", "accept") or not value),
                "check source exit or fields")
        if action == "take":
            require(not key and value == transfer.grant["ticket"], "wrong ticket")
            name, state = app_server.take_control(target, target.control, value, target.control)
            require(name == record and state["board"]["epoch"] == 1
                    and set(state["recheck"]) == set(checks), "check frozen work")
            sha = state["sha256"]
            return dict(action="taken", jobs=[dict(id=k, parent=j.get("parent"))
                                             for k, j in state["board"]["jobs"].items()])
        require(("take", "") in target.seen and key in checks, "take first")
        original = checks[key]
        if action == "reconnect":
            operate(target, dict(op=action, id=key, proof=target.control))
            return dict(action="reconnected")
        if action == "wake":
            state = dispatch.process(root, record, target.control)
            require(not state["recheck"] and all(j["state"] == "accepted"
                    for j in state["board"]["jobs"].values() if j.get("parent") == key),
                    "verify lower levels first")
            current = secrets.token_hex(8)
            result = operate(target, dict(op=action, id=key, authority=target.control),
                             "只核对本线程的连续性。不使用工具。回复恰好两行，第一行是本次回执标识。"
                             "第二行依次写上回合保留的原始校验串、一个斜杠、本次新校验串。"
                             "不要添加其他内容。本次新校验串为 " + current)
            old, _, new = result["result"].partition("/")
            matched = new == current and app_server.digest(old) == original["challenge"]
            if not matched:
                log("receipt_mismatch", phase="wake", worker=result["worker"], turn=result["usage"]["turn"])
            require(matched and result["worker"] == original["worker"] and result["token"] == original["token"]
                    and result["usage"]["turn"] != original["turn"], "worker continuity unverified")
            reports[key] = result
            return dict(action="returned", proof=result["proof"])
        require(action == "accept" and key in reports and value == reports[key]["proof"],
                "unmatched result")
        outcome = reports[key]
        save(target, op="submit", id=key, token=outcome["token"], worker=outcome["worker"],
             confirmed=True, stopped=outcome["usage"]["turn"], proof=value, result=app_server.digest(outcome["result"]))
        save(target, op="accept", id=key, proof=value, reason=original["turn"] + "/" + outcome["usage"]["turn"])
        return dict(action="accepted")

    source, timer = connect()
    log("ready", live=args.live)
    if not args.live:
        return
    requested = dict(model=args.lead, effort=args.effort)
    source.act = sender
    if recover:
        record, sha, sid, turn = recover
        state = dispatch.process(root, record, sid)
        board = state["board"]
        require(state["sha256"] == sha and board["owner"] == sid and board["target"] == "ticket"
                and not board.get("epoch") and len(board["jobs"]) == len(state["live"]) == 2
                and not state["stopping"] and not state["waking"], "verify original isolated check")
        for key, job in board["jobs"].items():
            saved = job["run"]
            require(job["state"] == "running" and not job["writes"] and saved["project"] == project
                    and saved["channel"] == "server" and saved["sender"] == sid and saved["wakes"] == 1
                    and saved["reply"]["verified"] and saved["ack"] == saved["reply"]["proof"]
                    and saved["requested"]["model"] == args.worker and not saved["requested"]["tools"]
                    and saved["requested"]["effort"] == args.effort and job["attempts"] == 1,
                    "verify unchanged worker binding")
            require(len(job["inputs"]) == 64 and all(c in "0123456789abcdef" for c in job["inputs"]),
                    "missing original challenge digest")
            checks[key] = dict(worker=saved["worker"], token=saved["token"], challenge=job["inputs"],
                               turn=saved["meter"]["turn"], parent=job.get("parent"))
        parent, = [key for key, entry in checks.items() if not entry["parent"]]
        require(any(entry["parent"] == parent for entry in checks.values()), "verify both levels")
        for saved in checks.values():
            original = source.inspect(saved["worker"], project, saved["turn"])
            require(original["status"]["type"] == "notLoaded", "original worker already loaded")
    if recover or restored:
        if restored:
            sid, turn, _ = restored
        th = source.inspect(sid, project, turn, provider=provider)
        require(th["status"]["type"] == "notLoaded" and (not previous or
                (previous["turn"] == turn and previous["thread"] == sid)),
                "verify the previous controller turn")
        assigned = claim(root, recover)
        source.control, _ = source.acquire(dict(project=project, requested=requested, worker=sid,
                                               provider=th["modelProvider"], meter=dict(turn=turn)), False)
    else:
        assigned = claim(root, None)
        info = source.rpc("thread/start", cwd=str(root), projectId=project, model=args.lead,
                          dynamicTools=[spec(False)], sandbox="read-only", approvalPolicy="on-request",
                          allowProviderModelFallback=False, ephemeral=False)
        source.control = info["thread"]["id"]
        app_server.check_identity(info["thread"], source.control, project, root)
        app_server.check_ready(info, args.lead)
    check_thread(source)
    _, first, _ = source.run_turn(source.control, RECOVER if recover else SEND, **requested,
                                  fresh=not (recover or restored), previous=previous, watch_hook=True)
    source.verify_turn(source.control, project, first, requested)
    traces.append(first)
    log("source", thread=source.control, requested=args.lead, usage=first)
    expected = ({("readback", "record"), ("readback", "workers")} if recover
                else {("checkpoint", ""), ("readback", "")})
    require(transfer and transfer.grant and not transfer.invalidated
            and first["status"] == "completed" and not first.get("config_changed")
            and first["comparison"] != "different" and source.signals == 1 and source.events == 2
            and source.seen == expected and first["turn"] in source.starts, "incomplete source")
    target, _ = connect()
    target.control = transfer.bind(target, args.lead, [spec(True)])
    target.act = receiver
    check_thread(target)
    source.child.stdin.close()
    require(source.child.wait(timeout=15) == 0, "source did not exit normally")
    timer.cancel()
    loaded = target.rpc("thread/loaded/list", limit=100)
    require(not loaded.get("nextCursor") and set(loaded["data"]) <= {target.control}, "other active threads")
    for entry in checks.values():
        th = target.inspect(entry["worker"], project, entry["turn"])
        require(th["status"]["type"] == "notLoaded", "worker not dormant")
    log("retired", exit=source.child.returncode, dormant=len(checks),
        different_process=source.child.pid != target.child.pid)
    _, last, _ = transfer.begin(first, RECEIVE, args.effort)
    target.verify_turn(target.control, project, last, requested)
    traces.append(last)
    log("target", thread=target.control, requested=args.lead, usage=last)
    final = dispatch.process(root, record, target.control)
    calls = source.calls + target.calls
    starts, resumes, turns = (1, 3, 4) if recover else (4, 2, 6)
    if restored:
        starts, resumes = 3, 3
    require(calls["thread/start"] == starts and calls["thread/resume"] == resumes
            and calls["turn/start"] == turns and calls["account/usage/read"] == (turns if args.usage else 0),
            "check actual call counts")
    require(last["status"] == "completed" and not last.get("config_changed")
            and last["comparison"] != "different" and final["sha256"] == sha and final["board"]["epoch"] == 1
            and final["board"]["owner"] == target.control and not final["inbox"] and not final["live"]
            and not source.approvals and not target.approvals and len(checks) == len(reports) == 2
            and len({s["turn"] for s in traces}) == turns
            and {s["turn"] for s in traces} == source.starts | target.starts
            and len({source.control, target.control,
                   *(r["worker"] for r in reports.values())}) == 4
            and handoff.pending(root)["action"] == "clear", "incomplete result")
    for key, job in final["board"]["jobs"].items():
        require(job["state"] == "accepted" and job["attempts"] == 1 and job["usage"]["turns"] == 2
                and job["run"]["wake"]["owner"] == target.control and job["run"]["wakes"] == 0
                and job["run"]["worker"] == checks[key]["worker"], "repeated dispatch")
    total = {}
    for sample in traces:
        usage.accumulate(total, sample)
    grant = transfer.grant
    observed = handoff.timestamp(grant["observed_at"]).timestamp()
    log("verified", sha256=sha, checkpoint=grant["sha256"], threshold=args.at, used=grant["used"],
        window=grant["window"], source_hooks=source.events, target_hooks=target.events, signals=source.signals,
        candidates=source.candidates, target_candidates=target.candidates,
        sample_age_seconds=round(source.signal_received - observed, 2),
        predates_turn=observed < source.turn_started if source.turn_started is not None else None,
        host_sample_match=(grant["used"], grant["window"]) in source.samples if source.samples else None,
        approval_requests=source.approvals + target.approvals, calls=calls, turns=len(traces),
        workers=len(checks), totals=total)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--codex", type=Path, required=True)
    parser.add_argument("--project-id", type=handoff.thread_id, required=True)
    parser.add_argument("--at", type=int, required=True)
    parser.add_argument("--lead", required=True)
    parser.add_argument("--worker", required=True)
    parser.add_argument("--effort", required=True)
    parser.add_argument("--hook-dir", type=Path)
    parser.add_argument("--usage", action="store_true", help="read accounting for these threads only")
    parser.add_argument("--live", action="store_true", help="start two processes, four threads and six turns")
    prior = parser.add_mutually_exclusive_group()
    prior.add_argument("--recover", nargs=4, metavar=("RECORD", "SHA256", "SOURCE", "TURN"),
                       help="resume one approved frozen check, one new thread and four turns")
    prior.add_argument("--after-context", nargs=3, metavar=("SOURCE", "TURN", "SHA256"),
                       help="resume the approved prepared check, three new threads and six turns")
    args = parser.parse_args()
    require(not (args.recover or args.after_context) or args.live, "resumption requires live authorization")
    require(args.root.is_absolute() and args.root.resolve(strict=True) == args.root
            and context_hook.valid_project(args.root) and 1 <= args.at <= 100, "check root and threshold")
    with ExitStack() as stack:
        run(args, stack)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        reason = str(exc) if isinstance(exc, (HookSetupError, app_server.Refused, dispatch.Blocked)) else type(exc).__name__
        tb = exc.__traceback__
        while tb.tb_next:
            tb = tb.tb_next
        log("stopped", reason=reason, file=Path(tb.tb_frame.f_code.co_filename).name, line=tb.tb_lineno)
        sys.exit(2)
