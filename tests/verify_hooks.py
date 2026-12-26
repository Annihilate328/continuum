"""Check an approved local Codex Hook and optionally verify the handoff protocol."""
import argparse
from contextlib import closing
import hashlib
import hmac
import json
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from threading import Timer

SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "continuum" / "scripts"
# Keep the test driver outside the release and use the repository's runtime.
sys.path.insert(0, str(SCRIPTS))
import context_hook
import handoff
import usage as metering

SENDER_PROTOCOL = """只执行本机交接协议验证。仅调用 handoff_check，每次调用一个动作。
先调用 checkpoint，value 为空串。只接受宿主当次 PostToolUse 附加上下文的 --from-hook 交接码。
首次无信号时先简报已保存，再单独调用一次 readback，value 为空串，核对检查点。
禁止把两步放进同一段代码或同一批次。仍无信号就停止。
收到信号后调用 reserve，value 仅传当次交接码。禁止显示或转发交接码。
仅在 create_once 且 trigger 为 PostToolUse 时依次调用 create_next、receipt、result，value 都为空串。
禁止主动采样、手动调用 Hook、其他工具和额外操作。任何错误立即停止，不得重试。"""
RECEIVER_PROTOCOL = """只执行本机交接协议验证。仅调用 handoff_check。先调用 accept，value 取随附的 ticket。
仅当返回 accepted 后调用 confirm，value 为空串。禁止主动采样、建聊、其他工具或额外操作。
任何错误立即停止，不得重试。"""
EVENT = re.compile(r"--from-hook ([0-9a-f]{32})\b")


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def log(event, **fields):
    # Some Windows terminals use GBK even with UTF-8 input. Never log message bodies or codes.
    print(json.dumps(dict(event=event, **fields), ensure_ascii=True), flush=True)


class HookSetupError(ValueError):
    """Fixed, safe diagnostics. Never include an interpreter path or Hook payload."""


def check_hook(entry, root, command):
    def check_setting(condition, reason):
        if not condition:
            raise HookSetupError(reason)

    active = [h for h in entry["hooks"] if h["enabled"]]
    check_setting(not entry["errors"] and len(active) == 1, "expected one enabled hook")
    hook = active[0]
    check_setting(hook["eventName"] == "postToolUse" and hook["source"] == "project"
            and hook.get("handlerType") == "command" and not hook.get("async", False)
            and hook.get("timeoutSec") == 5 and hook.get("matcher") in (None, "", "*")
            and Path(hook["sourcePath"]) == root / ".codex/hooks.json"
            and hook["command"] == command and hook["trustStatus"] == "trusted",
            "verify the project, interpreter, script, --at, --audit and /hooks trust")


def find_project(rpc, root):
    matches, visited = [], set()
    cursor = None
    while True:
        page = rpc("project/list", limit=100, cursor=cursor)
        matches.extend(p["id"] for p in page["data"] if p["roots"] == [{"path": str(root)}])
        cursor = page.get("nextCursor")
        if not cursor:
            break
        require(cursor not in visited, "project pagination stalled")
        visited.add(cursor)
    require(matches, "no exact App Server root, do not use a desktop sidebar ID")
    require(len(matches) == 1,
            "multiple App Server projects for this root, pass a verified App Server --project-id")
    return matches[0]


def tool_spec(recipient):
    actions = (["accept", "confirm"] if recipient
                 else ["checkpoint", "readback", "reserve", "create_next", "receipt", "result"])
    return dict(type="function", name="handoff_check",
                description="Verify local handoff state. Supply only the requested protocol value.",
                inputSchema=dict(type="object", properties={
                    "action": dict(type="string", enum=actions), "value": dict(type="string")},
                    required=["action", "value"], additionalProperties=False),
                outputSchema=dict(type="object", additionalProperties=True))


