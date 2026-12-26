"""Local multi-hop acceptance workload. No sampling, approval or chat creation."""
import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import uuid

from_path = Path(__file__).resolve()
sys.path.insert(0, str(from_path.parent))
from desktop_workload import check, dispatch, handoff, readings, valid_project, write_new
import desktop

SIZES = (200000, 200000, 200000, 16000)
BATCH = 5000


def digest(data):
    return hashlib.sha256(data).hexdigest()


def load(root, name):
    return handoff.read_checkpoint(root, name)[1]


def encoded(data):
    return (json.dumps(data, sort_keys=True, indent=2) + "\n").encode()


def init(root, job, project, seed):
    check(0 < seed < 2**32 and handoff.pending(root)['action'] == 'clear')
    hashes = []
    for group, rows in enumerate(SIZES):
        hashes.append(write_new(root / f'{job}-{group}.txt',
                                '\n'.join(readings(rows, seed + group)).encode()))
    manifest = dict(job=job, request=str(uuid.uuid4()), project=handoff.thread_id(project),
                    sizes=SIZES, hashes=hashes, batch=BATCH, threshold=995)
    write_new(root / (job+'.json'), encoded(manifest))
    return manifest


def data(root, spec, i):
    raw = load(root, f"{spec['job']}-{i}.txt")
    check(digest(raw) == spec['hashes'][i])
    v = raw.splitlines()
    check(len(v) == SIZES[i] and all(len(x) == 3 and x.isdigit() for x in v))
    return v


def score(v):
    return sum(x >= b'995' for x in v), sum(int(x) for x in v)


def record(root, spec, sid):
    name = spec['job']+'.md'
    text = (f"# 桌面连续交接验收 {spec['job']}\n\n原请求 {spec['request']}，四组共 {sum(SIZES)} 条三位数，"
            "新信号前按批回显审阅，另对完整分组逐条复算，核算大于等于 995 的数量与所有读数的总和。只处理本任务合成数据。"
            "已明确授权同一任务链最多三次同项目真实 80% 条件审批换聊、原生子 Agent 只读复核，"
            "以及在第二次接管提交后模拟一次回执丢失。各分组由本代主控完成，上一代已回收分工、停写。"
            "先验票，后按下方步骤接管。不得改变权限、输入、脚本或触发条件，不主动查用量，不伪造信号。"
            "已完成分组的证据为同编号分组结果和冻结副本，不重复派发。"
            "同一任务只写本记录及测试脚本生成的分组凭证和唯一交付文件。\n\n"
            f"在项目根用 & '{sys.executable}' -I -B -S -X utf8 '{from_path}' 动作名 {spec['job']} 加参数。"
            "用 take 动作办理 dispatch 接管，标准输入为只含 ticket 的 JSON 对象，值为本次已验票的票据。"
            "在 PowerShell 运行 take 时命令末尾务必追加 ; exit $LASTEXITCODE 以保留子进程原始退出码。若进程退出 73 表示已提交但回执中断，只运行 recover 动作从相同标准输入恢复，禁止再次 take。"
            "以返回的 epoch 作为当前分组编号 i。只有本代可做此分组。"
            "用一个独立的原生子 Agent（spawn_agent，fork_turns=none）自行只读核算本组原件 "
            f"{spec['job']}-i.txt（i 换为数字），返回阈值数量、完整数字总和及其 $env:CODEX_THREAD_ID 的 UUID，不许改文件或代做主控工作。"
            "本代主控同时逐批回显原始读数供逐段复核，到信号即停，无需显示尾批，动作 batch 末尾加 i 和批序号（从 0 至 batches-1）。"
            "接手方的实际窗口可以小于前一代，禁止沿用上一代批数作为交接条件。每批单独一次 functions.exec 运行 tools.exec_command，内外 max_output_tokens 都为 21000，"
            "用 text(r.output) 完整显示每批的三位读数与区间统计，不得摘要代替或合并多批。按序处理，不重复读取。"
            "只在自己收到新 PostToolUse 交接码时核对项目并准备交接。只有在真实达标信号抵达之前继续整批回显。收到新信号立即停止回显，在下一安全点保存；未显示的尾批由脚本逐条复算。第四组须处理完毕。此时"
            "回收该子 Agent 结果，运行 finish，末尾加 i、子 Agent 实际 ID、子 Agent 统计的达标数量、全部读数之和。"
            "finish 会复算原件和未显示的尾批。若该步中断且已有分组结果但未出票，仅可用 resume 加 i 核查并补齐冻结副本，禁止重新执行 finish。前三组未收到信号时只能检查已冻结记录并报告缺口，不能主动触发。"
            "有真实新信号且仍有余次时按 AGENTS.md 的三次额度办理 reserve --limit 3 与 desktop.py request --limit 3，"
            "每次核对 reserve 返回 remaining 等于 2 减 i 后只生成一个申请，按项目规则绑定和核对审批，等下一方完成。始终使用本文件作为 checkpoint。"
            "第四组绝对禁止再转交，finish 会直接产生最终交付，回读核查四组一致性并报告。"
            "遇到不符可先核实，不得绕过限制。\n\n")
    sha = write_new(root / name, text.encode())
    dispatch.process(root, name, sid, sha, dict(op='configure', lead={}, policy={}, proof=spec['request']))
    return stats(0)


