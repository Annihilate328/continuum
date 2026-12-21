"""Visual evidence from an isolated renderer. Never run the candidate’s scripts."""
from base64 import b64encode
import os
from pathlib import Path
import subprocess
import tempfile

from oversight import require
import workspaces as ws
from creation_files import VISUAL
import creation_motion
import creation_html


def page(ext, text, motion=None, *, notes=None):
    prefix = ('<!doctype html><meta charset="utf-8">'
              '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
              'style-src \'unsafe-inline\'; img-src data:; base-uri \'none\'; form-action \'none\'">')
    if ext == 'svg':
        if motion:
            return prefix + creation_motion.sheet(text, motion['times'])
        payload = b64encode(text.encode('utf-8')).decode('ascii')
        return (prefix + '<style>body{margin:0;background:white}img{width:100vw;height:100vh;'
                'object-fit:contain;display:block}</style><img alt="" src="data:image/svg+xml;base64,'
                + payload + '">')
    return creation_html.page(text, notes if notes is not None else [])


def edge():
    for key in ('ProgramFiles(x86)', 'ProgramFiles'):
        base = os.getenv(key)
        if base:
            path = Path(base) / 'Microsoft/Edge/Application/msedge.exe'
            if (path.is_absolute() and '.private' not in str(path).casefold()
                    and path.is_file() and path.resolve() == path):
                return path
    return None


def snapshot(ext, text, motion=None, *, notes=None):
    notes = [] if notes is None else notes
    browser = edge()
    if browser is None:
        return None
    with tempfile.TemporaryDirectory(prefix='continuum-preview-', ignore_cleanup_errors=True) as name:
        root = Path(name).resolve()
        source, dest = root / 'static.html', root / 'preview.png'
        source.write_bytes(page(ext, text, motion, notes=notes).encode('utf8'))
        args = [str(browser), '--headless', '--disable-background-networking', '--disable-sync',
                '--disable-extensions', '--disable-component-update', '--no-first-run',
                '--disable-default-apps', '--no-default-browser-check', '--hide-scrollbars',
                '--disable-features=Translate', '--host-resolver-rules=MAP * ~NOTFOUND',
                '--user-data-dir=' + str(root / 'profile'), '--window-size=1200,900',
                '--screenshot=' + str(dest), source.as_uri()]
        if ext != 'svg':
            args[1:1] = ['--dump-dom', '--virtual-time-budget=1000']
        result = subprocess.run(args, cwd=root, timeout=28, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if result.returncode or not dest.is_file() or dest.stat().st_size > ws.MAX_BYTES:
            return None
        if ext != 'svg':
            note = creation_html.observation(result.stdout)
            if not note:
                return None
            notes.append(note)
        raw = dest.read_bytes()
        if raw.startswith(b'\x89PNG\r\n\x1a\n') and raw.endswith(b'IEND\xaeB\x60\x82'):
            return raw
    return None


def _capture(row, meta):
    ext = row['name'].rsplit('.', 1)[-1].lower()
    if ext not in VISUAL:
        return None
    notes = []
    try:
        png = snapshot(ext, row['text'], meta.get('motion'), notes=notes)
    except (OSError, subprocess.SubprocessError, ValueError, RecursionError, AssertionError):
        png = None
    if png:
        meta['picture'] = ws.digest(png)
    else:
        notes.append('未取得可核实的渲染图，请核对文件。预览缺失不能直接判为内容缺失。')
    if notes:
        meta['preview_note'] = ''.join(notes)
    return png


def make(folder, rows, manifest):
    ws.directory(folder, create=True)
    for i, (row, meta) in enumerate(zip(rows, manifest)):
        png = _capture(row, meta)
        if png:
            dest = folder / f'{i}.png'
            with dest.open('xb') as f:
                f.write(png)


def source_views(folder, rows, manifest, *, local):
    """Render HTML with current support from verified bytes. Keep historical receipts and images intact."""
    visible = [dict(item) for item in manifest]
    fresh = {}
    for i, (row, meta) in enumerate(zip(rows, visible)):
        ext = row['name'].rsplit('.', 1)[-1].lower()
        if ext not in VISUAL or (meta.get('picture') and ext == 'svg'):
            continue
        require(ws.digest(row['text'].encode('utf8')) == meta['sha256'], '预览原件与验收版本不符。')
        meta.pop('picture', None)
        meta.pop('preview_note', None)
        png = _capture(row, meta)
        if png:
            path = None
            if local:
                # A local CLI returns paths. The independent host consumes PNG bytes directly.
                path = ws.directory(ws.SCRATCH / 'source-views', create=True) / (meta['picture'] + '.png')
                try:
                    with path.open('xb') as f:
                        f.write(png)
                except FileExistsError:
                    ws.safe(path)
                    require(path.read_bytes() == png, '已有预览与重绘结果不符。')
            fresh[i] = (i, path, png)
    original = [item if i not in fresh else {} for i, item in enumerate(visible)]
    images = sorted([*pictures(folder, original), *fresh.values()], key=lambda v: v[0])
    return visible, images


def pictures(folder, manifest, *, runtime=None):
    if not any(v.get('picture') for v in manifest):
        return
    folder = ws.archive_location(folder, runtime)
    for i, meta in enumerate(manifest):
        if meta.get('picture'):
            path = folder / f'{i}.png'
            ws.safe(path)
            raw = path.read_bytes()
            require(ws.digest(raw) == meta['picture'], '静态图已发生变化，请保留原件。')
            yield i, path, raw
