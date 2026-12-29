"""Resolve host Node.js without searching the current directory or running project code."""
import os
from pathlib import Path
import re
import subprocess
import sys

import store
import workspaces as ws
from oversight import require


class Unavailable(store.StoreError):
    def __init__(self, message):
        super().__init__('blocked', message)


def locate(root=None):
    paired = Path(sys.executable).parent.parent / 'node/bin'
    excluded = (ws.DATA.parent, Path(root)) if root else (ws.DATA.parent,)
    current = Path.cwd()
    for folder in [paired, *(Path(p.strip('"')) for p in os.get_exec_path())]:
        if (not folder.is_absolute() or folder == current or '..' in folder.parts
                or '.private' in str(folder).casefold() or 'node_modules' in str(folder).casefold().split(os.sep)
                or os.name == 'nt' and not re.fullmatch('[a-zA-Z]:', folder.drive)
                or any(folder.is_relative_to(p) for p in excluded)):
            continue
        path = folder / ('node.exe' if os.name == 'nt' else 'node')
        try:
            if (path.is_file() and os.access(path, os.X_OK) and not path.is_symlink()
                    and path.resolve(strict=True) == path):
                return path, '配套环境' if folder == paired else 'PATH'
        except (OSError, ValueError, RuntimeError):
            continue
    raise Unavailable('未找到可用的 Node.js，请核对配套环境或启动进程的 PATH。')


def _run(node, args, raw=b''):
    env = {k: os.environ[k] for k in ('SystemRoot', 'WINDIR', 'TEMP', 'TMP') if k in os.environ}
    try:
        return subprocess.run([str(node), *args], input=raw, capture_output=True, timeout=5,
                              cwd=node.parent, env=env, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except subprocess.TimeoutExpired:
        raise Unavailable('Node.js 检查超时，请核对运行环境。') from None
    except OSError:
        raise Unavailable('无法启动 Node.js，请核对程序和执行权限。') from None


def syntax(name, raw, module=None, offset=0, *, root=None):
    node, _ = locate(root)
    args = ['--check']
    if module is not None:
        args.append('--input-type=' + ('module' if module else 'commonjs'))
    result = _run(node, [*args, '-'], raw)
    if result.returncode:
        error = result.stderr.decode('utf8', 'replace')
        line = re.search(r'\[stdin\]:(\d+)', error)
        reason = next((s for s in error.splitlines() if s.startswith('SyntaxError:')), None)
        if not reason:
            raise Unavailable('Node.js 未完成语法检查，请核对版本与运行环境。')
        location = f':{offset + int(line[1])}' if line else ''
        require(False, f'{name}{location} {reason[:240]}')


def diagnose(*, probe=False):
    try:
        node, source = locate()
        if not probe:
            return True, f'已找到 Node.js · {source}'
        version = _run(node, ['--version'])
        text = version.stdout.decode('ascii', 'replace').strip()
        if version.returncode or not re.fullmatch(r'v\d+\.\d+\.\d+(?:-[a-zA-Z0-9.-]+)?', text):
            raise Unavailable('无法确认 Node.js 版本。')
        if _run(node, ['--check', '-'], b'const x = 1;').returncode:
            raise Unavailable('Node.js 未通过内置语法检查。')
        return True, f'Node.js {text} · {source} · 语法检查可用'
    except Unavailable as exc:
        return False, str(exc)
