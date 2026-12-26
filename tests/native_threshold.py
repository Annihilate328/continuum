"""Opt-in native ledger workload for verify_threshold. No standalone host connection."""
from contextlib import closing
import hashlib
import json
from pathlib import Path
import random
import secrets
import sys
import tempfile
import uuid

from verify_hooks import handoff, log
from verify_threshold import SEND
import dispatch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "desktop/live"))
import agent_models
import dialogue
import server_relay
import store
import workspaces as ws

require = dispatch.require
GOAL = "核对两批三位数读数，按批统计达到 995 的条数，再汇总为一份验收文件。"
SAVE = SEND.replace("frozen", "saved").replace("已冻结", "已保存")
PENDING = "依据原件摘要和两批统计计算总数，交付本批次唯一报告。"
RECEIVE = """只操作 continuity_check。先单独调用 take，id 为空串，value 为随附票据。不要显示票据。
收到 taken 后，计算 terms 中两个数之和，结果格式是 label 的值、斜杠和十进制整数和，不加空格。
另起一次独立工具调用 deliver，id 为空串，value 填上述完整结果。仅在收到 delivered 后最终只回复该结果。
不要读写文件，禁止其他工具、额外建聊、重试或展示票据。失败立即停止。"""


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def write_once(path, data):
    raw = (json.dumps(data, sort_keys=True, ensure_ascii=False) + "\n").encode()
    with path.open("xb") as file:
        file.write(raw)
    require(path.read_bytes() == raw, "verify artifact bytes")
    return digest(raw)


