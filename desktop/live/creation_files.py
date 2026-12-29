"""Output-only creation. The chosen directory is never an Agent workspace."""
import contextlib
import csv
import io
import json
import os
from pathlib import Path
import re
import unicodedata
import xml.etree.ElementTree as ET

import local_folder
import creation_motion
from oversight import require
import workspaces as ws

MAX_FILES = 32
MAX_BYTES = 384 * 1024
TYPES = ('txt md markdown csv tsv json jsonl yaml yml toml xml html htm css svg '
         'py js mjs cjs jsx ts tsx go java rs c cpp h hpp cs sql lua rb sh r tex').split()
VISUAL = ('svg', 'html', 'htm')
DEVICE = re.compile(r'(?:con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³])', re.I)
URL = re.compile(r'url\s*\(([^)]*)\)', re.I)


def _external(value):
    return any(not address.strip().strip('"\'').startswith('#') for address in URL.findall(value))


def names(values):
    """Use one portable spelling for each file and directory in a delivery."""
    require(type(values) is list and 1 <= len(values) <= MAX_FILES,
            f'请选择 1 至 {MAX_FILES} 个普通文本文件。')
    entries = {}
    for name in values:
        require(type(name) is str and 1 <= len(name) <= 160, '相对路径无效或过长。')
        parts = name.split('/')
        require(len(parts) <= 8 and '.' in parts[-1] and parts[-1].rsplit('.', 1)[1].lower() in TYPES,
                '请使用支持的扩展名，最多七级子目录。')
        key = ()
        for i, part in enumerate(parts):
            folded = unicodedata.normalize('NFKC', part).casefold()
            require(all(re.fullmatch(r'\w[\w .()-]*', p) and not p.endswith((' ', '.'))
                        and '..' not in p and '.private' not in p.casefold()
                        and not DEVICE.fullmatch(p.split('.')[0].rstrip()) for p in (part, folded))
                    and len(part.encode('utf-16-le')) <= 192,
                    '请用 / 分隔相对路径，不含隐藏项、设备名、空段或连续的点。')
            key += (folded,)
            folder = i < len(parts) - 1
            require(key not in entries or folder and entries[key] == part,
                    '存在重名、大小写冲突或文件与目录同名。')
            entries[key] = part if folder else None
    return values