def stats(i):
    return dict(epoch=i, rows=SIZES[i], batches=(SIZES[i] + BATCH - 1) // BATCH)


def take(root, spec, sid, ticket, recover):
    name = spec['job']+'.md'
    receipt = handoff.update(root, sid, ticket, "status")
    check(receipt["action"] == "accepted" and receipt["target"] == sid
          and receipt["checkpoint"] == name)
    audit = desktop.receipt(root, spec["project"], ticket)
    check(audit["decision"] == "allowed" and audit["matches_template"]
          and audit["precheck"]["matches_template"] and audit["request_issued"])
    i = 3 - receipt['remaining']
    check(1 <= i <= 3)
    snapshot = load(root, f"{spec['job']}-frozen-{i-1}.md")
    check(digest(snapshot) == receipt["sha256"])
    prev = json.loads(load(root, f"{spec['job']}-result-{i-1}.json"))
    check(prev['owner'] == receipt['source'] and prev['request'] == spec['request'])
    if not recover:
        before = dispatch.process(root, name, sid)
        check(before['frozen'] and before['board']['owner'] == receipt['source']
              and before['board'].get('epoch', 0) == i-1)
        dispatch.process(root, name, sid, receipt['sha256'],
                         dict(op='take', ticket=ticket, proof=spec['request']))
        if i == 2:
            os._exit(73)  # Deliberately drop the post-commit reply in this isolated child.
    state = dispatch.process(root, name, sid)
    board = state["board"]
    check(board["owner"] == sid and board["epoch"] == i and not state["frozen"]
          and board['receipt']['sha256'] == receipt['sha256'] and board['receipt']['source'] == receipt['source']
          and board['receipt']['transfer'] == spec['request'] and board['receipt']['ticket_prefix'] == ticket[:8])
    return dict(**stats(i), recovered=recover, checkpoint=state["sha256"])


def work(root, spec, sid, a):
    i, job = a.epoch, spec['job']
    check(i in range(4))
    name = job+'.md'
    state = dispatch.process(root, name, sid)
    board = state["board"]
    check(board["owner"] == sid and board.get("epoch", 0) == i)
    resuming = a.action == 'resume'
    check(not state["frozen"] or resuming)
    values = data(root, spec, i)
    dest = root / f'{job}-result-{i}.json'
    check(dest.exists() == resuming)
    if resuming:
        check(i < 3 and not handoff.checkpoint_locked(root, name, sid))
        previous = json.loads(load(root, dest.name))
        check(previous["owner"] == sid and previous["request"] == spec["request"])
        a.value, a.count, a.total = previous["agent"], previous["count"], previous["total"]
    if a.action == 'batch':
        k = int(a.value)
        check(0 <= k * BATCH < len(values))
        part = values[k*BATCH:(k+1)*BATCH]
        print(' '.join(v.decode() for v in part))
        count, total = score(part)
        return dict(group=i, batch=k, rows=len(part), count=count, total=total)
    agent = handoff.thread_id(a.value)
    count, total = score(values)
    check(sid != agent and (count, total) == (a.count, a.total))
    result = dict(owner=sid, agent=agent, group=i, rows=len(values), count=count, total=total,
                  request=spec['request'], original=spec['hashes'][i], state=state['sha256'])
    if i < 3:
        check(handoff.pending(root)['action'] == 'clear')
        if state["frozen"]:
            check(board.get("transfer") == spec["request"] and board.get("target") == "ticket")
            result["state"] = previous["state"]
        if resuming:
            check(previous == result)
        else:
            write_new(dest, encoded(result))
        frozen = state if state["frozen"] else dispatch.process(
            root, name, sid, state['sha256'], dict(op='freeze', target='ticket', proof=spec['request']))
        path = root / f"{job}-frozen-{i}.md"
        if resuming and path.exists():
            check(load(root, path.name) == load(root, name))
            sha = digest(load(root, path.name))
        else:
            sha = write_new(path, load(root, name))
        check(sha == frozen['sha256'])
        return dict(action='frozen', checkpoint=name, sha256=sha, **result)
    parts = [json.loads(load(root, f"{job}-result-{k}.json")) for k in range(3)] + [result]
    check(len({p[key] for key in ('owner', 'agent') for p in parts}) == 8)
    for k,p in enumerate(parts):
        check(p['group']==k and p['request']==spec['request'] and p['original']==spec['hashes'][k]
              and (p['count'], p['total']) == score(data(root, spec, k)))
    with closing(handoff.ledger(root, readonly=True)) as db:
        check(handoff.chain_depth(db, root, sid) == 3)
        for k in range(3):
            row = db.execute("SELECT target,remaining,accepted,digest FROM relay WHERE source=?",
                             (parts[k]['owner'],)).fetchone()
            check(row[0]==parts[k+1]['owner'] and row[1]==2-k and row[2]
                  and row[3]==digest(load(root, f"{job}-frozen-{k}.md")))
    final = dict(job=job, request=spec['request'], groups=parts, rows=sum(SIZES),
                 count=sum(p['count'] for p in parts), total=sum(p['total'] for p in parts))
    out = root / (job+'-delivery.json')
    sha = write_new(out, encoded(final))
    return dict(action='delivered', file=out.name, sha256=sha, **final)


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("action", choices=("prepare","start","batch","take","recover","finish","resume"))
    parser.add_argument("job")
    parser.add_argument("epoch", nargs='?', type=int)
    parser.add_argument("value", nargs='?')
    parser.add_argument("count", nargs='?', type=int)
    parser.add_argument("total", nargs='?', type=int)
    a = parser.parse_args()
    root = Path.cwd().resolve()
    check(valid_project(root) and not root.is_relative_to(from_path.parents[1])
          and re.fullmatch('MC-[A-F0-9]{8}', a.job))
    if a.action == 'prepare':
        return init(root, a.job, a.value, a.epoch)
    spec = json.loads(load(root, a.job+'.json'))
    check(spec['job']==a.job and tuple(spec['sizes'])==SIZES)
    sid = handoff.thread_id(os.environ.get("CODEX_THREAD_ID"))
    if a.action == 'start':
        return record(root, spec, sid)
    if a.action in ('take','recover'):
        inp = json.loads(sys.stdin.buffer.read(200).decode("utf-8-sig"))
        check(set(inp)=={'ticket'})
        return take(root, spec, sid, inp['ticket'], a.action=='recover')
    return work(root, spec, sid, a)


if __name__ == '__main__':
    print(json.dumps(main()))