class Batch:
    """Only the test driver touches generated data. Both controllers are actual host turns."""

    instructions = RECEIVE

    def __init__(self, rows):
        self.rows = rows

    def preflight(self, args):
        require(type(self.rows) is int and self.rows > 0, "check row count")
        self.lines = self.rows * 100 < 65 * args.expect_window
        tokens = self.rows * (2 if self.lines else 1)
        require(65 * args.expect_window <= tokens * 100 <= 85 * args.expect_window,
                "size both batches against the measured host window")
        require(self.rows * (4 if self.lines else 3) + 2048 <= 1_048_576,
                "input too long, use one reading per line with half the rows")
        require(ws.ROOT == ROOT and not args.root.is_relative_to(ROOT),
                "use a dedicated project outside the development tree")
        require(not (args.root / "delivery.json").exists(), "verify earlier result")
        log("batch", rows=self.rows, threshold=80, layout="lines" if self.lines else "packed")

    def retry_marker(self, args, marker, report):
        """One reviewed retry for a refused initial input, never for a started or ambiguous turn."""
        require(report.parent == args.root.parent and report.suffix == ".jsonl"
                and report.resolve(strict=True) == report, "use the isolated sibling attempt log")
        events = [json.loads(line) for line in handoff.read_checkpoint(report.parent, report.name)[1].splitlines()]
        require([e["event"] for e in events] == ["batch", "isolated", "process", "ready", "request",
                "thread", "request", "exit", "stopped"], "unexpected or incomplete attempt")
        batch, init, process, ready, start, thread, turn, end, error = events
        require(self.lines and batch["rows"] == self.rows * 2 and batch["rows"] * 3 > 1_048_576
                and ready["live"] is True and ready["expected_window"] == args.expect_window
                and batch["threshold"] == ready["threshold"] == 80 and start["method"] == "thread/start"
                and thread["method"] == "thread/start" and start["number"] == turn["number"] == 1
                and turn["method"] == "turn/start" and error["error"] == "Refused"
                and error["reason"] == "turn/start" and end["pid"] == process["pid"] and end["status"] == 0,
                "only a refused oversize first input can be retried")
        self.refused = handoff.thread_id(thread["thread"])
        self.original_request = handoff.thread_id(init["request"])
        prior_db = Path(init["db"])
        record = handoff.read_checkpoint(marker.parent, marker.name)[1].decode("ascii")
        require(prior_db.parent.parent == ROOT / "dist" and prior_db.parent.name.startswith("native-check-")
                and prior_db.name == "control.db" and not any(ws.directory(prior_db.parent).iterdir())
                and len(record) == 35 and record.endswith(".md") and uuid.UUID(hex=record[:-3]).hex == record[:-3]
                and not (args.root / record).exists() and handoff.health(args.root, self.refused)["action"] == "unverified",
                "check prior writes or Hook side effects")
        if handoff.ledger_path(args.root).exists():
            with closing(handoff.ledger(args.root, readonly=True)) as db:
                tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                require(tables == {"hook_health", "hook_signal"} and not db.execute(
                    "SELECT 1 FROM hook_signal LIMIT 1").fetchone(), "check existing grants or transfers")
        return marker.with_name("verify-threshold-refused.once")

    def confirm_unstarted(self, client):
        loaded = client.rpc("thread/loaded/list", limit=100)
        require(not loaded.get("nextCursor") and not loaded["data"], "unexpected active thread")
        page = client.rpc("thread/list", limit=100, cwd=str(self.root))
        require(not page.get("nextCursor") and not any(t["id"] == self.refused for t in page["data"]),
                "previous thread persisted, verify manually")
        log("refused_input_reviewed", prior_thread=self.refused, original_request=self.original_request)

    def prepare(self, stack, args, record):
        self.root, self.project, self.record = args.root, args.project_id, record
        self.request = getattr(self, "original_request", None) or str(uuid.uuid4())
        self.label = secrets.token_hex(6)
        self.goal = dict(action="task.create", goal=GOAL, profile="simple", reason="两批读数求和，逐项核对原始记录。")
        # This isolated test process must never open the normal console database.
        parent = ws.directory(ROOT / "dist", create=True)
        self.directory = ws.directory(Path(tempfile.mkdtemp(prefix="native-check-", dir=parent)))
        stack.callback(setattr, dialogue, "DB", dialogue.DB)
        self.db = dialogue.DB = self.directory / "control.db"
        require(not self.db.exists(), "expected a fresh control database")
        self.file = self.root / "delivery.json"
        log("isolated", db=str(self.db), request=self.request)

    def prompt(self):
        self.digits = "".join(random.choices("0123456789", k=self.rows * 3))
        self.input_data = ("\n".join(self.digits[i:i+3] for i in range(0, len(self.digits), 3))
                           if self.lines else self.digits)
        self.original = digest(self.input_data.encode("ascii"))
        return (GOAL + " 每三位代表一次读数，前半和后半各一批。由 checkpoint 按原文自动分批统计并保存进度。"
                "交接由宿主负责，此回合仅完成分批核对，禁止自行汇总或复述原文。\n" +
                self.input_data + "\n" + SAVE)

    def checkpoint(self, client, sid, turn):
        self.source = server_relay.Controller(client, sid, self.project)
        row = self.source.record(None, self.goal, request_id=self.request)
        self.tid, self.pid = row["task"], row["project"]
        require(row["version"] == 2 and row["status"] == "running" and not row["reused"], "wrong source task")
        state = store.snapshot(self.db)
        project, = state["projects"]
        rev = agent_models.selection(state["events"], self.pid, agent_models.CONTEXT)["revision"]
        agent_models.update(self.db, dict(project_id=self.pid, revision=rev, created_at=project["created_at"],
                                         context=dict(mode="auto", at=80, warn=75)))
        half = self.rows // 2
        values = [int(self.digits[i:i+3]) for i in range(0, len(self.digits), 3)]
        self.terms = [sum(n >= 995 for n in batch) for batch in (values[:half], values[half:])]
        self.saved = dict(task=self.tid, request=self.request, source=sid, turn=turn, version=2, pending=PENDING,
                          original=self.original, rows=self.rows, terms=self.terms, label=self.label)
        sha = write_once(self.root / self.record, self.saved)
        log("native_task", task=self.tid, version=2, original=self.original, project=self.pid)
        return server_relay.NativeTransfer(self.source, self.tid, self.record, sha, PENDING)

    def readback(self, transfer):
        require(handoff.fingerprint(self.root, self.record) == (self.record, transfer.expected),
                "changed source checkpoint")
        self.source.identity()

    def recipient(self, client, sid):
        self.target = server_relay.Controller(client, sid, self.project)

    def take(self, client, sid, transfer, accepted):
        receipt = self.target.resume(self.tid, accepted["ticket"])
        require(receipt["action"] == "accepted" and not receipt["reused"] and receipt["owner"] == sid
                and receipt["task"] == self.tid and receipt["project"] == self.pid and receipt["version"] == 2
                and receipt["pending"] == PENDING and receipt["goal"] == GOAL and receipt["remaining"] == 0
                and receipt["status"] == "running", "native receipt differs from the original task")
        prior = self.target.record(None, self.goal, request_id=self.request)
        require(prior["reused"] and prior["task"] == self.tid and prior["version"] == 2, "request was split")
        name, raw = handoff.read_checkpoint(self.root, receipt["checkpoint"])
        data = json.loads(raw)
        require(name == self.record and digest(raw) == transfer.expected and data == self.saved,
                "mismatched task after acceptance")
        # Read-only authorization probe, never reactivate or impersonate a retired controller.
        with closing(store._connect(self.db, readonly=True)) as db:
            with self.target._bind():
                dialogue.native_record(db, self.pid, self.tid, sid)
                try:
                    dialogue.native_record(db, self.pid, self.tid, transfer.sid)
                except store.StoreError as error:
                    require(error.code == "blocked", "unexpected authorization failure")
                else:
                    raise dispatch.Blocked("retired owner still permitted")
        log("native_accepted", task=self.tid, owner=sid, version=2, original_request=True, retired_owner_blocked=True)
        result = data["label"] + "/" + str(sum(data["terms"]))
        return dict(action="taken", terms=data["terms"], label=data["label"], pending=PENDING), result

    def deliver(self, client, sid, value):
        require(self.target.identity() == (sid, self.project), "wrong recipient")
        artifact = dict(self.saved, owner=sid, result=value, delivery_turn=self.target.turn)
        sha = write_once(self.file, artifact)
        row = self.target.record(self.tid, dict(action="task.transition", status="completed",
                                               expected_version=2, evidence=sha))
        require(row["task"] == self.tid and row["version"] == 3 and row["status"] == "completed",
                "check task closure")
        return sha

    def verify(self, transfer, target, target_turn, sha, answer):
        state = store.snapshot(self.db)
        task, = state["tasks"]
        events = state["events"]
        created, = [e for e in events if e["kind"] == "task.create"]
        frozen, = [e for e in events if e["kind"] == "native.frozen"]
        accepted, = [e for e in events if e["kind"] == "native.accepted"]
        done, = [e for e in events if e["status"] == "completed"]
        require(created["id"] < frozen["id"] < accepted["id"] < done["id"] and
                all(e["task_id"] == self.tid for e in (created, frozen, accepted, done)) and
                task["id"] == self.tid and task["version"] == 3 and task["status"] == "completed"
                and done["evidence"] == sha, "verify the single native task timeline")
        require(frozen["evidence"]["owner"] == transfer.sid and accepted["evidence"]["owner"] == target
                and frozen["evidence"]["server_project"] == self.project and
                frozen["evidence"]["sha256"] == transfer.expected == accepted["evidence"]["sha256"]
                and handoff.fingerprint(self.root, self.record) == (self.record, transfer.expected),
                "verify identities and immutable progress")
        raw = self.file.read_bytes()
        # Independent recount with fixed-width strings, without the sender's intermediate totals.
        counts = [0, 0]
        require(len(self.digits) == self.rows * 3 and self.digits.isascii() and self.digits.isdigit(),
                "wrong batch dimensions")
        for i in range(0, len(self.digits), 3):
            if self.digits[i:i+3] >= "995":
                counts[int(i >= (self.rows // 2) * 3)] += 1
        hits = sum(counts)
        if self.lines:
            rows = self.input_data.split("\n")
            require(len(rows) == self.rows and all(len(n) == 3 for n in rows)
                    and "".join(rows) == self.digits, "invalid line-oriented batch")
        else:
            require(self.input_data == self.digits, "packed input changed")
        expected = dict(source=transfer.sid, turn=transfer.source_turn, task=task["id"], request=self.request,
                        original=digest(self.input_data.encode("ascii")), rows=self.rows, label=self.label,
                        terms=counts, pending=PENDING, version=2)
        calculated = self.label + "/" + str(hits)
        report = dict(expected, owner=target, delivery_turn=target_turn, result=calculated)
        _, progress = handoff.read_checkpoint(self.root, self.record)
        require(digest(raw) == sha and digest(progress) == transfer.expected and answer == calculated
                and json.loads(raw) == report and json.loads(progress) == expected,
                "verify both batch counts, original identities and delivered result")
        return dict(task=self.tid, request=self.request, native_project=self.pid, task_version=3,
                    project=self.project, delivery=self.file.name, rows=self.rows, total_hits=hits,
                    retired_owner_blocked=True, accepted_count=1, deliveries=1)
