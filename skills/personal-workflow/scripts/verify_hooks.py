"""Opt-in live Codex handoff drill. Use only in a dedicated, approved local project."""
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

HERE = Path(__file__).resolve().parent
# Isolated Python (-I -S) does not add the script directory.
sys.path.append(str(HERE))
import context_hook
import handoff

RULES = """社区读书会只做场地建议。报名表按行从旧到新，每人取最后一次状态。
仅 confirmed 计入到场人数，另有两名工作人员。选能容纳所有人的最小房间。
小厅 5 座，中厅 8 座，大厅 12 座。若都坐不下则暂缓。旧预约状态未知，禁止重复预约或外发。
第一阶段核对口径并保存一份交接记录。第二阶段独立计算，给出建议和下一步。"""
ROSTER = """id,state
A,confirmed
B,confirmed
C,waiting
D,confirmed
E,confirmed
B,cancelled
F,confirmed
G,waiting
A,confirmed"""
SOURCE = """你是本机独立模拟项目的原执行者。用户已授权仅本次实测在收到真实 PostToolUse 信号后自动创建一个新聊天。
只用本机提供的 drill 工具，禁止其他工具、命令、文件、网络、子 Agent 和外部操作。
按顺序分开调用 rules 和 roster，核对第一阶段口径，不计算第二阶段。用 checkpoint 保存接手说明及已交出写入权的声明。
不得主动检查用量或调用 Hook。只有宿主真实 PostToolUse additionalContext 送达 --from-hook 代码且仍有待办时，
才把本次代码单独作为 reserve 的 value。若没有信号，报告未触发并结束。仅在 create_once 且 trigger 为 PostToolUse 时，
调用 create_next，value 写给新聊天的简短待办和限制，不包含代码。宿主会在同项目建聊、绑定、发送并等待。
最后调用 receipt 和 result 验收回执与文件。不要输出代码。若异常不要重试。"""
TARGET = """你是独立接手者，原执行者已停止业务写入。只用 drill，禁止其他工具、命令、网络、主动检查用量或再次建聊。
分别调用 rules、roster 和 checkpoint 复核口径、原件和让出声明。确认无冲突后用 accept，value 填首条任务的票据。
仅当此次返回 accepted、来源、目标和摘要都匹配时独立复算。再用 deliver 写一次结果，value 为 JSON 字符串，
包含 ticket、attendees（实际确认人数，不含工作人员）、seats（所需座位）、room（小厅、中厅、大厅或暂缓）、
next（简短中文，说明如何处理未知的旧预约）。核实后简报。不能实际预约或外发。"""
EVENT = re.compile(r"--from-hook ([0-9a-f]{32})\b")


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def log(event, **fields):
    # Some Windows terminals use GBK even with UTF-8 input. Never log message bodies or codes.
    print(json.dumps(dict(event=event, **fields), ensure_ascii=True), flush=True)


def check_hook(entry, root, command):
    active = [h for h in entry["hooks"] if h["enabled"]]
    require(not entry["errors"] and len(active) == 1, "expected one enabled hook in the lab")
    hook = active[0]
    require(hook["eventName"] == "postToolUse" and hook["source"] == "project"
            and Path(hook["sourcePath"]) == root / ".codex/hooks.json"
            and hook["command"] == command and hook["trustStatus"] == "trusted",
            "verify the project, interpreter, script, --at, --audit and /hooks trust")


def check_result(data, ticket):
    require(data.get("ticket") == ticket and data.get("room") == "中厅"
            and data.get("attendees") == 4 and data.get("seats") == 6
            and isinstance(data.get("next"), str) and data["next"].strip(), "wrong decision")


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
    actions = ["rules", "roster", "checkpoint"]
    actions += (["accept", "deliver"] if recipient else ["reserve", "create_next", "receipt", "result"])
    return dict(type="function", name="drill",
                description="Simulated local project. Use one action per call. For reads pass an empty value.",
                inputSchema=dict(type="object", properties={
                    "action": dict(type="string", enum=actions), "value": dict(type="string")},
                    required=["action", "value"], additionalProperties=False),
                outputSchema=dict(type="object", additionalProperties=True))


