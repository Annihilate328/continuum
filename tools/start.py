"""打印指向本机 Continuum 的提示词。在 Codex 中附上任务即可，无需参数。"""
import argparse
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]


def prompt():
    entry = ROOT / "skills" / "continuum" / "SKILL.md"
    if (any(part.rstrip(" .").lower() == ".private" for part in entry.parts)
            or any(c in entry.as_posix() for c in "\r\n`")
            or not entry.is_file() or entry.resolve(strict=True) != entry):
        raise ValueError("请检查仓库中的 SKILL.md 是否存在，并使用不含链接、换行或反引号的路径。")
    return f"请用 `{entry.as_posix()}` 结合项目现状推进我的任务，核验后交付。"


def main():
    for stream in (sys.stdout, sys.stderr):
        if not stream.isatty():
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    _, extra = parser.parse_known_args()
    if extra:
        parser.error("请去掉所有参数，直接运行脚本。把你的需求写在 Codex 对话里。")
    try:
        text = prompt()
    except (OSError, ValueError, RuntimeError) as exc:
        parser.error(str(exc))
    print(text)


if __name__ == "__main__":
    main()
