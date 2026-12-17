"""Print one local Codex prompt. No installation, configuration or network access."""
import argparse
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
PROMPTS = {
    "personal": (
        "推进当前任务。先核对已有成果和本轮目标，能直接完成就直接交付。"
        "复杂工作先验证最可能影响结果的假设，复用一处进度记录，完成后用实际成果验收。"
    ),
    "resume": (
        "接手当前项目。先核实最新要求、实际文件、写入权和在途动作。"
        "指出旧摘要与原件的冲突，在授权范围内继续下一步并验收。状态不明的操作先查回执，不重复执行。"
    ),
    "experiment": (
        "判断当前实验的候选方案是否值得采用。用一张任务单记录对照、主指标、必过条件和停止条件。"
        "先验证改动是否实际生效，再用端到端证据说明保留哪版、还缺什么和下一步。"
    ),
    "desktop": (
        "为当前本机桌面项目配置自动交接。先核实唯一项目 ID 和根目录。"
        "仅限这个项目，我允许 PostToolUse 监测上下文，达到 80%、仍有待办且能安全交出时，"
        "每条任务链自动新建一次同项目独立聊天。允许 PermissionRequest 仅审核与真实信号、"
        "来源、项目、未用票据、记录摘要和固定指令完全匹配的建聊申请，其他请求保留原审批。"
        "按手册用 desktop.py prepare --review-create 预览并核实差异。保留现有设置，"
        "不要改个人配置或代我授信，需要审核时告诉我。"
    ),
}


def prompt(mode):
    skill = "experiment-workflow" if mode == "experiment" else "personal-workflow"
    entry = ROOT / "skills" / skill / "SKILL.md"
    if (any(part.rstrip(" .").lower() == ".private" for part in entry.parts)
            or any(c in entry.as_posix() for c in "\r\n`")
            or not entry.is_file() or entry.resolve(strict=True) != entry):
        raise ValueError("Use a checkout with a readable, unlinked SKILL.md and a plain path.")
    return f"请按 `{entry.as_posix()}` {PROMPTS[mode]}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", nargs="?", choices=tuple(PROMPTS), default="personal",
                        help="desktop prints an opt-in prompt for one verified local project")
    args = parser.parse_args()
    try:
        text = prompt(args.mode)
    except (OSError, ValueError, RuntimeError) as exc:
        parser.error(str(exc))
    if not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