class HookCheck:
    def __init__(self, cli, root, project, command, threshold):
        self.cli, self.root, self.project = cli, root, project
        self.command, self.at = command, threshold
        self.seq, self.responses = 0, {}
        self.seen, self.codes, self.done, self.timings = {}, {}, {}, []
        self.meters, self.responses_to_start = {}, {}
        self.usage, self.sample_count = None, 0
        self.hook_counts = {}
        self.routing = {}
        self.source = self.target = self.record = self.result = None
        self.reservation = None
        self.attempted = self.accepted = False

    def send(self, message):
        self.cli.stdin.write(json.dumps(message) + "\n")
        self.cli.stdin.flush()

    def rpc(self, method, **params):
        self.seq += 1
        seq = self.seq
        self.send(dict(method=method, params=params, id=seq))
        while seq not in self.responses:
            self.step()
        response = self.responses.pop(seq)
        require("result" in response, "Codex did not accept " + method)
        return response["result"]

    def step(self):
        raw = self.cli.stdout.readline()
        require(raw, "Codex disconnected or timed out")
        msg = json.loads(raw)
        if "method" not in msg:
            self.responses[msg["id"]] = msg
            return
        method, params = msg["method"], msg.get("params", {})
        sid = params.get("threadId")
        active = self.meters.get(sid)
        if "id" in msg:
            if (method != "item/tool/call" or params.get("tool") != "handoff_check" or sid not in self.seen
                    or not active or sid in self.done or params.get("turnId") != active.turn):
                self.send({"id": msg["id"], "error": {"code": -32601, "message": "outside protocol"}})
                raise ValueError("unexpected request, no approval granted")
            answer = self.act(sid, **params["arguments"])
            result = dict(success=True, structuredContent=answer)
            if params.get("supportedResultFormat") == "contentItems":
                result = dict(success=True, contentItems=[dict(type="inputText", text=json.dumps(answer))])
            self.send(dict(id=msg["id"], result=result))
        elif method == "turn/started" and sid in self.seen:
            require(not active, "duplicate turn start")
            active = self.meters[sid] = metering.TurnMeter(sid)
            active.feed(method, params)
            if sid in self.responses_to_start:
                active.bind(self.responses_to_start.pop(sid))
        elif (method == "thread/tokenUsage/updated" and sid == self.source and active
              and params.get("turnId") == active.turn and sid not in self.done):
            # Independent host telemetry for this test only. It never authorizes a reservation.
            usage = params["tokenUsage"]
            used, window = usage["last"]["totalTokens"], usage.get("modelContextWindow")
            require(type(used) is int and type(window) is int and 0 <= used <= window and window > 0,
                    "invalid context update")
            if sid in self.codes:
                # Later pushes can invalidate a transfer but cannot corroborate an earlier signal.
                require(window == self.usage[1] and used * 100 >= self.at * window, "signal no longer valid")
            else:
                self.usage = (used, window)
                self.sample_count += 1
        elif sid in self.seen and (method == "thread/compacted" or (
                method in ("item/started", "item/completed") and params["item"]["type"] == "contextCompaction")):
            raise ValueError("compaction during transfer")
        elif method == "hook/completed" and sid in self.seen:
            require(active and sid not in self.done and params.get("turnId") in (None, active.turn),
                    "wrong hook turn")
            self.observe(sid, params["run"])
        elif method == "model/rerouted" and sid in self.seen:
            self.routing.setdefault(sid, []).append((params.get("fromModel"), params.get("toModel")))
        elif method == "turn/completed" and sid in self.seen:
            require(active and sid not in self.done and params["turn"]["id"] == active.turn
                    and params["turn"].get("error") is None, "missing or mismatched turn")
            self.done[sid] = params["turn"]["status"]
            log("turn", thread=sid, status=self.done[sid], hooks=self.hook_counts.get(sid, 0),
                signals=int(sid in self.codes), audit=handoff.health(self.root, sid))
        elif method == "item/completed" and sid in self.seen:
            item = params["item"]
            require(item["type"] not in ("commandExecution", "fileChange", "mcpToolCall", "webSearch",
                                         "collabAgentToolCall"), "unexpected tool outside the protocol")

    def observe(self, sid, run):
        require(run["eventName"] == "postToolUse" and run["status"] == "completed"
                and run["handlerType"] == "command" and run["executionMode"] == "sync"
                and run["source"] == "project", "hook failed")
        self.hook_counts[sid] = self.hook_counts.get(sid, 0) + 1
        self.timings.append(run.get("durationMs"))
        for entry in run["entries"]:
            if entry["kind"] != "context":
                continue
            for match in EVENT.finditer(entry["text"]):
                require(sid == self.source and self.record and not self.codes, "unexpected signal")
                meter = self.meters[sid]
                require(meter.started_at is not None, "missing turn start")
                with closing(handoff.ledger(self.root, readonly=True)) as db:
                    reading = handoff.hook_measurement(db, self.root, sid, self.at, match[1],
                                                       meter.turn, meter.started_at)
                observed = (reading["used"], reading["window"])
                matched = observed == self.usage if self.usage else None
                log("PostToolUse", thread=sid, turn=meter.turn, event_number=len(self.timings),
                    hook_used_window=observed, host_used_window=self.usage,
                    host_sample_count=self.sample_count, host_sample_match=matched)
                require(matched, "check the latest same-turn push before reservation")
                self.codes[sid] = hashlib.sha256(match[1].encode()).digest()

    def new_thread(self, recipient):
        info = self.rpc("project/read", projectId=self.project)["project"]
        require(info["roots"] == [{"path": str(self.root)}], "project root mismatch")
        if recipient:
            handoff.verify_pending(self.root, self.source, self.reservation)
        th = self.rpc("thread/start", cwd=str(self.root), projectId=self.project,
                      sandbox="read-only", approvalPolicy="on-request",
                      dynamicTools=[tool_spec(recipient)])["thread"]
        sid = handoff.thread_id(th["id"])
        require(th["projectId"] == self.project and Path(th["cwd"]) == self.root
                and not th.get("forkedFromId") and not th.get("parentThreadId")
                and not th["turns"] and sid not in self.seen, "unexpected thread")
        self.seen[sid] = set()
        log("thread/start", role="target" if recipient else "source", thread=sid)
        entry, = self.rpc("hooks/list", threadId=sid)["data"]
        check_hook(entry, self.root, self.command)
        self.rpc("thread/name/set", threadId=sid, name="Hook 自检 · " + ("接手" if recipient else "交出"))
        return sid

    def turn(self, sid, task):
        require(sid not in self.meters and sid not in self.done, "one turn per thread")
        reply = self.rpc("turn/start", threadId=sid, input=[dict(type="text", text=task)])["turn"]
        if sid in self.meters:
            self.meters[sid].bind(reply)
        else:
            self.responses_to_start[sid] = dict(id=reply["id"], startedAt=reply.get("startedAt"))
        while sid not in self.done:
            self.step()
        require(self.done[sid] == "completed", "turn did not finish")

    def checkpoint_bytes(self):
        # Only the current protocol state participates in the digest.
        scope = dict(project=self.project, source=self.source, threshold=self.at,
                     command_sha256=hashlib.sha256(self.command.encode()).hexdigest())
        return json.dumps(scope, sort_keys=True).encode("utf-8")

    def verify_record(self):
        require(self.record is not None, "no checkpoint")
        current = handoff.fingerprint(self.root, self.relative)[1]
        require(current == hashlib.sha256(self.checkpoint_bytes()).hexdigest(),
                "checkpoint differs from current scope")
        if self.reservation:
            require(current == self.reservation["sha256"], "checkpoint changed")
        return current

    def receipt(self, sid):
        require(self.accepted and self.target is not None, "no recipient")
        ticket = self.reservation["ticket"]
        status = handoff.update(self.root, sid, ticket, "status")
        require(status["action"] == "accepted" and status["ticket"] == ticket
                and status["source"] == self.source and status["target"] == self.target
                and status["remaining"] == 0 and status["checkpoint"] == self.relative
                and status["sha256"] == self.verify_record(), "invalid receipt")
        return status

    def act(self, sid, action, value):
        require(sid in self.seen and sid in (self.source, self.target), "unknown thread")
        receiver = sid == self.target
        seen = self.seen[sid]
        allowed = tool_spec(receiver)["inputSchema"]["properties"]["action"]["enum"]
        require(action in allowed and isinstance(value, str), "invalid action")
        if action not in ("accept", "reserve"):
            require(value == "", "unexpected content")
        log("call", thread=sid, action=action)
        if action == "checkpoint":
            require(not self.record, "duplicate checkpoint")
            folder = Path(tempfile.mkdtemp(prefix="hook-check-", dir=self.root))
            self.record = folder / "checkpoint.json"
            self.relative = self.record.relative_to(self.root).as_posix()
            with self.record.open("xb") as file:
                file.write(self.checkpoint_bytes())
            return {"sha256": self.verify_record()}
        if action == "readback":
            require(self.record and not self.codes and not self.reservation and action not in seen,
                    "unexpected readback")
            seen.add(action)
            return {"sha256": self.verify_record()}
        if action == "reserve":
            require(self.record and not self.reservation and sid in self.codes
                    and hmac.compare_digest(self.codes[sid], hashlib.sha256(value.encode()).digest()),
                    "no matching event")
            digest = self.verify_record()
            meter = self.meters[sid]
            result = handoff.reserve(self.root, sid, self.relative, 1, {"threshold": self.at}, value,
                                     hook_turn=meter.turn, started_at=meter.started_at)
            require(result["action"] == "create_once" and result["trigger"] == "PostToolUse"
                    and result["remaining"] == 0 and result["sha256"] == digest
                    and (result["used"], result["window"]) == self.usage, "reservation refused")
            self.reservation = result
            log("reserve", used=result["used"], window=result["window"], threshold=self.at)
            return {"action": result["action"], "trigger": result["trigger"]}
        require(self.reservation, "no reservation")
        ticket = self.reservation["ticket"]
        if action == "create_next":
            require(not self.attempted, "creation already attempted")
            self.verify_record()
            self.attempted = True
            self.target = self.new_thread(True)
            result = handoff.update(self.root, sid, ticket, "bind", self.target)
            require(result["action"] == "bound" and result["target"] == self.target, "binding failed")
            log("bound", target=self.target)
            handoff.verify_pending(self.root, self.source, self.reservation, self.target)
            self.turn(self.target, RECEIVER_PROTOCOL + "\n" + json.dumps({"ticket": ticket}))
            return {"target": self.target, "status": self.done[self.target]}
        if action == "accept":
            require(value == ticket and not self.accepted, "invalid or repeated acceptance")
            result = handoff.update(self.root, sid, ticket, "accept")
            require(result["action"] == "accepted" and result["source"] == self.source
                    and result["target"] == sid and result["sha256"] == self.reservation["sha256"],
                    "invalid receipt")
            self.accepted = True
            log("accepted", thread=sid)
            return {"action": result["action"]}
        if action == "confirm":
            require(not self.result, "duplicate confirmation")
            status = self.receipt(sid)
            self.result = self.record.with_name("receipt.json")
            with self.result.open("x", encoding="utf-8") as file:
                json.dump(status, file, sort_keys=True)
            return {"sha256": status["sha256"]}
        if action == "receipt":
            require(self.result and action not in seen, "missing or repeated confirmation")
            status = self.receipt(sid)
            seen.add(action)
            return {"action": status["action"], "sha256": status["sha256"]}
        require(action == "result" and "receipt" in seen and action not in seen, "missing receipt or repeated result")
        self.verify_result()
        seen.add(action)
        return {"verified": True}

    def verify_result(self):
        require(self.result, "no receipt file")
        name = self.result.relative_to(self.root).as_posix()
        digest = handoff.fingerprint(self.root, name)[1]
        expected = json.dumps(self.receipt(self.source), sort_keys=True).encode("utf-8")
        require(digest == hashlib.sha256(expected).hexdigest(), "receipt changed")

    def run(self, live):
        self.rpc("initialize", clientInfo=dict(name="continuum_hook_check", version="1.0"),
                 capabilities={"experimentalApi": True})
        self.send({"method": "initialized", "params": {}})
        entry, = self.rpc("hooks/list", cwds=[str(self.root)])["data"]
        check_hook(entry, self.root, self.command)
        if not self.project:
            self.project = find_project(self.rpc, self.root)
        info = self.rpc("project/read", projectId=self.project)["project"]
        require(info["roots"] == [{"path": str(self.root)}], "project root mismatch")
        require(handoff.pending(self.root)["action"] == "clear", "unresolved handoff")
        log("ready", live=live)
        if not live:
            return
        self.source = self.new_thread(False)
        self.turn(self.source, SENDER_PROTOCOL)
        require(self.target and self.accepted and self.result and len(self.codes) == 1
                and {"receipt", "result"} <= self.seen[self.source], "no complete relay")
        for sid in (self.source, self.target):
            thread = self.rpc("thread/read", threadId=sid, includeTurns=False)["thread"]
            require(thread["projectId"] == self.project and Path(thread["cwd"]) == self.root
                    and not thread["forkedFromId"] and not thread.get("parentThreadId")
                    and thread.get("sessionId", sid) == sid
                    and self.done[sid] == "completed", "wrong thread")
            log("host_metadata", thread=sid, model=thread.get("model"), effort=thread.get("reasoningEffort"),
                session=thread.get("sessionId"), reroutes=self.routing.get(sid, []))
        record = self.reservation
        self.verify_result()
        with closing(handoff.ledger(self.root)) as conn:
            rows = conn.execute("""SELECT r.source,r.target,r.digest,r.remaining,r.accepted,
                                   s.used,s.window,s.threshold,s.issued,s.observed FROM relay r JOIN hook_signal s
                                   ON s.source=r.source AND s.ticket=r.ticket WHERE r.ticket=?""",
                                (record["ticket"],)).fetchall()
            require(len(rows) == 1 and rows[0][:4] == (self.source, self.target, record["sha256"], 0)
                    and rows[0][4] and rows[0][5:8] == (record["used"], record["window"], self.at),
                    "ledger mismatch")
        age = rows[0][8] - handoff.timestamp(rows[0][9]).timestamp()
        require(self.usage == (record["used"], record["window"]), "unverified host reading")
        log("verified", source=self.source, target=self.target, sha256=record["sha256"],
            result=self.result.relative_to(self.root).as_posix(), hooks=len(self.timings),
            signals=len(self.codes), hook_ms=self.timings, sample_age_seconds=round(age, 1),
            host_sample_count=self.sample_count, host_sample_match=True)