def unique(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError('重复字段')
        obj[key] = value
    return obj


def _invalid(_):
    raise ValueError('需要有限数字')


def parse(text):
    return json.loads(text, object_pairs_hook=unique, parse_constant=_invalid)


def _xml(text, svg):
    require(not re.search(r'<!ENTITY|<!DOCTYPE|<\?xml-stylesheet', text, re.I),
            'XML 文件不能包含实体声明、文档类型或外部样式表。')
    tree = ET.fromstring(text)
    if not svg:
        return 'XML 结构通过'
    require(tree.tag == '{http://www.w3.org/2000/svg}svg', '缺少 SVG 根元素或命名空间。')
    require('viewBox' in tree.attrib or all(k in tree.attrib for k in ('width', 'height')),
            '矢量图缺少画布尺寸。')
    blocked = {'script', 'foreignobject', 'iframe', 'object', 'embed', 'audio', 'video',
               'animatemotion', 'animatecolor', 'set', 'discard', 'handler'}
    for node in tree.iter():
        tag = node.tag.split('}')[-1].casefold()
        require(tag not in blocked, '仅支持无脚本、无嵌入页面的矢量图和受限的声明式动画。')
        for key, v in node.attrib.items():
            attr = key.split('}')[-1].casefold()
            require(not attr.startswith('on') and attr not in ('src', 'base')
                    and (attr != 'href' or v.startswith('#'))
                    and not _external(v), '矢量图含外部引用或事件处理器。')
        if tag == 'style':
            style = node.text or ''
            require(not _external(style) and '@import' not in style.casefold(),
                    '样式表需使用本地内容。')
    return '声明式动画结构通过' if creation_motion.timeline(tree) else '静态矢量图结构通过'


def inspect_text(name, text):
    ext = name.rsplit('.', 1)[1].lower()
    require(type(text) is str and text.strip() and '\0' not in text, '文件必须有完整的 UTF-8 正文。')
    value = text.removeprefix('\ufeff')
    try:
        if ext == 'json':
            parse(value)
            return 'JSON 解析通过'
        if ext == 'jsonl':
            for row in value.splitlines():
                parse(row)
            return '逐行 JSON 解析通过'
        if ext in ('csv', 'tsv'):
            reader = csv.reader(io.StringIO(value, newline=''), delimiter=',' if ext == 'csv' else '\t', strict=True)
            sizes = [len(row) for row in reader if row]
            require(sizes and min(sizes) == max(sizes), '表格缺少内容或各行列数不一致。')
            return f'{len(sizes)} 行 × {sizes[0]} 列'
        if ext in ('xml', 'svg'):
            return _xml(value, ext == 'svg')
        if ext == 'toml':
            import tomllib
            tomllib.loads(value)
            return 'TOML 解析通过'
    except (ValueError, ET.ParseError, csv.Error, RecursionError, OverflowError):
        require(False, name + ' 未通过格式校验。')
    return 'UTF-8 文本完整，未执行文件'


def candidates(rows, planned):
    require(type(rows) is list and len(rows) == len(planned) and
            all(type(v) is dict and set(v) == {'name', 'text'} for v in rows),
            '生成的文件数量或结构不符合计划。')
    require(names([x['name'] for x in rows]) == planned, '生成的文件清单与规划不符。')
    result, total = [], 0
    for item in rows:
        name, text = item['name'], item['text']
        require(isinstance(text, str), '候选文件正文无效。')
        raw = text.encode('utf-8')
        total += len(raw)
        require(total <= MAX_BYTES, '本次文件合计超过 384 KiB，未截断或写入。')
        meta = dict(name=name, size=len(raw), sha256=ws.digest(raw), check=inspect_text(name, text))
        if name.lower().endswith('.svg'):
            motion = creation_motion.timeline(ET.fromstring(text.removeprefix('\ufeff')))
            if motion:
                meta['motion'] = motion
        result.append(meta)
    return result


def verify_manifest(rows, manifest):
    """Compare source bytes independently of the optional, separately bound preview."""
    core = [{key: value for key, value in item.items() if key not in ('picture', 'preview_note')}
            for item in manifest]
    require(candidates(rows, [item['name'] for item in manifest]) == core,
            '候选文件与预览时核对的原文不符。')


def directory(value, expected=None, *, empty=True):
    root = ws.external_project(Path(local_folder.folder(value)))
    require(not root.is_relative_to(ws.ROOT) and not ws.ROOT.is_relative_to(root),
            '请选择控制台程序目录之外的独立空文件夹。')
    info = root.stat()
    ident = [str(info.st_dev), str(info.st_ino)]
    require(info.st_ino and (expected is None or ident == expected),
            '目录已被替换，请重新核对。')
    if empty:
        with os.scandir(root) as listing:
            require(next(listing, None) is None, '这个文件夹已有内容。请选择独立空文件夹，现有文件不会被覆盖。')
    return root, ident


@contextlib.contextmanager
def _pin(root, *, nested=False):
    """On Windows, lock directory identities against rename during exclusive creation."""
    if os.name != 'nt':
        fd = os.open(root, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
        try:
            yield fd
        finally:
            os.close(fd)
        return
    import ctypes
    from ctypes import wintypes as w
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    open_dir = kernel.CreateFileW
    open_dir.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.DWORD, w.HANDLE]
    open_dir.restype = w.HANDLE
    kernel.CloseHandle.argtypes = [w.HANDLE]
    handles = []
    try:
        for path in ([root] if nested else [*reversed(root.parents), root]):
            if path == path.parent:
                continue
            handle = open_dir(str(path), 0x80, 3, None, 3, 0x02200000, None)
            require(handle not in (None, w.HANDLE(-1).value), '无法锁定所选目录，请确认目录未被占用。')
            handles.append(handle)
            ws.safe(path, directory=True)
        yield None
    finally:
        for handle in reversed(handles):
            kernel.CloseHandle(handle)


@contextlib.contextmanager
def _tree(root, paths, *, create=False, exact=False):
    """Pin only named directories. Never follow a link or walk an unlisted sibling."""
    with contextlib.ExitStack() as locks:
        handles = {root: locks.enter_context(_pin(root))}
        expected = {root: set()}
        for name in names(paths):
            directory = root
            for part in name.split('/')[:-1]:
                child = directory / part
                if child not in handles:
                    if create:
                        fd = handles[directory]
                        os.mkdir(child if fd is None else part, mode=0o700, dir_fd=fd)
                    expected[directory].add(part)
                    handles[child] = locks.enter_context(_pin(child, nested=True))
                    expected[child] = set()
                directory = child
            expected[directory].add(Path(name).name)
        yield handles
        if exact:
            for path, fd in handles.items():
                with os.scandir(path if fd is None else fd) as listing:
                    require({e.name for e in listing} == expected[path],
                            '目录内容与清单不符，请保留现场。不会补写或覆盖。')


def checked_rows(root, planned):
    """Read an exact sandbox copy before verifying it against a host digest."""
    with _tree(root, planned, exact=True):
        return [dict(name=name, text=ws.read(root/name).decode('utf8')) for name in planned]


def verify_saved(root, manifest, *, exact=False):
    """Read only the requested files. Unlisted files are never implicit input."""
    result = {}
    with _tree(root, [v['name'] for v in manifest], exact=exact):
        for item in manifest:
            name = item['name']
            raw = ws.read(root / name)
            require(len(raw) == item['size'] and ws.digest(raw) == item['sha256'],
                    '文件与核对过的内容不同，请保留现场。')
            result[name] = raw
    return result


def delivery_state(value, expected, manifest):
    """An interrupted write is recoverable only for a wholly empty or identical tree."""
    root, _ = directory(value, expected, empty=False)
    with _pin(root) as fd:
        directory(value, expected, empty=False)
        with os.scandir(root if fd is None else fd) as listing:
            if next(listing, None) is None:
                names([v['name'] for v in manifest])
                return 'empty'
        verify_saved(root, manifest, exact=True)
        return 'identical'


def save(value, expected, rows, manifest):
    """Never remove or replace a file. Report partial writes separately in the ledger."""
    verify_manifest(rows, manifest)
    root, _ = directory(value, expected)
    with _pin(root):
        directory(value, expected)
        with _tree(root, [r['name'] for r in rows], create=True, exact=True) as handles:
            written = {}
            for row in rows:
                path = root / row['name']
                fd = handles[path.parent]
                if path.parent not in written:
                    written[path.parent] = {p.name for p in handles if p.parent == path.parent}
                with os.scandir(path.parent if fd is None else fd) as listing:
                    require({e.name for e in listing} == written[path.parent], '保存期间目录内容发生变化。')
                flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0)
                written[path.parent].add(path.name)
                with os.fdopen(os.open(path if fd is None else path.name, flags, 0o600, dir_fd=fd), 'wb') as f:
                    f.write(row['text'].encode('utf8'))
                    f.flush()
                    os.fsync(f.fileno())
        directory(value, expected, empty=False)
        verify_saved(root, manifest)
