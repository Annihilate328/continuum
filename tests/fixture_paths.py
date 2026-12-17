"""Disposable, shell-safe workspaces for offline Hook tests."""
import os
from pathlib import Path
import tempfile


ROOT = Path(__file__).resolve().parents[1]


def shell_workspace():
    # Resolve Windows 8.3 aliases before matching absolute project paths.
    parent = Path(tempfile.gettempdir()).resolve(strict=True)
    # Some Windows environments put !sandbox in TEMP. The production
    # configuration generator correctly refuses those shell paths.
    if os.name == "nt" and any(c in str(parent) for c in '"%!&|<>^`$;()\r\n'):
        parent = ROOT
    return tempfile.TemporaryDirectory(prefix=".workflow-test-", dir=parent)
