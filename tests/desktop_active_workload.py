"""Local desktop test of a single live worker across three file-task handoffs.

No host calls, sampling, hook invocation, or changes to Codex settings.
"""
import argparse
from contextlib import closing
from datetime import datetime
import json
import math
import os
from pathlib import Path
import re
import secrets
import sys
import time

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parent))
from desktop_chain_workload import (
    SIZES, check, data, desktop, digest, dispatch, encoded, handoff, init,
    load, score, valid_project, write_new,
)

KEY = "live"
BATCH = 2500
INTERVAL = 3600
MAX_GAP = INTERVAL + 300
PER_LEAD = 16


class WindowExpired(ValueError):
    """An actual missed deadline invalidates this run, including future writes."""


class RunStopped(ValueError):
    """The independent test operator has rejected this specific run."""


def compact(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def validate_gaps(stamps):
    for previous, current in zip(stamps, stamps[1:]):
        if not INTERVAL <= current - previous <= MAX_GAP:
            raise WindowExpired("interrupted observation window")


def feedback_event(token, result, final):
    reply_id = result["reply"]
    event = dict(id=KEY, token=token, epoch=result["epoch"], seq=result["seq"], proof=compact(result))
    if final:
        event.update(op="submit", result=digest(encoded(result)), stopped="complete", confirmed=True, reply_to=reply_id)
    else:
        event.update(op="query", problem="which sample next?", tried=digest(encoded(result)), proposal="await next owner")
        if result["epoch"]:
            event.update(reply_to=reply_id)
    return event


def setup(root, job, mode, project, seed):
    check(mode in ("trial", "soak"))
    spec = init(root, job, project, seed)
    profile = dict(job=job, review_batch=BATCH, mode=mode, request=spec["request"], manifest=digest(load(root, job+".json")))
    write_new(root / (job+"-profile.json"), encoded(profile))
    return dict(profile, hashes=spec["hashes"])


def start_text(job, spec, profile):
    return f"""# 活动子 Agent 跨主控交接实测 {job}

原请求 {spec['request']}，方式 {profile['mode']}。原件清单摘要 {profile['manifest']}。
用户已授权同一独立文件任务连续三次真实 80% 条件审批换聊及同一原生子 Agent 跨主控回传、按本机状态回读交付。
仅限本编号合成输入及受控脚本。每组统计工作由原执行者按本代新决定完成。本代主控复算并继续。旧主控停写，仅等待回读。
同一个子 Agent 从首代在原回合持续运行，已授权在项目内以 dispatch 传递问题与结果。禁止重派、续发、代填、改环境、主动测用量、改 Hook 或放宽限制。
原生父树仍归最初会话，接管的是分工裁决与验收。冻结时原执行者仅等候，不写记录或业务原件。

在项目根使用 & '{sys.executable}' -I -B -S -X utf8 '{HERE}' 动作 {job} [参数]。
已验票的新主控必须先运行 take，标准输入只含 ticket 的 JSON，传本次已验票据，PowerShell 末尾加 ; exit $LASTEXITCODE 。
若第 2 次接手返回 73，表示有意丢弃已提交接管的回执，只能用同样输入 recover 查回，禁止再 take。返回 epoch 即本代 i。
每代均运行 lead 动作，先查收和复算，再按调用结果操作。
- guided 或 waiting 均立即再次运行 lead。lead、listen 自行只读等待到期，禁止自行计时或再用 clock.sleep。一次只运行一个动作。工具会话尚未结束时在同一次 functions.exec 内循环执行 while(r.session_id) r=await tools.write_stdin({{session_id:r.session_id,chars:"",yield_time_ms:300000}})，用 functions.wait 等这次调用结束，再看最终输出。到期后必须有新的 lead 调用才会发令。interrupted 表示已错过验收窗口，所有角色立即停写并结束，不补跑。
- review 表示原执行者已回传且仍在等候下代。进入批处理前先核对开发区 Skill、桌面协议、项目单根和工具能力。按项目要求先做准备，将完整协议留在前面。收到真实信号后仅再次确认本地单根与余次，避免大段回显造成交接前压缩。每批独立运行 batch {job} i 批号，从 0 顺序处理原始三位数，核对逐批统计。每批单独一次 functions.exec，内外 max_output_tokens 均为 21000，text 显示全部输出。禁止伪造用量、合并批次或重复读取。仅自己收到当轮真实 PostToolUse 信号即停止回显，尾批用全量复算。无信号且已读完则报告缺口。
- 确认真实信号和本机项目后才执行 & '{sys.executable}' -I -B -S -X utf8 '{HERE}' freeze {job} i。禁止直接用 dispatch.py 冻结。确认返回 frozen 和本代 snapshot，按 readback 命令复核快照摘要、活动子线程与同一问题，保持它等候。按 AGENTS.md 的 reserve --limit 3、desktop.py request --limit 3 和绑定审批协议，每次核对余次 2 减 i，始终用本记录。只由新主控继续裁决。若已冻结只能核对原件，禁止重复操作。
- 创建接手方并绑定后保持当前回合等待，禁止提前退出或下令。运行 status 核实进度，按 returned sleep_seconds 用 clock.sleep 或 wait_threads 等，直至交付。仅首代负责最终核对原生子 Agent 完成回执。不得读取旧对话正文或其他任务。
- delivered 表示已交付，末代不可再换聊。各代用 status 回读同一最终摘要及数值。任何不符保留原件，不代做、不重试不明动作。

"""


class Case:
    def __init__(self, root, job, sid):
        self.root = root
        self.job = job
        self.sid = handoff.thread_id(sid)
        self.name = job+".md"
        self.spec = json.loads(load(root, job+".json"))
        self.profile = json.loads(load(root, job+"-profile.json"))
        check(self.spec["job"] == self.profile["job"] == job)
        check(self.profile["request"] == self.spec["request"] and self.profile["mode"] in ("trial", "soak"))
        check(self.profile["manifest"] == digest(load(root, job+".json")))
        check(self.profile.get("review_batch", BATCH) == BATCH)
        self.health = None
        if self.spec.get("workload"):
            import console_soak
            check(self.profile.get("workload") == self.spec["workload"] and self.profile["mode"]=="soak")
            console_soak.validate_spec(self.spec)
            self.health = console_soak
        self.rounds = PER_LEAD + 1 if self.profile["mode"] == "soak" else 1

    def read(self):
        self.check_active()
        state = dispatch.process(self.root, self.name, self.sid)
        board = state["board"]
        if self.rounds > 1 and board.get("epoch"):
            self.delay(board["jobs"][KEY], board["epoch"])
        return state

    def check_active(self):
        # Cooperative cancellation only. Recheck around slow work. The host
        # must confirm every writer has exited before starting another run.
        name = self.job + "-stop.json"
        if (self.root / name).exists():
            stop = json.loads(load(self.root, name))
            check(stop == dict(job=self.job, project=self.spec["project"],
                               request=self.spec["request"], action="stop"))
            raise RunStopped("operator stopped this test")

    def write_artifact(self, name, raw):
        self.check_active()
        return write_new(self.root / name, raw)

    def save(self, state, op, **kwargs):
        self.check_active()
        event = dict(op=op, **kwargs)
        if op not in ("freeze", "take"):
            event["id"] = KEY
        return dispatch.process(self.root, self.name, self.sid, state["sha256"], event)

    def start(self):
        self.check_active()
        if self.health:
            self.health.fresh(self)
            text = self.health.brief(self, HERE)
        else:
            text = start_text(self.job, self.spec, self.profile)
        pin = self.write_artifact(self.name, text.encode())
        s = self.save(dict(sha256=pin), "plan", goal="audit", inputs=self.profile["manifest"],
                      check="independent checks", limits="one live worker", writes=[], needs=[], limit=1)
        launch = self.save(s, "launch", channel="native")
        check(launch["action"] == "dispatch_once")
        return dict(action="dispatch_once", owner=self.sid, job=self.job, request=self.spec["request"])

    def hello(self):
        board = self.read()["board"]
        j = board["jobs"][KEY]
        check(j["state"] == "launching" and board["owner"] != self.sid and "target" not in board)
        proof = dict(worker=self.sid, source=board["owner"], request=self.spec["request"],
                     token_hash=digest(j["run"]["token"].encode()))
        self.write_artifact(self.job+"-hello.json", encoded(proof))
        return proof

    def attach(self, worker):
        worker = handoff.thread_id(worker)
        proof = json.loads(load(self.root, self.job+"-hello.json"))
        state = self.read()
        token = state["board"]["jobs"][KEY]["run"]["token"]
        check(proof == dict(worker=worker, source=self.sid, request=self.spec["request"],
                            token_hash=digest(token.encode())))
        kwargs = dict(worker=worker, token=token)
        state = self.save(state, "bind", **kwargs)
        state = self.save(state, "ack", **kwargs, proof=digest(encoded(proof)))
        self.save(state, "link", **kwargs, thread=worker, feedback_only=True, proof=digest(encoded(proof)))
        return dict(action="linked", worker=worker)

    def snapshot(self, epoch, expected):
        """Verify the original freeze artifact. A live checkpoint cannot replace it."""
        check(0 <= epoch < 3)
        name = f"{self.job}-frozen-{epoch}.md"
        try:
            raw = load(self.root, name)
        except FileNotFoundError as exc:
            raise ValueError("missing workload freeze snapshot, stop without backfilling") from exc
        if digest(raw) != expected:
            raise ValueError("workload freeze snapshot mismatch")
        return name

    def take(self, ticket, recover):
        status = handoff.update(self.root, self.sid, ticket, "status")
        check(status["action"] == "accepted" and status["target"] == self.sid and status["checkpoint"] == self.name)
        approval = desktop.receipt(self.root, self.spec["project"], ticket)
        check(approval["decision"] == "allowed" and approval["matches_template"]
              and approval["precheck"]["matches_template"] and approval["request_issued"])
        i = 3 - status["remaining"]
        self.snapshot(i-1, status["sha256"])
        state = self.read()
        expected = self.spec["request"]
        if self.health:
            note = self.health.read_note(self, i-1, status["source"])
            expected = self.health.sha(self.health.packed(note))
            check((state["board"]["receipt"] if recover else state["board"])["transfer"] == expected)
        if not recover:
            check(state["frozen"] and state["sha256"] == status["sha256"])
            self.save(state, "take", ticket=ticket, proof=self.spec["request"])
            if i == 2:
                os._exit(73)
            state = self.read()
        board, job, run, epoch = self.current(state)
        receipt = board["receipt"]
        check(epoch == i and receipt["transfer"] == expected and receipt["source"] == status["source"]
              and receipt["sha256"] == status["sha256"] and receipt["target"] == self.sid
              and receipt["ticket_prefix"] == ticket[:8] and "query" in job and run["seq"] == 1+(i-1)*self.rounds)
        return dict(epoch=i, worker=run["thread"], recovered=recover, checkpoint=state["sha256"])

    def current(self, state):
        board = state["board"]
        job = board["jobs"][KEY]
        run = job["run"]
        hello = json.loads(load(self.root, self.job+"-hello.json"))
        check(job["inputs"] == self.profile["manifest"])
        check(job["attempts"] == job["limit"] == 1 and run["thread"] == run["worker"] == hello["worker"]
              and run["channel"] == "native" and run["feedback_only"] is True
              and digest(run["token"].encode()) == hello["token_hash"] and run["sender"] == hello["source"]
              and hello["request"] == self.spec["request"])
        check(board["owner"] == self.sid and not state["frozen"] and not state["global_hold"]
              and not state["stopping"] and not state["waiting"])
        return board, job, run, board.get("epoch", 0)

    def worker_view(self):
        self.read()
        return dispatch.process(self.root, self.name, self.sid, worker=KEY)

    def wait_until_due(self, state, action, timeout):
        # A detached shell must never be able to publish a future decision.
        # Only read while parked. Require a fresh host invocation after wakeup.
        board = state["board"]
        delay = self.delay(board["jobs"][KEY], board.get("epoch", 0))
        until = time.monotonic() + delay
        while timeout > 0 and delay > 0:
            left = until - time.monotonic()
            if left <= 0:
                break
            time.sleep(min(delay, left, 60))
            fresh = self.read()
            if fresh["sha256"] != state["sha256"]:
                break
            delay = self.delay(board["jobs"][KEY], board.get("epoch", 0))
        return dict(action="waiting", next=action, instruction="立即重新调用 " + action + "，不要额外等待")

    def listen(self, timeout=90):
        deadline = time.monotonic()+timeout
        while True:
            s = self.read()
            j = s["board"]["jobs"][KEY]
            if "thread" in j["run"]:
                view = self.worker_view()
                check(not view["stopping"])
                if not view["paused"]:
                    reply = view["guidance"]
                    if reply is None:
                        check(view["epoch"] == 0 and view["seq"] == 1)
                    else:
                        check(reply["epoch"] == view["epoch"] and reply["epoch"] > 0)
                    return dict(action="answer", worker=self.sid, owner=view["owner"], epoch=view["epoch"],
                                seq=view["seq"], reply_id=reply["reply_id"] if reply else "initial",
                                instruction=reply["reason"] if reply else "baseline")
                delay = self.delay(j, s["board"].get("epoch", 0))
                if delay > 15:
                    return self.wait_until_due(s, "listen", timeout)
            if time.monotonic() >= deadline:
                return dict(action="waiting")
            time.sleep(2)

    def answer(self, reply_id):
        view = self.worker_view()
        check(not view["paused"] and not view["stopping"])
        i, seq, reply = view["epoch"], view["seq"], view["guidance"]
        if self.health:
            result = self.health.result(self, view, reply_id)
        else:
            if not i:
                check(seq == 1 and reply_id == "initial" and not reply)
                threshold = 995
            else:
                check(reply["reply_id"] == reply_id and reply["epoch"] == i)
                challenge = json.loads(reply["reason"])
                check(challenge["owner"] == view["owner"] and challenge["seq"] == seq and challenge["epoch"] == i)
                threshold = challenge["minimum"]
            raw = load(self.root, f"{self.job}-{i}.txt")
            check(digest(raw) == self.spec["hashes"][i])
            values = [int(line) for line in raw.splitlines()]
            result = dict(worker=self.sid, owner=view["owner"], epoch=i, seq=seq, reply=reply_id,
                          count=sum(1 for x in values if x >= threshold), total=sum(values),
                          rows=len(values), minimum=threshold, source=digest(raw))
        final = seq == 1+3*self.rounds
        event = feedback_event(view["token"], result, final)
        check(self.worker_view() == view)
        self.check_active()
        ack = dispatch.process(self.root, self.name, self.sid, request=event, post=True)
        return dict(action="done" if final else "posted", digest=ack["digest"], result=result)

    def delay(self, j, i):
        if not i or self.rounds == 1:
            return 0
        decisions = [x for x in j.get("decisions",[]) if x["op"] == "guide" and x["epoch"] == i]
        stamps = [datetime.fromisoformat(x["at"]).timestamp() for x in decisions]
        validate_gaps(stamps)
        if not stamps or len(stamps) >= self.rounds:
            return 0
        elapsed = time.time() - stamps[-1]
        if elapsed > MAX_GAP:
            raise WindowExpired("interrupted observation window")
        return max(0, math.ceil(INTERVAL - elapsed))

    def verify_result(self, value, run, owner, i, seq, reply):
        if self.health:
            return self.health.verify(self, value, run, owner, i, seq, reply)
        check(set(value) == {"epoch","seq","worker","owner","source","reply","minimum","rows","count","total"})
        check(value["epoch"] == i and value["seq"] == seq and value["worker"] == run["thread"]
              and value["owner"] == owner and value["source"] == self.spec["hashes"][i])
        if not i:
            check(seq == 1 and value["reply"] == "initial" and value["minimum"] == 995)
        else:
            challenge = json.loads(reply["reason"])
            check(value["reply"] == reply["reply_id"] and i == reply["epoch"] == challenge["epoch"]
                  and challenge["owner"] == owner and challenge["seq"] == seq
                  and challenge["minimum"] == value["minimum"] and 900 <= value["minimum"] <= 999)
        rows = data(self.root, self.spec, i)
        check(len(rows) == value["rows"] and sum(map(int, rows)) == value["total"]
              and sum(x >= str(value["minimum"]).encode() for x in rows) == value["count"])

    def retain(self, j, run, i):
        seq = run["seq"]
        check(len(run["receipts"]) == seq and run["received_epoch"] == i)
        last = run["receipts"][-1]
        check(last["op"] == ("query" if "query" in j else "submit") and last["seq"] == seq
              and last["thread"] == run["thread"] and last["epoch"] == i)
        event = j["query"] if "query" in j else run["report"]
        value = json.loads(event["proof"])
        guide = run.get("guidance")
        self.verify_result(value, run, self.sid, i, seq, guide)
        check((event.get("tried") or event.get("result")) == digest(encoded(value)))
        if i:
            check(event["reply_to"] == value["reply"])
        if "query" not in j:
            check(j["state"] in ("review","accepted") and event["reply_to"] == value["reply"] and event["confirmed"])
        dest = self.root/f"{self.job}-reply-{seq}.json"
        raw = encoded(dict(result=value, receipt=last, guide=guide))
        if dest.exists():
            check(load(self.root, dest.name) == raw)
        else:
            self.write_artifact(dest.name, raw)

    def lead(self, timeout=90):
        deadline = time.monotonic()+timeout
        while True:
            s = self.read()
            _, j, run, i = self.current(s)
            check(0 <= i <= 3)
            if KEY in s["inbox"]:
                self.save(s, "collect", digest=s["inbox"][KEY])
                continue
            seq = run["seq"]
            if seq and run["received_epoch"] == i and ("query" in j or j["state"] in ("review","accepted")):
                self.retain(j, run, i)
                if seq == 1+i*self.rounds:
                    if i == 3:
                        return self.finish(s, j, run)
                    batches = len(list(self.health.batches(self.spec,i))) if self.health else SIZES[i]//BATCH
                    return dict(action="review", epoch=i, batches=batches, worker=run["thread"], seq=seq)
            if "query" in j:
                check(i > 0 and 1+(i-1)*self.rounds <= seq < 1+i*self.rounds)
                delay = self.delay(j, i)
                if delay > 0:
                    return self.wait_until_due(s, "lead", timeout)
                choice = compact(self.health.question(self, i, seq+1) if self.health else
                                 dict(owner=self.sid, epoch=i, seq=seq+1, minimum=900+secrets.randbelow(100),
                                      nonce=secrets.token_hex(12)))
                self.save(s, "guide", question_id=j["query"]["question_id"], reason=choice,
                          proof=self.spec["request"])
                return dict(action="guided", worker=run["thread"], instruction=choice)
            if time.monotonic() >= deadline:
                return dict(action="waiting", epoch=i, seq=seq)
            time.sleep(2)

    def review(self, epoch, batch=None):
        state = self.read()
        _, j, run, i = self.current(state)
        check(i == epoch and i < 3 and "query" in j and run["seq"] == 1+i*self.rounds)
        if batch is not None:
            self.check_active()
            if self.health:
                return self.health.batch(self, i, batch)
            values = data(self.root, self.spec, i)
            check(0 <= batch*BATCH < len(values))
            part = values[batch*BATCH:(batch+1)*BATCH]
            self.check_active()
            print(" ".join(x.decode() for x in part))
            return dict(epoch=i, batch=batch, rows=len(part), audit995=score(part)[0], total=score(part)[1])
        self.retain(j, run, i)
        check(handoff.pending(self.root)["action"] == "clear")
        proof = self.spec["request"]
        if self.health:
            note = self.health.read_note(self, i, self.sid)
            proof = self.health.sha(self.health.packed(note))
        frozen = self.save(state, "freeze", target="ticket", proof=proof)
        sha = self.write_artifact(f"{self.job}-frozen-{i}.md", load(self.root, self.name))
        check(sha == frozen["sha256"])
        return dict(action="frozen", checkpoint=self.name, sha256=sha, epoch=i,
                    worker=run["thread"], seq=run["seq"], question=j["query"]["question_id"],
                    snapshot=self.snapshot(i, sha), readback=command("status", self.job),
                    next_step="先独立执行 readback 核对快照和摘要，通过后按项目协议申请。绑定后原回合继续执行同一 status 并按 sleep_seconds 等待，直至 delivered 或 interrupted。")

    def finish(self, state, j, run):
        check(j["state"] in ("review", "accepted") and len(run["receipts"]) == 1+3*self.rounds)
        leads = []
        with closing(handoff.ledger(self.root, readonly=True)) as db:
            check(handoff.chain_depth(db, self.root, self.sid) == 3)
            target = run["sender"]
            for i in range(3):
                leads.append(target)
                row = db.execute("SELECT target,remaining,accepted,digest,checkpoint FROM relay WHERE source=?",
                                 (target,)).fetchone()
                check(row[1] == 2-i and row[2] and row[4] == self.name
                      and row[3] == digest(load(self.root, f"{self.job}-frozen-{i}.md")))
                target = row[0]
            check(target == self.sid)
        leads.append(self.sid)
        check(len(set([*leads,run["thread"]])) == 5)
        decisions = [d for d in j["decisions"] if d["op"] == "guide"]
        check(len(decisions) == 3*self.rounds and len(set(x["reply_id"] for x in decisions)) == len(decisions))
        check(len({json.loads(x["reason"])["nonce"] for x in decisions}) == len(decisions))
        for i in range(1,4):
            stamps = [datetime.fromisoformat(x["at"]).timestamp() for x in decisions if x["epoch"] == i]
            check(len(stamps) == self.rounds)
            validate_gaps(stamps)
        hashes = []
        for seq, receipt in enumerate(run["receipts"],1):
            raw = load(self.root, f"{self.job}-reply-{seq}.json")
            recorded = json.loads(raw)
            epoch = 0 if seq == 1 else 1 + (seq-2)//self.rounds
            check(recorded["receipt"] == receipt and receipt["epoch"] == epoch and receipt["seq"] == seq)
            check(raw == encoded(recorded) and set(recorded) == {"receipt", "guide", "result"})
            if seq > 1:
                original = decisions[seq-2]
                check(recorded["guide"] == {k: original[k] for k in ("question_id","reason","proof","reply_id","epoch")})
            else:
                check(recorded["guide"] is None)
            event = feedback_event(run["token"], recorded["result"], seq == len(run["receipts"]))
            event["thread"] = run["thread"]
            body = json.dumps(event, ensure_ascii=False, separators=(",", ":")).encode()
            check(digest(body) == receipt["digest"])
            self.verify_result(recorded["result"], run, leads[epoch], epoch, seq, recorded["guide"])
            hashes.append(digest(raw))
        if self.health:
            self.check_active()
            result = self.health.product(self, leads, decisions)
        else:
            scores = [score(data(self.root, self.spec, i)) for i in range(4)]
            result = dict(threshold=995, rows=sum(SIZES), count=sum(c for c,_ in scores),
                          total=sum(t for _,t in scores))
        final = dict(job=self.job, request=self.spec["request"], mode=self.profile["mode"], leads=leads,
                     worker=run["thread"], attempts=j["attempts"], replies=hashes, **result)
        if j["state"] == "review":
            self.save(state, "accept", reason="all receipts and raw data checked", proof=digest(encoded(final)))
        else:
            check(j["decisions"][-1]["proof"] == digest(encoded(final)))
        dest = self.root/(self.job+"-delivery.json")
        if not dest.exists():
            self.write_artifact(dest.name, encoded(final))
        check(load(self.root, dest.name) == encoded(final))
        return self.status()

    def status(self):
        s = self.read()
        b = s["board"]
        j = b["jobs"][KEY]
        run = j["run"]
        progress = dict(epoch=b.get("epoch",0), owner=b["owner"], frozen=s["frozen"], state=j["state"],
                        worker=run.get("thread"), seq=run.get("seq",0), attempts=j["attempts"])
        if s["frozen"] and b["owner"] == self.sid:
            progress.update(snapshot=self.snapshot(progress["epoch"], s["sha256"]),
                            sha256=s["sha256"], question=j["query"]["question_id"])
        dest = self.root/(self.job+"-delivery.json")
        if dest.exists():
            raw = load(self.root,dest.name)
            final = json.loads(raw)
            check(j["state"] == "accepted" and j["decisions"][-1]["proof"] == digest(raw))
            if self.health:
                check(final["report"]==self.job+"-health.html" and
                      self.health.sha(self.health.content(self.root/final["report"])) == final["report_sha256"])
                progress.update(report=final["report"], report_sha256=final["report_sha256"])
            return dict(action="delivered", sha256=digest(raw), file=dest.name, **progress,
                        rows=final["rows"], count=final["count"], total=final["total"])
        delay = self.delay(j,progress["epoch"])
        return dict(action="waiting", sleep_seconds=delay if delay>30 else 60, **progress)


def command(action, job, *params):
    # Show the exact test entry point after long reviews, including on Windows.
    exe, script = (str(p).replace("'", "''") for p in (sys.executable, HERE))
    tail = " ".join(map(str, (action, job, *params)))
    return f"& '{exe}' -I -B -S -X utf8 '{script}' {tail}"


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("action", choices=("prepare","prepare-health","note","incomplete","start","hello","attach","take","recover","listen",
                                           "answer","lead","batch","freeze","status"))
    parser.add_argument("job")
    parser.add_argument("params", nargs="*")
    a = parser.parse_args()
    root = Path.cwd().resolve()
    check(valid_project(root) and not root.is_relative_to(HERE.parents[1]) and re.fullmatch("AC-[A-F0-9]{8}",a.job))
    if a.action == "prepare-health":
        import console_soak
        project, = a.params
        return console_soak.prepare(root, a.job, project, handoff, write_new, encoded)
    if a.action == "prepare":
        mode, project, seed = a.params
        return setup(root,a.job,mode,project,int(seed))
    case = Case(root,a.job,os.environ.get("CODEX_THREAD_ID"))
    if a.action == "incomplete":
        check(case.health and len(a.params)==1)
        return case.health.incomplete(case,int(a.params[0]))
    if a.action == "note":
        check(case.health and len(a.params)==1)
        i = int(a.params[0])
        result = case.health.note(case, i, json.loads(sys.stdin.buffer.read(16384).decode("utf-8-sig")))
        result.update(if_signalled=command("freeze", case.job, i),
                      next_step="仅收到本代真实 80% 信号且仍有待办时，原样执行 if_signalled 一次。禁止直接用 dispatch.py 冻结。缺少 snapshot 或回读失败时停写，不得申请或补写。无信号且材料用尽则执行 incomplete。")
        return result
    if a.action in ("take","recover"):
        message = json.loads(sys.stdin.buffer.read(200).decode("utf-8-sig"))
        check(not a.params and set(message) == {"ticket"})
        return case.take(message["ticket"],a.action == "recover")
    if a.action in ("batch","freeze"):
        check(len(a.params) == (2 if a.action=="batch" else 1))
        return case.review(*map(int,a.params))
    check(len(a.params) == int(a.action in ("answer","attach")))
    return getattr(case,a.action)(*a.params)


if __name__ == "__main__":
    try:
        result = main()
    except WindowExpired:
        result = dict(action="interrupted", delivered=False, reason="missed 65 minute deadline",
                      instruction="本轮实测已失败。所有角色立即结束当前回合，保留原件，禁止重试、补发、重派或继续等待。")
    except RunStopped:
        result = dict(action="interrupted", delivered=False, reason="operator stopped this test",
                      instruction="本轮独立验收不通过。所有角色立即结束当前回合，保留原件，禁止重试、补发、重派或继续等待。")
    if result.get("action") in ("linked","guided") or result.get("recovered") is not None:
        result["next_step"] = "立即执行 lead " + sys.argv[2] + "，不带其他参数。只有返回 review 才能开始 batch。"
    if result.get("action") == "review":
        result["next_step"] = f"从 batch {sys.argv[2]} {result['epoch']} 0 开始，review 不是脚本动作。"
    print(json.dumps(result, ensure_ascii=False))
