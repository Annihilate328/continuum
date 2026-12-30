"""Source inventory and guards for read-only Git previews."""
import hashlib
import json
import re

import store
import workspaces as ws

PRIVATE = re.compile(rb'(?i)(?:[a-z]:[\\/](?:users|continuum)[\\/]|(?:sk-|gh[pousr]_|github_pat_)[A-Za-z0-9_-]{18,}|'
                     rb'-----BEGIN [A-Z ]*PRIVATE KEY-----|[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}|'
                     rb'https?://[^/\s]{1,160}:[^/\s]{1,160}@|(?:password|api[_-]?key|access[_-]?token)\s*[:=]\s*["\x27][^"\x27]{8,}["\x27])')
PROTECTED = re.compile(r'(?i)(?:^|[./_-])(?:private|keys?|credentials?|secrets?|passwords?|keystore|token|\.env)(?:$|[./_-])')


def require(condition, message):
    if not condition:
        raise store.StoreError('blocked', message)


def digest(body):
    return hashlib.sha256(body).hexdigest()


def fingerprint(value):
    return digest(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',',':')).encode())


def payload_names():
    # The runtime list is an explicit source boundary, not permission to publish the entire tree.
    import portable
    names = {'desktop/live/'+k+'.py' for k in portable.MODULES}
    for value,_ in portable.WEB.values():
        if value=='../icons.js':
            names.add('desktop/icons.js')
        elif re.fullmatch(r'[a-z][a-z0-9_]*\.(?:js|css|html)',value):
            names.add('desktop/live/'+value)
    return names | {'desktop/live/start.cmd','desktop/live/LOCAL.md','desktop/live/portable.py',
                    'desktop/live/verify_source.py','.gitignore'}


def safe_name(path):
    return (isinstance(path,str) and len(path)<220 and '..' not in path and
            not PROTECTED.search(path) and '.private' not in path.casefold()
            and not re.search(r'[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069:|\\]',path)
            and (path in ('.gitattributes','.gitignore') or all(not v.startswith('.') for v in path.split('/')))
            and all(part not in ('','.','..') and part==part.rstrip(' .') for part in path.split('/')))


def safe_body(raw):
    require(len(raw)<=ws.MAX_BYTES and b'\x00' not in raw and not PRIVATE.search(raw),
            "包含本机标识、疑似凭据、二进制或超长内容，不能在此预览。")
    raw.decode('utf-8')
    return raw


def current(path, names):
    require(safe_name(path) and path in names, "超出可查看的程序文件范围。")
    src = ws.ROOT / path
    ws.directory(src.parent)
    return safe_body(ws.read(src))
