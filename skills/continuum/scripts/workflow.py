"""Create project records and verify delivery files locally. Requires Python 3.9+."""

import argparse
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
import re
import stat
import subprocess
import sys

ASSETS = Path(__file__).resolve().parent.parent / "assets"


def label(text):
    value = text.strip()
    if not value or any(not char.isprintable() for char in value):
        raise ValueError("标题需要使用一行可打印文字")
    return value


def identifier(text):
    value = label(text)
    if not re.fullmatch(r"[^\W_][\w.-]{0,79}", value) or value.endswith("."):
        raise ValueError("编号请用字母、汉字或数字开头，仅含文字、数字、点、下划线和短横线")
    if re.fullmatch(r"CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]", value.split(".")[0], re.I):
        raise ValueError("请避开系统保留名")
    return value


def write_new(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8", newline="\n") as out:
        out.write(text.rstrip() + "\n")
    print(f"已创建 {path}")


def create_document(args):
    root = args.directory.resolve()
    if args.command == "init":
        file = root / "PROJECT.md"
        template = "PROJECT.md"
        fields = {"PROJECT_NAME": label(root.name if args.name is None else args.name)}
    else:
        if not root.is_dir():
            raise ValueError("项目目录不存在，请检查路径或先运行 init")
        code = identifier(args.id)
        if args.command == "task":
            file = root / "records" / (code + ".md")
            template = "TASK.md"
            fields = {"TASK_ID": code, "TITLE": label(args.title)}
        else:
            file = root / "delivery" / (code + ".md")
            template = "DELIVERY.md"
            fields = {"RELEASE_ID": code}
    if not file.resolve().is_relative_to(root):
        raise ValueError("目标文件指向项目目录之外")
    content = (ASSETS / template).read_text(encoding="utf-8")
    content = re.sub(r"\{\{([A-Z_]+)\}\}", lambda m: fields[m.group(1)], content)
    write_new(file, content)


INDEX = "## 对象与决定索引"
COLUMNS = ("范围", "固定编号", "当前名称", "旧称", "实际对象与版本依据", "后继编号", "失效或重开条件")


def index_rows(text):
    lines = text.splitlines()
    headings = [i for i, line in enumerate(lines) if line.strip() == INDEX]
    if len(headings) != 1:
        raise ValueError("需要唯一的对象与决定索引")
    rows = []
    for line in lines[headings[0]+1:]:
        line = line.strip()
        if re.match(r"^#{1,2}(?:\s|$)", line):
            break
        if not line:
            continue
        if not line.startswith("|") or not line.endswith("|"):
            raise ValueError("请核对索引表格边界")
        fields = tuple(s.strip() for s in line[1:-1].split("|"))
        if len(fields) != len(COLUMNS):
            raise ValueError("请核对索引列数")
        rows.append(fields)
    if (len(rows) < 2 or rows[0] != COLUMNS or
            not all(re.fullmatch(r":?-{3,}:?", cell) for cell in rows[1])):
        raise ValueError("请核对索引表头")
    for row in rows[2:]:
        if any(row):
            if not all(row[i] for i in (0, 1, 2, 4)):
                raise ValueError("缺少范围、编号、名称或版本依据")
            if "；" in row[2]:
                raise ValueError("中文分号仅用于分隔旧称")
            yield dict(zip(COLUMNS, row))


def resolve(paths, scope, name):
    records, names, sources = {}, {}, {}
    for path in paths:
        raw = path.read_bytes()
        sources[str(path)] = hashlib.sha256(raw).hexdigest()
        for row in index_rows(raw.decode("utf-8-sig")):
            area = row["范围"].casefold()
            code = identifier(row["固定编号"]).casefold()
            key = area, code
            if key in records:
                raise ValueError("固定编号重复，核对权威记录")
            records[key] = dict(row, source=str(path))
            for title in [code, row["当前名称"], *row["旧称"].split("；")]:
                term = title.strip().casefold()
                if term and names.setdefault((area, term), key) != key:
                    raise ValueError("同范围内名称或旧称冲突")
    links = {}
    for key, row in records.items():
        target = row["后继编号"]
        if target:
            dest = key[0], identifier(target).casefold()
            if dest not in records:
                raise ValueError("后继编号缺少同范围记录")
            links[key] = dest
    checked = set()
    for key in records:
        seen = set()
        while key in links and key not in checked:
            if key in seen:
                raise ValueError("替代关系存在循环")
            seen.add(key)
            key = links[key]
        checked.update(seen)
    selected = [key for key in records if scope is None or key[0] == label(scope).casefold()]
    if name is not None:
        term = label(name).casefold()
        selected = [key for key in selected if names.get((key[0], term)) == key]
        if len(selected) != 1:
            raise ValueError("未找到唯一对象，请核对范围、编号或名称")
        while selected[-1] in links:
            selected.append(links[selected[-1]])
    if scope is not None and not selected:
        raise ValueError("未找到该范围")
    return dict(sources=sources, records=[records[k] for k in selected])


def fingerprint(path):
    if not path.is_file():
        raise ValueError(f"找不到普通文件 {path}")
    sha = hashlib.sha256()
    size = 0
    with path.open("rb") as f:
        start = os.fstat(f.fileno())
        if not stat.S_ISREG(start.st_mode):
            raise ValueError("仅支持普通文件")
        for block in iter(lambda: f.read(1024 * 1024), b""):
            size += len(block)
            sha.update(block)
        end = os.fstat(f.fileno())
    current = path.stat()
    if any((s.st_size != size or s.st_mtime_ns != start.st_mtime_ns
            or not os.path.samestat(start, s)) for s in (start, end, current)):
        raise ValueError("计算时文件发生变化，请等文件写入完成后重试")
    return {"file": path.name, "bytes": size, "sha256": sha.hexdigest()}


def check_receipt(path):
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if (not isinstance(data, dict) or data.get("format") != "sha256-v1"
            or not isinstance(data.get("file"), str) or not data["file"]
            or type(data.get("bytes")) is not int or data["bytes"] < 0
            or not isinstance(data.get("sha256"), str)
            or not re.fullmatch(r"[a-f0-9]{64}", data["sha256"])):
        raise ValueError("校验单格式或字段无效，请核对原始校验单")
    return data


def connect(project, request_id, *, skill_call=False, observe=False, once=None, confirmed=False):
    """Only the trusted installation can supply the companion, never the project or PATH."""
    skill = Path(__file__).resolve().parents[1]
    root = skill.parent.parent
    runtime = root / "desktop" / "live"
    program = runtime / "dialogue.py"
    guide = runtime / "LOCAL.md"
    if not guide.is_file() and (root / "CONTINUUM-MANIFEST.json").is_file():
        guide = root / "README.md"
    if (os.name != "nt" or skill != root / "skills" / "continuum"
            or not all(p.is_file() and p.resolve() == p for p in (program, guide, runtime / "store.py"))):
        if request_id is not None:
            raise ValueError("缺少同一安装目录的配套程序，未登记")
        return dict(available=False)
    command = [sys.executable, "-E", "-S", "-B", "-X", "utf8", str(program), "--connect", "--project", str(project)]
    if observe:
        command.append("--observe-context")
    if once is not None:
        command.extend(["--handoff-once", str(once)])
    if confirmed:
        command.append("--confirmed")
    payload = b""
    if request_id is not None:
        command += ["--request-id", request_id]
        payload = sys.stdin.buffer.read(65537)
        if len(payload) > 65536:
            raise ValueError("登记内容过长")
    call = subprocess.run(command, cwd=runtime, input=payload, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if call.returncode:
        raise ValueError(call.stderr.decode("utf8", errors="replace").strip() or "请核对配套程序回执")
    result = dict(json.loads(call.stdout), available=True, program=str(program), guide=str(guide))
    if skill_call and result.get("status") in ("active", "running") and not result.get("paused"):
        # Monitoring failure must not discard a successful registration.
        watch = runtime / "native_watch.py"
        result["native"] = dict(active=False, state="unavailable")
        if watch.is_file() and watch.resolve() == watch:
            try:
                auto = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", str(watch), "follow",
                                       "--project", str(project)], cwd=runtime, stdin=subprocess.DEVNULL,
                                      capture_output=True, timeout=45)
                if not auto.returncode:
                    state = json.loads(auto.stdout)
                    if state.get("project") == result.get("project") and state.get("owner") == os.getenv("CODEX_THREAD_ID"):
                        result["native"] = state
            except (OSError, ValueError, subprocess.TimeoutExpired):
                pass
    return result