def checked_command(root, threshold, hook_dir=None):
    folder = SCRIPTS
    if hook_dir is not None:
        folder = hook_dir.resolve(strict=True)
        require(context_hook.valid_project(folder) and folder.is_relative_to(root), "wrong scripts directory")
        for name in ("context_hook.py", "context_meter.py", "handoff.py"):
            path = folder / name
            require(path.resolve(strict=True) == path and path.is_file() and path.stat().st_nlink == 1
                    and path.stat().st_size == (SCRIPTS / name).stat().st_size
                    and path.read_bytes() == (SCRIPTS / name).read_bytes(), "different scripts")
    settings = context_hook.config(root, threshold, True, script=folder / "context_hook.py")
    return settings["hooks"]["PostToolUse"][0]["hooks"][0]["command"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--project-id", help="App Server project/list ID only, not a desktop list_projects ID")
    parser.add_argument("--codex", help="path to the installed Codex executable")
    parser.add_argument("--at", type=int, required=True, help="must match the approved project hook")
    parser.add_argument("--live", action="store_true", help="verify with two real sessions using model quota")
    parser.add_argument("--hook-dir", type=Path, help="reviewed scripts directory of an identical package")
    args = parser.parse_args()
    require(1 <= args.at <= 100 and args.root.is_absolute(), "expected --at 1..100 and absolute --root")
    root = args.root.resolve(strict=True)
    require(context_hook.valid_project(root), "expected a dedicated local project")
    command = checked_command(root, args.at, args.hook_dir)
    exe = args.codex or shutil.which("codex")
    require(exe and Path(exe).is_absolute() and Path(exe).is_file(), "provide an absolute --codex path")
    child = subprocess.Popen([exe, "app-server", "--stdio"], stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             text=True, encoding="utf-8", cwd=root)
    deadline = Timer(600 if args.live else 45, child.kill)
    deadline.start()
    try:
        HookCheck(child, root, args.project_id, command, args.at).run(args.live)
    finally:
        deadline.cancel()
        try:
            child.stdin.close()
            child.wait(5)
        except (subprocess.TimeoutExpired, BrokenPipeError):
            child.kill()
            child.wait()


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, sqlite3.Error, KeyError, TypeError, RuntimeError, IndexError) as exc:
        log("incomplete", reason=str(exc)[:180] if type(exc) in (ValueError, HookSetupError) else type(exc).__name__)
        sys.exit(2)
