"""Optional local Codex signals. --print-config prints a suggestion only."""

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import sys
import time


SAMPLES = ("PostToolUse", "UserPromptSubmit")
COOLDOWN = 15 * 60


def config(project=None, threshold=80, audit=False, *, script=Path(__file__)):
    args = [str(Path(sys.executable).absolute()), "-I", "-B", "-S", str(script.resolve(strict=True))]
    events = (*SAMPLES, "PreCompact", "SessionStart")
    if project is not None:
        project = project.resolve(strict=True)
        if not valid_project(project):
            raise ValueError("请选择独立项目的根目录。")
        args.extend(["--project", str(project), "--at", str(threshold)])
        if audit:
            args.append("--audit")
        events = ("PostToolUse",)
    if os.name == "nt":
        import subprocess
        if any(c in "".join(args) for c in '"%!&|<>^`$;()\r\n'):
            raise ValueError("路径含 Shell 特殊字符，请改用简单路径。")
        command = subprocess.list2cmdline(args)
    else:
        import shlex
        command = shlex.join(args)
    hook = {"type": "command", "command": command, "timeout": 5}
    return {"hooks": {name: [{"hooks": [hook]}] for name in events}}


def valid_project(root):
    return (root.is_dir() and root not in (Path(root.anchor), Path.home().resolve())
            and not any(part.rstrip(" .").lower() == ".private" for part in root.parts))


def project_notice(event, project, threshold, audit):
    """Only a reviewed project, a root thread and a real tool event can emit a code."""
    if (event.get("hook_event_name") != "PostToolUse" or event.get("agent_id") is not None
            or event.get("agent_type") is not None):
        return
    cwd = Path(event["cwd"])
    if (not project.is_absolute() or not cwd.is_absolute() or project.resolve(strict=True) != project
            or cwd.resolve(strict=True) != project or Path.cwd().resolve() != project
            or not valid_project(project)):
        return
    from handoff import check, record_hook, thread_id
    session = thread_id(event["session_id"])
    turn = event.get("turn_id")
    transcript = event.get("transcript_path")
    data = {"action": "unavailable", "detail": "event"}
    if (isinstance(turn, str) and turn.strip() and event.get("permission_mode") != "plan"
            and (transcript is None or (isinstance(transcript, str) and Path(transcript).is_absolute()))):
        data = check(session, threshold, transcript, audit=audit, turn=turn)
    code = record_hook(project, session, threshold, data, audit, turn=turn)
    if code is None:
        return
    message = f"上下文最近一次约 {data['percent']:.2f}%，已达项目阈值 {threshold}%。请在安全点保存进度。"
    hint = ("先核实待办、授权和在途写入。能直接验收就收尾。仅在已授权且可安全移交时，保存当前记录并停写。"
            "已登记原生任务先按桌面协议使用 task.checkpoint，须同步冻结原账本，不能单独登记。"
            f"当轮编号 {json.dumps(turn, ensure_ascii=True)}。其他任务在项目根目录用 handoff.py reserve --at {threshold} --from-hook {code} 登记，"
            "须用 --checkpoint 指定当前记录相对项目根目录的路径。获准多次时须同时带项目已审核的 --limit 上限，核对余次。"
            "不主动采样，不显示或转交交接码。仅 create_once 可新建一次。提醒本身不授予权限。")
    return {"systemMessage": message, "hookSpecificOutput": {
        "hookEventName": "PostToolUse", "additionalContext": message + hint}}


def first_notice(session, level):
    """Share empty markers across processes. Never use input as a filename."""
    import tempfile
    key = hashlib.sha256(session.encode("utf-8")).hexdigest()
    root = Path(tempfile.gettempdir())
    marker = root / f"continuum-{key}-{level}"
    cutoff = time.time() - COOLDOWN
    if level == 75:
        try:
            if marker.with_name(f"continuum-{key}-80").lstat().st_mtime > cutoff:
                return False
        except FileNotFoundError:
            pass
    try:
        if marker.lstat().st_mtime > cutoff:
            return False
        marker.unlink()
    except FileNotFoundError:
        pass
    with marker.open("xb"):
        return True


def notice(event):
    name, session = event.get("hook_event_name"), event.get("session_id")
    if event.get("agent_id") is not None or not isinstance(session, str) or not session.strip():
        return
    if name in SAMPLES:
        path = event.get("transcript_path")
        if not isinstance(path, str) or not Path(path).is_absolute():
            return
        from context_meter import sample
        data = sample(session, path)
        percent = data["percent"]
        observed = datetime.fromisoformat(data["observed_at"].replace("Z", "+00:00"))
        age = (datetime.now(timezone.utc) - observed).total_seconds()
        if not -30 <= age <= 600 or not math.isfinite(percent) or not 75 <= percent <= 100:
            return
        level = 80 if percent >= 80 else 75
        message = f"最近一次上下文用量约 {int(percent)}%。"
        hint = ("按 Continuum 收束长输出，核对当前成果和在途操作。" if level == 75 else
                "仅当任务未完成且用户已明确授权时，按 Continuum 在安全点交接。提醒不构成授权。")
    elif name == "PreCompact" and event.get("trigger") == "auto":
        level, message = "before", "即将自动压缩上下文，压缩后请复核当前任务。"
    elif name == "SessionStart" and event.get("source") == "compact":
        level, message = "after", "上下文已压缩，请复核当前任务。"
        hint = "按 Continuum 复核最新要求、成果、写入权和在途动作。状态未明时不要重试。"
    else:
        return
    if not first_notice(session, level):
        return
    if name == "PreCompact":
        return {"systemMessage": message}
    return {"systemMessage": message + hint, "hookSpecificOutput": {
        "hookEventName": name, "additionalContext": message + hint,
    }}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--print-config", action="store_true")
    parser.add_argument("--project", type=Path, help="enable scoped event handoff for this root")
    parser.add_argument("--at", type=int, metavar="PERCENT")
    parser.add_argument("--audit", action="store_true", help="keep one local health row per thread")
    args = parser.parse_args()
    if args.project is None and (args.at is not None or args.audit):
        parser.error("--at and --audit require --project")
    if args.at is not None and not 1 <= args.at <= 100:
        parser.error("expected --at 1..100")
    threshold = args.at or 80
    if args.print_config:
        try:
            print(json.dumps(config(args.project, threshold, args.audit), indent=2))
        except (OSError, ValueError) as exc:
            sys.exit(str(exc))
    else:
        try:
            # Isolated Python (-I) omits the script directory.
            sys.path.append(str(Path(__file__).resolve().parent))
            event = json.load(sys.stdin.buffer)
            result = (project_notice(event, args.project, threshold, args.audit)
                      if args.project is not None else notice(event))
            if result:
                print(json.dumps(result))
        except Exception:
            # A missing meter, malformed payload or inaccessible cache must not block work.
            pass


if __name__ == "__main__":
    main()
