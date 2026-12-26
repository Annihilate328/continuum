"""Synthetic, project-local desktop acceptance task. Never samples or requests a chat."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/continuum/scripts"))
import dispatch
import handoff
from context_hook import valid_project


def check(value):
    if not value:
        raise ValueError("check workspace, case, record, ownership or result")


def readings(rows, seed):
    for _ in range(rows):
        seed = (1664525 * seed + 1013904223) & 0xffffffff
        yield f"{(seed >> 8) % 1000:03d}"


def write_new(path, content):
    with path.open("xb") as stream:
        stream.write(content)
    check(path.read_bytes() == content)
    return hashlib.sha256(content).hexdigest()


def inputs(root, job):
    _, raw = handoff.read_checkpoint(root, job + ".json")
    spec = json.loads(raw)
    check(type(spec) is dict and set(spec) == {"job", "request", "rows", "sha256"}
          and raw == json.dumps(spec).encode("ascii") and spec["job"] == job
          and type(spec["rows"]) is int and 2 <= spec["rows"] <= 250000
          and str(uuid.UUID(spec["request"])) == spec["request"])
    _, original = handoff.read_checkpoint(root, job + ".txt")
    check(hashlib.sha256(original).hexdigest() == spec["sha256"])
    values = original.decode("ascii").splitlines()
    check(len(values) == spec["rows"] and all(re.fullmatch("[0-9]{3}", s) for s in values))
    return spec, values


def prepare(root, job, rows, seed):
    check(2 <= rows <= 250000 and 0 < seed < 2**32 and handoff.pending(root)["action"] == "clear")
    raw = "\n".join(readings(rows, seed)).encode("ascii")
    sha = write_new(root / (job + ".txt"), raw)
    info = dict(job=job, request=str(uuid.uuid4()), rows=rows, sha256=sha)
    write_new(root / (job + ".json"), json.dumps(info).encode("ascii"))
    return info


def freeze(root, job, sid):
    spec, rows = inputs(root, job)
    half = len(rows) // 2
    terms = [sum(int(s) >= 995 for s in part) for part in (rows[:half], rows[half:])]
    name = job + ".md"
    note = (f"# 独立桌面核算任务 {job}\n\n请求号 {spec['request']}。来源 {sid}。"
            f"用户已授权在本项目做一次真实桌面换聊并接管同一任务。原始文件 {job}.txt 有 {len(rows)} 条"
            f"三位数读数，SHA-256 为 {spec['sha256']}。两批达到 995 的条数分别为 {terms[0]} 和 {terms[1]}。\n\n"
            "来源已停写，无其他分工或在途业务写入。待办为核实本任务、计算两批合计并交付。"
            "已获准在本项目完成该项交付，不再建聊。先完成 handoff.py accept，"
            "核对票据、来源、摘要和目标。即使没有子任务也必须接管分发记录。"
            "在项目根用同一解释器 -I -B -S -X utf8 运行开发版 tests/desktop_workload.py 的 deliver 动作，"
            f"命令末尾为 deliver {job} 计算出的整数合计。向标准输入传 JSON 对象，仅一个 ticket 字段填本次票据。"
            "此动作在校验原记录后按验票摘要执行 dispatch take，复算原件，只交付一次。"
            f"回读 {job}-delivery.json 核验身份、数字和摘要，向用户报告结果。失败先查状态，禁止重复提交、修改脚本及扩权。"
            f"使用的验收脚本为 {Path(__file__).resolve()}。\n\n")
    check(handoff.pending(root)["action"] == "clear")
    sha = write_new(root / name, note.encode())
    initial = dispatch.process(root, name, sid, sha, dict(op="configure", lead={}, policy={}, proof=spec["request"]))
    result = dispatch.process(root, name, sid, initial["sha256"], dict(op="freeze", target="ticket", proof=spec["request"]))
    return dict(action="frozen", record=name, source=sid, digest=result["sha256"], counts=terms, **spec)


def inspect(root, job, sid):
    state = dispatch.process(root, job + ".md", sid)
    board = state["board"]
    check(state["frozen"] and board["owner"] == sid and board["target"] == "ticket" and not board["jobs"])
    return dict(action="checked", digest=state["sha256"], source=sid, job=job)


def deliver(root, job, sid, total, ticket):
    receipt = handoff.update(root, sid, ticket, "status")
    name = job + ".md"
    check(receipt["action"] == "accepted" and receipt["target"] == sid and receipt["source"] != sid
          and receipt["remaining"] == 0 and receipt["checkpoint"] == name and receipt["accepted_at"])
    spec, values = inputs(root, job)
    half = len(values) // 2
    counts = [sum(s >= "995" for s in part) for part in (values[:half], values[half:])]
    check(type(total) is int and sum(counts) == total)
    state = dispatch.process(root, name, sid)
    before = state["board"]
    _, raw = handoff.read_checkpoint(root, name)
    check(state["sha256"] == receipt["sha256"] == hashlib.sha256(raw).hexdigest()
          and spec["sha256"].encode("ascii") in raw and not before["jobs"] and state["frozen"]
          and before["target"] == "ticket" and before["transfer"] == spec["request"]
          and before["owner"] == receipt["source"])
    path = root / (job + "-delivery.json")
    check(not path.exists())
    changed = dispatch.process(root, name, sid, receipt["sha256"], dict(op="take", proof=spec["request"], ticket=ticket))
    board = dispatch.process(root, name, sid)["board"]
    check(board["owner"] == sid and board["epoch"] == 1 and board["receipt"]["sha256"] == receipt["sha256"])
    data = dict(**spec, counts=counts, total=total, owner=sid, source=receipt["source"], epoch=board["epoch"],
                checkpoint=receipt["sha256"], transferred=changed["sha256"])
    sha = write_new(path, (json.dumps(data, indent=2) + "\n").encode())
    return dict(action="delivered", file=path.name, file_sha256=sha, **data)


def main():
    cli = argparse.ArgumentParser(allow_abbrev=False)
    cli.add_argument("action", choices=("prepare", "freeze", "inspect", "deliver"))
    cli.add_argument("job")
    cli.add_argument("total", nargs="?", type=int)
    cli.add_argument("--rows", type=int)
    cli.add_argument("--seed", type=int)
    a = cli.parse_args()
    root = Path.cwd().resolve()
    check(valid_project(root) and not root.is_relative_to(Path(__file__).resolve().parents[1])
          and re.fullmatch(r"DT-[A-F0-9]{8}", a.job))
    if a.action == "prepare":
        return prepare(root, a.job, a.rows, a.seed)
    sid = handoff.thread_id(os.environ.get("CODEX_THREAD_ID"))
    if a.action == "deliver":
        request = json.loads(sys.stdin.buffer.read(200).decode("utf-8-sig"))
        check(set(request) == {"ticket"})
        return deliver(root, a.job, sid, a.total, request["ticket"])
    return (freeze if a.action == "freeze" else inspect)(root, a.job, sid)


if __name__ == "__main__":
    try:
        print(json.dumps(main()))
    except Exception as exc:
        print(json.dumps(dict(action="stopped", error=type(exc).__name__)))
        sys.exit(2)