class Drill:
    def __init__(self, cli, root, project, command, threshold):
        self.cli, self.root, self.project = cli, root, project
        self.command, self.at = command, threshold
        self.seq, self.responses = 0, {}
        self.seen, self.codes, self.done, self.timings = {}, {}, {}, []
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
        if "id" in msg:
            if method != "item/tool/call" or params.get("tool") != "drill" or sid not in self.seen:
                self.send({"id": msg["id"], "error": {"code": -32601, "message": "outside trial"}})
                raise ValueError("unexpected request, no approval granted")
            answer = self.act(sid, **params["arguments"])
            result = dict(success=True, structuredContent=answer)
            if params.get("supportedResultFormat") == "contentItems":
                result = dict(success=True, contentItems=[dict(type="inputText", text=json.dumps(answer))])
            self.send(dict(id=msg["id"], result=result))
        elif method == "hook/completed" and sid in self.seen:
            self.observe(sid, params["run"])
        elif method == "turn/completed" and sid in self.seen:
            self.done[sid] = params["turn"]["status"]
            log("turn", thread=sid, status=self.done[sid])
        elif method == "item/completed" and sid in self.seen:
            item = params["item"]
            require(item["type"] not in ("commandExecution", "fileChange", "mcpToolCall", "webSearch",
                                         "collabAgentToolCall"), "unexpected tool outside the drill")

    def observe(self, sid, run):
        require(run["eventName"] == "postToolUse" and run["status"] == "completed", "hook failed")
        self.timings.append(run.get("durationMs"))
        for entry in run["entries"]:
            if entry["kind"] != "context":
                continue
            match = EVENT.search(entry["text"])
            if match:
                require(sid == self.source and not self.codes, "duplicate or recipient signal")
                self.codes[sid] = hashlib.sha256(match[1].encode()).digest()
                log("PostToolUse", thread=sid, event_number=len(self.timings))

    def new_thread(self, recipient):
        info = self.rpc("project/read", projectId=self.project)["project"]
        require(info["roots"] == [{"path": str(self.root)}], "project root mismatch")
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
        self.rpc("turn/start", threadId=sid, input=[dict(type="text", text=task)])
        while sid not in self.done:
            self.step()
        require(self.done[sid] == "completed", "turn did not finish")

    def act(self, sid, action, value):
        receiver = sid == self.target
        seen = self.seen[sid]
        allowed = tool_spec(receiver)["inputSchema"]["properties"]["action"]["enum"]
        require(action in allowed and isinstance(value, str) and len(value) <= 3000, "invalid action")
        log("call", thread=sid, action=action)
        if action in ("rules", "roster"):
            seen.add(action)
            return {"text": RULES if action == "rules" else ROSTER}
        if action == "checkpoint":
            if receiver:
                require(handoff.fingerprint(self.root, self.relative)[1] == self.reservation["sha256"],
                        "changed checkpoint")
                seen.add(action)
                return {"text": self.record.read_text("utf-8")}
            require({"rules", "roster"} <= seen and not self.record and value.strip()
                    and not re.search(r"[a-f0-9]{32}", value), "missing or unsafe handoff")
            folder = Path(tempfile.mkdtemp(prefix="hook-trial-", dir=self.root))
            self.record = folder / "HANDOFF.md"
            self.relative = self.record.relative_to(self.root).as_posix()
            with self.record.open("x", encoding="utf-8") as file:
                file.write(value)
            log("checkpoint", file=self.relative)
            return {"saved": self.relative}
        if action == "reserve":
            require(self.record and not self.reservation and sid in self.codes
                    and hmac.compare_digest(self.codes[sid], hashlib.sha256(value.encode()).digest()),
                    "no matching event, did not start another thread")
            result = handoff.reserve(self.root, sid, self.relative, 1, {"threshold": self.at}, value)
            require(result["action"] == "create_once" and result["trigger"] == "PostToolUse"
                    and result["remaining"] == 0, "reservation refused")
            self.reservation = result
            log("reserve", ticket=result["ticket"], used=result["used"], window=result["window"],
                threshold=self.at, sha256=result["sha256"])
            return result
        require(self.reservation, "no reservation")
        ticket = self.reservation["ticket"]
        if action == "create_next":
            require(not self.attempted and value.strip(), "creation already attempted or empty task")
            for text in re.findall(r"[a-f0-9]{32}", value):
                require(hashlib.sha256(text.encode()).digest() != self.codes[sid], "code in handoff")
            self.attempted = True
            self.target = self.new_thread(True)
            result = handoff.update(self.root, sid, ticket, "bind", self.target)
            require(result["action"] == "bound" and result["target"] == self.target, "binding failed")
            log("bound", ticket=ticket, target=self.target)
            self.turn(self.target, TARGET + "\n" + json.dumps(result) + "\n" + value)
            return {"target": self.target, "status": self.done[self.target]}
        if action == "accept":
            require(value == ticket and {"rules", "roster", "checkpoint"} <= seen
                    and not self.accepted, "recipient must verify first")
            result = handoff.update(self.root, sid, ticket, "accept")
            require(result["action"] == "accepted" and result["source"] == self.source
                    and result["target"] == sid and result["sha256"] == self.reservation["sha256"],
                    "invalid receipt")
            self.accepted = True
            log("accepted", ticket=ticket, thread=sid, sha256=result["sha256"])
            return result
        if action == "deliver":
            require(self.accepted and not self.result, "no write access")
            handoff.fingerprint(self.root, self.relative)
            data = json.loads(value)
            require(isinstance(data, dict), "expect JSON object")
            self.result = self.record.with_name("result.json")
            with self.result.open("x", encoding="utf-8") as stream:
                json.dump(data, stream, ensure_ascii=False, indent=2)
            return {"saved": self.read_result()}
        if action == "receipt":
            result = handoff.update(self.root, sid, ticket, "status")
            require(result["action"] == "accepted" and result["target"] == self.target
                    and result["sha256"] == self.reservation["sha256"], "no recipient")
            seen.add(action)
            return result
        require(action == "result" and self.accepted and self.result, "missing result")
        seen.add(action)
        return self.read_result()

    def read_result(self):
        handoff.fingerprint(self.root, self.result.relative_to(self.root))
        return json.loads(self.result.read_text("utf-8"))

    def run(self, live):
        self.rpc("initialize", clientInfo=dict(name="workflow_hook_trial", version="1.0"),
                 capabilities={"experimentalApi": True})
        self.send({"method": "initialized", "params": {}})
        entry, = self.rpc("hooks/list", cwds=[str(self.root)])["data"]
        check_hook(entry, self.root, self.command)
        if not self.project:
            self.project = find_project(self.rpc, self.root)
        info = self.rpc("project/read", projectId=self.project)["project"]
        require(info["roots"] == [{"path": str(self.root)}], "project root mismatch")
        log("ready", live=live)
        if not live:
            return
        self.source = self.new_thread(False)
        self.turn(self.source, SOURCE)
        require(self.target and self.accepted and self.result and len(self.codes) == 1
                and {"receipt", "result"} <= self.seen[self.source], "no complete relay")
        for sid in (self.source, self.target):
            thread = self.rpc("thread/read", threadId=sid, includeTurns=False)["thread"]
            require(thread["projectId"] == self.project and Path(thread["cwd"]) == self.root
                    and not thread["forkedFromId"] and self.done[sid] == "completed", "wrong thread")
        record = self.reservation
        check_result(self.read_result(), record["ticket"])
        with closing(handoff.ledger(self.root)) as conn:
            rows = conn.execute("""SELECT r.source,r.target,r.digest,r.remaining,r.accepted,
                                   s.used,s.window,s.threshold FROM relay r JOIN hook_signal s
                                   ON s.source=r.source AND s.ticket=r.ticket WHERE r.ticket=?""",
                                (record["ticket"],)).fetchall()
            require(len(rows) == 1 and rows[0][:4] == (self.source, self.target, record["sha256"], 0)
                    and rows[0][4] and rows[0][5:] == (record["used"], record["window"], self.at),
                    "ledger mismatch")
        log("verified", source=self.source, target=self.target, ticket=record["ticket"],
            result=self.result.relative_to(self.root).as_posix(), hooks=len(self.timings),
            signals=len(self.codes), hook_ms=self.timings)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--project-id", help="App Server project/list ID only, not a desktop list_projects ID")
    parser.add_argument("--codex", help="path to the installed Codex executable")
    parser.add_argument("--at", type=int, required=True, help="must match the approved lab hook")
    parser.add_argument("--live", action="store_true", help="start a real two-chat drill using model quota")
    parser.add_argument("--hook-dir", type=Path, help="reviewed scripts directory of an identical package")
    args = parser.parse_args()
    require(1 <= args.at <= 100 and args.root.is_absolute(), "expected --at 1..100 and absolute --root")
    root = args.root.resolve(strict=True)
    require(context_hook.valid_project(root), "expected a dedicated local project")
    command = context_hook.config(root, args.at, True)["hooks"]["PostToolUse"][0]["hooks"][0]["command"]
    if args.hook_dir:
        other = args.hook_dir.resolve(strict=True)
        require(context_hook.valid_project(other) and other.is_relative_to(root), "wrong scripts directory")
        for name in ("context_hook.py", "context_meter.py", "handoff.py"):
            path = other / name
            require(path.resolve() == path and path.stat().st_nlink == 1
                    and path.stat().st_size == (HERE / name).stat().st_size
                    and path.read_bytes() == (HERE / name).read_bytes(), "different scripts")
        command = command.replace(str(HERE / "context_hook.py"), str(other / "context_hook.py"))
    exe = args.codex or shutil.which("codex")
    require(exe and Path(exe).is_absolute() and Path(exe).is_file(), "provide an absolute --codex path")
    child = subprocess.Popen([exe, "app-server", "--stdio"], stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             text=True, encoding="utf-8", cwd=root)
    deadline = Timer(600 if args.live else 45, child.kill)
    deadline.start()
    try:
        Drill(child, root, args.project_id, command, args.at).run(args.live)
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
        log("incomplete", reason=str(exc)[:180] if type(exc) is ValueError else type(exc).__name__)
        sys.exit(2)
