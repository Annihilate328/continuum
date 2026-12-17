"""Optional, advisory Codex hook. --print-config prints a suggestion only."""

from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import shlex
import sys
import tempfile
import time


SAMPLES = ("PostToolUse", "UserPromptSubmit")
COOLDOWN = 15 * 60


def config():
    python, script = str(Path(sys.executable).absolute()), str(Path(__file__).resolve())
    if os.name == "nt":
        if any(c in python + script for c in '"%!&|<>^`$\r\n'):
            raise ValueError("路径含 Shell 特殊字符，请改用简单路径。")
        command = f'"{python}" -I -B -S "{script}"'
    else:
        command = shlex.join([python, "-I", "-B", "-S", script])
    hook = {"type": "command", "command": command, "timeout": 5}
    return {"hooks": {name: [{"hooks": [hook]}]
                      for name in (*SAMPLES, "PreCompact", "SessionStart")}}


def first_notice(session, level):
    """Share empty markers across processes. Never use input as a filename."""
    key = hashlib.sha256(session.encode("utf-8")).hexdigest()
    root = Path(tempfile.gettempdir())
    marker = root / f"personal-workflow-{key}-{level}"
    cutoff = time.time() - COOLDOWN
    if level == 75:
        try:
            if marker.with_name(f"personal-workflow-{key}-80").lstat().st_mtime > cutoff:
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
        if not -30 <= age <= 600 or not math.isfinite(percent) or percent < 75:
            return
        level = 80 if percent >= 80 else 75
        message = f"最近一次上下文用量约 {int(percent)}%。"
        hint = ("按 personal-workflow 收束长输出，核对当前成果和在途操作。" if level == 75 else
                "仅当任务未完成且用户已明确授权时，按 personal-workflow 在安全点交接。提醒不构成授权。")
    elif name == "PreCompact" and event.get("trigger") == "auto":
        level, message = "before", "即将自动压缩上下文，压缩后请复核当前任务。"
    elif name == "SessionStart" and event.get("source") == "compact":
        level, message = "after", "上下文已压缩，请复核当前任务。"
        hint = "按 personal-workflow 复核最新要求、成果、写入权和在途动作。状态未明时不要重试。"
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
    if sys.argv[1:] == ["--print-config"]:
        try:
            print(json.dumps(config(), indent=2))
        except ValueError as exc:
            sys.exit(str(exc))
    elif not sys.argv[1:]:
        try:
            # Isolated Python (-I) omits the script directory.
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            result = notice(json.load(sys.stdin.buffer))
            if result:
                print(json.dumps(result))
        except Exception:
            # A missing meter, malformed payload or inaccessible cache must not block work.
            pass


if __name__ == "__main__":
    main()
