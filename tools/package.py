"""Build one installable skill archive with Python 3.9+ and no dependencies."""

import argparse
import hashlib
import os
from pathlib import Path
import stat
from tempfile import NamedTemporaryFile
from zipfile import BadZipFile, ZipFile, ZipInfo


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SKILL = "experiment-workflow"
FILES = {
    "experiment-workflow": (
        "SKILL.md",
        "agents/openai.yaml",
        "assets/DELIVERY.md",
        "assets/PROJECT.md",
        "assets/TASK.md",
        "references/WORKFLOW.md",
        "scripts/workflow.py",
    ),
    "personal-workflow": (
        "SKILL.md",
        "agents/openai.yaml",
        "assets/PROJECT.md",
        "assets/TASK.md",
        "references/delivery.md",
        "references/handoff.md",
        "references/memory.md",
        "references/planning.md",
        "references/codex.md",
        "scripts/context_meter.py",
        "scripts/context_hook.py",
        "scripts/handoff.py",
        "scripts/verify_hooks.py",
        "scripts/desktop.py",
    ),
}


def check_path(path, *, directory=False):
    info = path.lstat()
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    # Reject symlinks and Windows reparse points, including directory junctions.
    if not expected(info.st_mode) or (
        os.name == "nt" and info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise ValueError(f"Unexpected file type or link at {path}")


def read_inputs(skill):
    files = {}
    for relative in FILES[skill]:
        path = ROOT / "skills" / skill / relative
        for parent in reversed(path.relative_to(ROOT).parents):
            check_path(ROOT / parent, directory=True)
        check_path(path)
        files[f"{skill}/{relative}"] = path.read_bytes()
    return files


def check_destination(output, marker, files):
    try:
        check_path(output)
    except FileNotFoundError:
        return
    with ZipFile(output) as old:
        names = list(files)
        recognized = [names]
        if output.name == "personal-workflow.zip":
            # Previous releases end after documents, handoff or hook verification.
            recognized.extend([names[:8], names[:12], names[:13]])
        if old.comment != marker or old.namelist() not in recognized:
            raise ValueError(f"Refusing to overwrite an unrecognized archive at {output}")


def main(skill=DEFAULT_SKILL):
    files = read_inputs(skill)
    output = ROOT / "dist" / (skill + ".zip")
    marker = f"{skill}/tools/package.py/v1".encode("ascii")
    try:
        output.parent.mkdir()
    except FileExistsError:
        pass
    check_path(output.parent, directory=True)
    check_destination(output, marker, files)

    temp = NamedTemporaryFile(dir=output.parent, delete=False)
    pending = Path(temp.name)
    try:
        with temp, ZipFile(temp, "w") as archive:
            archive.comment = marker
            for name, content in files.items():
                # ZipInfo defaults to 1980-01-01 and uncompressed storage.
                member = ZipInfo(name)
                member.create_system = 3
                member.external_attr = (stat.S_IFREG | 0o644) << 16
                archive.writestr(member, content)
        with ZipFile(pending) as archive:
            if archive.namelist() != list(files) or any(
                archive.read(name) != content for name, content in files.items()
            ):
                raise ValueError("Archive contents differ from the input files")
        data = pending.read_bytes()
        pending.replace(output)
    finally:
        pending.unlink(missing_ok=True)
    print(f"{output}  {len(data)} bytes  SHA256 {hashlib.sha256(data).hexdigest()}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("skill", choices=FILES, nargs="?", default=DEFAULT_SKILL)
    args = parser.parse_args()
    try:
        main(args.skill)
    except (OSError, ValueError, BadZipFile) as error:
        raise SystemExit(f"Packaging failed: {error}") from error
