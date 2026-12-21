"""Lifecycle of a user-started loopback server. No installed service or stored browser IDs."""
import os
from pathlib import Path
import re
import threading
import time

import store

_PRODUCT = r'OpenAI\.Codex_\d+\.\d+\.\d+\.\d+_(x64|arm64)__2p2nqsd0c76g0'


def executable(raw):
    """Follow a Windows Store update only for the already selected product and install root."""
    old = Path(raw)
    if old.is_file():
        return old
    if os.name != 'nt' or not old.is_absolute() or len(old.parts) < 6:
        return None
    package = old.parents[2]
    original = re.fullmatch(_PRODUCT, package.name, re.I)
    if not original or package.parent.name.lower() != 'windowsapps' or old != package/'app/resources/codex.exe':
        return None
    return installed_codex(package.parent, original[1])


def installed_codex(parent=None, architecture=None):
    """Discover the registered Windows app. Never run a project-local or PATH executable."""
    if os.name != 'nt':
        return None
    import ctypes as c
    try:
        family = 'OpenAI.Codex_2p2nqsd0c76g0'
        lookup = c.windll.kernel32.GetPackagesByPackageFamily
        path_for = c.windll.kernel32.GetPackagePathByFullName
        count, size = c.c_uint(), c.c_uint()
        if lookup(family, c.byref(count), None, c.byref(size), None) != 122 or not 0 < count.value < 32:
            return None
        names = (c.c_wchar_p * count.value)()
        buffer = c.create_unicode_buffer(size.value)
        if lookup(family, c.byref(count), names, c.byref(size), buffer):
            return None
        candidates = set()
        for name in names:
            match = re.fullmatch(_PRODUCT, name, re.I)
            if not match or (architecture and match[1].lower() != architecture.lower()):
                continue
            length = c.c_uint()
            if path_for(name, c.byref(length), None) != 122:
                continue
            value = c.create_unicode_buffer(length.value)
            if path_for(name, c.byref(length), value):
                continue
            current = Path(value.value)
            target = current/'app/resources/codex.exe'
            if (current.is_absolute() and current.parent.name.lower() == 'windowsapps'
                    and (not parent or current.parent == parent) and current.name == name
                    and '.private' not in str(current).casefold() and target.is_file()
                    and target.resolve() == target):
                candidates.add(target)
        return next(iter(candidates)) if len(candidates) == 1 else None
    except (AttributeError, OSError, TypeError, ValueError):
        return None


class Lifecycle:
    def __init__(self):
        self.lock = threading.Lock()
        self.writes = 0
        self.stopping = False
        self.pages = {}
        self.opening = 0

    def visit(self, page, hidden=False):
        if not page or not re.fullmatch('[a-f0-9-]{36}', page):
            return
        with self.lock:
            self.opening = 0
            self.pages[page] = time.monotonic() + (85 if hidden else 12)
            self._prune()

    def _prune(self):
        now = time.monotonic()
        self.pages = {key: until for key, until in list(self.pages.items())[-128:] if until > now}

    def open_page(self):
        with self.lock:
            self._prune()
            return bool(self.pages or self.opening > time.monotonic())

    def arrive(self):
        with self.lock:
            self.opening = time.monotonic() + 12

    def leave(self, page):
        with self.lock:
            self.pages.pop(page, None)

    def begin(self):
        with self.lock:
            if self.stopping:
                return False
            self.writes += 1
            return True

    def end(self):
        with self.lock:
            self.writes -= 1

    def stop(self, server):
        # Count all admitted POSTs, including ones waiting for the DB lock and those
        # temporarily outside that lock. Once stopped, no later request can sneak in.
        import dispatch_queue
        from contextlib import closing
        with server.gate, self.lock:
            if (self.writes != 1 or self.stopping or server.callbacks or server.metering
                    or getattr(server, 'active_push', None) or getattr(server, 'checking_commit', False)):
                raise store.StoreError('blocked', '本机还有操作未结束。请稍后再停。')
            if server.db.is_file() and server.db.stat().st_size:
                with closing(store._connect(server.db, readonly=True)) as db:
                    db.execute('BEGIN')
                    if store._schema(db) and dispatch_queue.busy(db):
                        raise store.StoreError('blocked', '还有执行、待核实回合、协作、排队或审批。请先查看待办和任务。')
            self.stopping = True
