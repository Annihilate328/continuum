"""Create project records and verify delivery files locally. Requires Python 3.9+."""

import argparse
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
import re
import stat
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
    args = parser.parse_args()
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