def main():
    # A redirected Windows console may not encode every character in a path.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")
    parser = argparse.ArgumentParser(description="为 Continuum 项目建立记录、生成或复核交付文件校验单")
    cmds = parser.add_subparsers(dest="command", required=True)
    for name, description in (("init", "新建项目主页"), ("task", "新建任务单"),
                              ("delivery", "新建交付单")):
        cmd = cmds.add_parser(name, help=description)
        cmd.add_argument("directory", type=Path, help="项目目录")
        if name == "init":
            cmd.add_argument("--name", help="项目名，默认取目录名")
        else:
            cmd.add_argument("id", help="任务或版本编号")
            if name == "task":
                cmd.add_argument("title", help="本轮需要回答的问题")
    for name, description in (("seal", "为待发文件生成独立校验单"), ("verify", "比对回读文件")):
        cmd = cmds.add_parser(name, help=description)
        cmd.add_argument("file", type=Path, help="要核验的文件")
        cmd.add_argument("receipt", type=Path, help="校验单 JSON 文件")
    lookup = cmds.add_parser("resolve", help="核验任务单中的对象与决定，按编号或名称追溯后继")
    lookup.add_argument("paths", nargs="+", type=Path)
    lookup.add_argument("--scope")
    lookup.add_argument("--name")
    link = cmds.add_parser("connect", help="只读核对同源配套程序与项目，指定请求编号时登记原生任务")
    link.add_argument("project", type=Path, help="项目绝对路径")
    link.add_argument("--skill", action="store_true", help="主控调用 Skill，跟随当前对话并提醒上下文")
    link.add_argument("--request-id", help="同一原生任务重试时复用，目标从标准输入读取")
    context = link.add_mutually_exclusive_group()
    context.add_argument("--observe-context", action="store_true")
    context.add_argument("--handoff-once", type=int, nargs="?", const=0)
    link.add_argument("--confirmed", action="store_true")
    args = parser.parse_args()
    if args.command == "connect":
        print(json.dumps(connect(args.project, args.request_id, skill_call=args.skill, observe=args.observe_context,
                                 once=args.handoff_once, confirmed=args.confirmed), ensure_ascii=True))
        return 0
    if args.command == "resolve":
        print(json.dumps(resolve(args.paths, args.scope, args.name), ensure_ascii=True))
        return 0
    if args.command in ("init", "task", "delivery"):
        create_document(args)
    elif args.command == "seal":
        result = fingerprint(args.file)
        result.update(format="sha256-v1", created_utc=datetime.now(timezone.utc).isoformat())
        write_new(args.receipt, json.dumps(result, ensure_ascii=False, indent=2))
        print(f"{result['bytes']} bytes  SHA-256 {result['sha256']}")
    else:
        expected = check_receipt(args.receipt)
        actual = fingerprint(args.file)
        if any(actual[k] != expected[k] for k in ("bytes", "sha256")):
            print("字节校验不通过，保留原件并检查版本。", file=sys.stderr)
            for title, row in (("预期", expected), ("实测", actual)):
                print(f"{title} {row['bytes']} bytes  SHA-256 {row['sha256']}", file=sys.stderr)
            return 1
        if expected["file"] != actual["file"]:
            print("文件名与登记名不同。")
        print(f"字节校验通过，{actual['bytes']} bytes  SHA-256 {actual['sha256']}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except FileExistsError as exc:
        print(f"已存在，保留原文件 {exc.filename}", file=sys.stderr)
        sys.exit(2)
    except (ValueError, OSError, KeyError) as exc:
        print(f"无法完成操作，{exc}", file=sys.stderr)
        sys.exit(2)
