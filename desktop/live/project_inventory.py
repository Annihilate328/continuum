"""Bounded on-demand inventory of advertised source names. Never return file bodies."""
from datetime import datetime, timezone
from pathlib import Path
import re
import stat

from oversight import require
import jobs
import store
import template_access
import workspaces as ws

MAX_FILES = 600
EXCLUDE = re.compile(r'(?i)(?:^|[_.-])(?:credentials?|secrets?|auth|passwords?|keystore|private|localconfig)(?:$|[_.-])')


def inventory(server, cmd):
    pid = (server.access or {}).get('project_id')
    require(pid and set(cmd) == {'action', 'project_id', 'revision'} and
            cmd.get('action') == 'inspect' and cmd.get('project_id') == pid and
            type(cmd.get('revision')) is int, '只能在已授权的本项目中读取名称')
    with server.gate, jobs._transaction(server.db) as db:
        data = store.read(db)
        template = template_access.template(data, pid)
        require(template['revision'] == cmd['revision'], '授权模板已更新，请重新核对', 'conflict')
        # Check only this project's enrollment. No caller-supplied path is accepted.
        source = {k: [x for x in data[k] if x['project_id' if k == 'events' else 'id'] == pid]
                  for k in ('projects', 'events')}
        policy = template_access.policies(source).get(pid)
        require(policy and Path(policy['root']) == ws.ROOT and policy['prefix'] == 'desktop/live/' and
                policy['probe'] == ws.PROBE, '项目未登记本机名称识别范围')
        items, partial = visible_names(policy)
        return dict(paths=sorted(items), partial=partial, revision=template['revision'], project_id=pid,
                    at=datetime.now(timezone.utc).isoformat(), prefix=policy['prefix'])

def visible_names(policy):
    """Inventory already-authorized names only. A suggestion never opens a candidate file."""
    hidden = stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM
    require(policy.get('root') == str(ws.ROOT) and policy.get('prefix') == 'desktop/live/'
            and policy.get('probe') == ws.PROBE, '只在本项目已确认的目录内识别')
    require(not any(getattr(ws.directory(p).lstat(), 'st_file_attributes', 0) & hidden
                    for p in (ws.ROOT, ws.ROOT/'desktop', ws.ROOT/policy['prefix'])),
            '不读取隐藏目录')
    folder = ws.directory(ws.ROOT / policy['prefix'])
    items, partial = [], False
    for sub in (folder, folder / 'tests'):
        try:
            ws.directory(sub)
            if getattr(sub.lstat(), "st_file_attributes", 0) & hidden:
                continue
        except FileNotFoundError:
            if sub == folder:
                raise
            continue
        for path in sub.iterdir():
            if path.name.startswith('.') or EXCLUDE.search(path.name):
                continue
            name = path.relative_to(ws.ROOT).as_posix()
            try:
                ws.validate_name(name)
                info = ws.safe(path)
            except (store.StoreError, OSError):
                continue
            attrs = getattr(info, 'st_file_attributes', 0)
            if attrs & (stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM):
                continue
            if len(items) >= MAX_FILES:
                partial = True
                break
            items.append(name)
        if partial:
            break
    return items, partial
