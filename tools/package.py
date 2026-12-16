"""Build the installable skill archive with Python 3.9+ and no dependencies."""

import hashlib
import os
from pathlib import Path
import stat
from tempfile import NamedTemporaryFile
from zipfile import BadZipFile, ZipFile, ZipInfo


ROOT = Path(__file__).resolve().parents[1]
NAME = "experiment-workflow"
OUTPUT = ROOT / "dist" / (NAME + ".zip")
MARKER = b"experiment-workflow/tools/package.py/v1"
FILES = (
    "SKILL.md",
    "agents/openai.yaml",
    "assets/DELIVERY.md",
    "assets/PROJECT.md",
    "assets/TASK.md",
    "references/WORKFLOW.md",
    "scripts/workflow.py",
)


def check_path(path, *, directory=False):
    info = path.lstat()
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    # Reject symlinks and Windows reparse points, including directory junctions.
    if not expected(info.st_mode) or (
        os.name == "nt" and info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise ValueError(f"Unexpected file type or link at {path}")


def read_inputs():
    files = {}
    for relative in FILES:
        path = ROOT / "skills" / NAME / relative
        for parent in reversed(path.relative_to(ROOT).parents):
            check_path(ROOT / parent, directory=True)
        check_path(path)
        files[f"{NAME}/{relative}"] = path.read_bytes()
    return files


def check_destination(files):
    try:
        check_path(OUTPUT)
    except FileNotFoundError:
        return
    with ZipFile(OUTPUT) as old:
        if old.comment != MARKER or old.namelist() != list(files):
            raise ValueError(f"Refusing to overwrite an unrecognized archive at {OUTPUT}")


def main():
    files = read_inputs()
    try:
        OUTPUT.parent.mkdir()
    except FileExistsError:
        pass
    check_path(OUTPUT.parent, directory=True)
    check_destination(files)

    temp = NamedTemporaryFile(dir=OUTPUT.parent, delete=False)
    pending = Path(temp.name)
    try:
        with temp, ZipFile(temp, "w") as archive:
            archive.comment = MARKER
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
        pending.replace(OUTPUT)
    finally:
        pending.unlink(missing_ok=True)
    print(f"{OUTPUT}  {len(data)} bytes  SHA256 {hashlib.sha256(data).hexdigest()}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, BadZipFile) as error:
        raise SystemExit(f"Packaging failed: {error}") from error
