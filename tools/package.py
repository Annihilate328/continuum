"""Build the self-contained Continuum archive with Python 3.9+ and no dependencies."""

import argparse
import hashlib
import os
from pathlib import Path
import stat
from tempfile import NamedTemporaryFile
from zipfile import BadZipFile, ZipFile, ZipInfo


ROOT = Path(__file__).resolve().parents[1]
SKILL = "continuum"
FILES = (
    "SKILL.md",
    "agents/openai.yaml",
    "assets/PROJECT.md",
    "assets/TASK.md",
    "assets/DELIVERY.md",
    "references/planning.md",
    "references/memory.md",
    "references/experiments.md",
    "references/handoff.md",
    "references/dispatch.md",
    "references/coordination.md",
    "references/app-server.md",
    "references/delivery.md",
    "references/codex.md",
    "scripts/workflow.py",
    "scripts/context_meter.py",
    "scripts/context_hook.py",
    "scripts/handoff.py",
    "scripts/dispatch.py",
    "scripts/feedback.py",
    "scripts/usage.py",
    "scripts/app_server.py",
    "scripts/desktop.py",
)

# Replace older member lists only for exact, previously released builds.
PRIOR_BUILDS = {
    157677: "0e02375712641683767adc6cbb9efc56ee07fa6638b71ebd3daad07d637e9a41",
    126084: "f06fafe43702aefbb8acc8580e70579d22129ec19971b8bd3f073e0a671600e4",
    96949: "22b636c8a5fc206bdd15a949569d9a81f8b0d522cdf579c7e85436e8cdad413d",
    120486: "c71e7dffec14a89de30fbcfee8bfa1a8fa2e172f0f4642bcbe781e7a90325f0b",
    121341: "037aa47bba31097db74bcc100d6b5b13128018deaf2fd7cede33c21976d78058",
}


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
        path = ROOT / "skills" / SKILL / relative
        for parent in reversed(path.relative_to(ROOT).parents):
            check_path(ROOT / parent, directory=True)
        check_path(path)
        files[f"{SKILL}/{relative}"] = path.read_bytes()
    return files


def check_destination(output, marker, files):
    try:
        check_path(output)
    except FileNotFoundError:
        return
    with ZipFile(output) as old:
        if old.comment == marker:
            if old.namelist() == list(files):
                return
            digest = PRIOR_BUILDS.get(output.stat().st_size)
            if digest and hashlib.sha256(output.read_bytes()).hexdigest() == digest:
                return
    raise ValueError(f"Refusing to overwrite an unrecognized archive at {output}")


def main():
    files = read_inputs()
    output = ROOT / "dist" / (SKILL + ".zip")
    marker = f"{SKILL}/tools/package.py/v1".encode("ascii")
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
    parser.add_argument("skill", nargs="?", choices=[SKILL], default=SKILL)
    parser.parse_args()
    try:
        main()
    except (OSError, ValueError, BadZipFile) as error:
        raise SystemExit(f"Packaging failed: {error}") from error
