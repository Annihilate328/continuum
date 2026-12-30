"""Explicit, reversible recovery of delivered native branches. Never resume a turn."""
from contextlib import closing
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import threading
from uuid import uuid4

import bridge
import jobs
import local_service
import native_lineage
import native_team
import native_watch as watch
from oversight import require
import store
import workspaces as ws

_lock = threading.Lock()
_kind = 'dialogue.recovery'
_errors = (OSError, sqlite3.Error, ValueError, TypeError, AttributeError, KeyError,
           OverflowError, RecursionError, bridge.Blocked, subprocess.SubprocessError)


def resolve(conn, owner, thread, root):
    """Resolve a UUID or unique path through verified, same-project spawn edges."""
    key = watch.root_key(str(root))
    if not key or not watch.uuid(owner) or not isinstance(thread, str):
        return None
    lead = conn.execute('''SELECT cwd,project_id,agent_path FROM threads WHERE id=? AND
        NOT EXISTS(SELECT 1 FROM thread_spawn_edges WHERE child_thread_id=?)''', (owner, owner)).fetchone()
    if not lead or watch.root_key(lead[0]) != key or lead[2] not in (None, '/root'):
        return None
    if thread in (owner, '/root'):
        return owner
    path = thread
    if watch.uuid(thread):
        row = conn.execute('SELECT agent_path FROM threads WHERE id=?', (thread,)).fetchone()
        path = row and row[0]
    if not isinstance(path, str) or len(path) > 255 or not watch.PATH.fullmatch(path):
        return None
    parent, prefix = owner, '/root'
    for part in path.split('/')[2:]:
        prefix += '/' + part
        rows = conn.execute('''SELECT t.id,t.cwd,t.project_id,e.status,
            (SELECT COUNT(*) FROM thread_spawn_edges WHERE child_thread_id=t.id)
            FROM thread_spawn_edges e JOIN threads t ON t.id=e.child_thread_id
            WHERE e.parent_thread_id=? AND t.agent_path=? LIMIT 2''', (parent, prefix)).fetchall()
        if len(rows) != 1:
            return None
        child, cwd, project, status, count = rows[0]
        if (not watch.uuid(child) or watch.root_key(cwd) != key or status not in ('open', 'closed')
                or count != 1 or not watch.child_project(conn, lead[1], project, child, parent, prefix)):
            return None
        parent = child
    return parent if thread in (path, parent) else None


@lru_cache(maxsize=2)
def _supported(exe, modified):
    """Require the installed executable to advertise both operations before offering either."""
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run([exe, 'app-server', 'generate-json-schema', '--out', tmp], cwd=tmp,
                       env=dict(os.environ, CODEX_HOME=tmp, CODEX_SQLITE_HOME=tmp),
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), check=True, timeout=12)
        spec = json.loads((Path(tmp)/'ClientRequest.json').read_bytes())
        methods = {name for entry in spec['oneOf']
                   for name in entry['properties']['method'].get('enum', [])}
        return {'thread/archive', 'thread/unarchive'} <= methods


def _exclusive(db, pid, task, owner, nodes):
    # Match UUIDs everywhere. A path on another proven controller is a distinct identity.
    ids = json.dumps(list(nodes))
    aliases = json.dumps([v[1] for v in nodes.values()])
    db.create_function('canonical_thread', 1, lambda s: native_team.identity(s) if s else None)
    shared = db.execute('''SELECT 1 FROM assignments a LEFT JOIN events e ON e.project_id=a.project_id
        AND e.task_id=a.task_id AND e.assignment_id=a.id AND e.kind='assignment.create'
        WHERE (a.project_id,a.task_id) != (?,?) AND (canonical_thread(a.thread_id) IN (SELECT value FROM json_each(?)) OR
        (lower(a.thread_id) IN (SELECT value FROM json_each(?)) AND
        coalesce(json_extract(e.evidence,'$.owner'),?)=?)) LIMIT 1''', (pid, task, ids, aliases, owner, owner)).fetchone()
    leaders = db.execute('''SELECT 1 FROM events e, json_each(?) j
        WHERE (e.kind LIKE 'dialogue.%' OR e.kind LIKE 'native.%' OR e.kind='creation.start')
        AND j.value IN (json_extract(e.evidence,'$.owner'),json_extract(e.evidence,'$.source'),
        json_extract(e.evidence,'$.origin'),json_extract(e.evidence,'$.target')) LIMIT 1''', (ids,)).fetchone()
    require(not shared and not leaders, '子树关联其他任务、来源或交接对话，保留原状。')
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='jobs'").fetchone():
        require(not db.execute('''SELECT 1 FROM jobs WHERE canonical_thread(thread_id) IN (SELECT value FROM json_each(?))
            OR (project_id=? AND task_id=? AND status IN ('queued','starting','running','unknown'))
            LIMIT 1''', (ids, pid, task)).fetchone(), '另有执行记录或回合未决。')


def _scope(db, path, key):
    pid, task, aid = key
    binding = watch.project(path, pid)
    row = store._require(db, 'tasks', project_id=pid, id=task)
    team = native_team.read(db, pid, task, detailed=False)
    initial = db.execute("""SELECT json_extract(evidence,'$.server_project') FROM events
        WHERE project_id=? AND task_id=? AND kind='dialogue.native' AND source=?
        AND json_extract(evidence,'$.edition')=?""", (pid, task, native_team.SOURCE, ws.VERSION)).fetchall()
    require(len(initial)==1 and row['status'] == 'completed' and team and team['ready'] and team['basis']
            and not native_team.relay_state(db, pid, task), '仅可回收本版已独立验收并交付、无交接的原生任务。')
    owner = team['owner']
    agents = {a['id']: a for a in team['agents']}
    selected = agents.get(aid)
    require(selected and selected.get('owner') == owner and selected['status'] == 'accepted',
            '须选择当前主控的已验收分工。')
    start, end = map(native_lineage._ms, (row['created_at'], row['updated_at']))
    with closing(watch.state_reader(watch.state_file())) as host:
        target = resolve(host, owner, selected['thread'], binding[0])
        lead = host.execute('SELECT project_id FROM threads WHERE id=? AND archived=0', (owner,)).fetchone()
        require(target and target != owner and lead and lead[0] and initial[0][0] in (None, lead[0]),
                '主控、项目或子对话身份不唯一。')
        nodes, todo = {}, [target]
        while todo:
            tid = todo.pop()
            require(tid not in nodes and len(nodes) < watch.MAX_AGENTS and
                    resolve(host, owner, tid, binding[0]) == tid, '子树不完整或包含其他项目。')
            parent, name, created, updated, archived = host.execute('''SELECT e.parent_thread_id,
                t.agent_path,t.created_at_ms,t.updated_at_ms,t.archived FROM threads t
                JOIN thread_spawn_edges e ON e.child_thread_id=t.id WHERE t.id=?''', (tid,)).fetchone()
            matches = [a for a in agents.values() if a['thread'] in (name, tid)]
            require(len({a['role'] for a in matches}) == 1 and matches[-1]['status'] == 'accepted' and all(
                a.get('owner') == owner and a['status'] in ('accepted', 'rejected') and
                (resolve(host, owner, agents[a['parent']]['thread'], binding[0]) if a.get('parent')
                 else owner) == parent for a in matches), '存在未登记、未验收或上级不符的下级。')
            require(type(created) is int and type(updated) is int and start <= created <= end
                    and (parent not in nodes or nodes[parent][2] <= created)
                    and created <= updated <= watch.millis() and archived in (0, 1),
                    '子对话的时间或归档状态不可核实。')
            nodes[tid] = (parent, name, created, updated, archived)
            todo.extend(r[0] for r in host.execute('''SELECT child_thread_id FROM thread_spawn_edges
                WHERE parent_thread_id=? ORDER BY child_thread_id LIMIT ?''', (tid, watch.MAX_AGENTS+1)))
        if host.execute("SELECT 1 FROM pragma_table_info('threads') WHERE name='attached_thread_parent_id'").fetchone():
            require(not host.execute('''SELECT 1 FROM threads WHERE attached_thread_parent_id IN
                (SELECT value FROM json_each(?)) LIMIT 1''', (json.dumps(list(nodes)),)).fetchone(),
                '存在附属对话，无法核实全部影响范围。')
    _exclusive(db, pid, task, owner, nodes)
    revision = hashlib.sha256(store._json([key, binding, owner, lead[0], row['version'], end, nodes]).encode()).hexdigest()
    return nodes, revision, end


def _log(path, key, action, state, **details):
    pid, task, aid = key
    store.apply(path, dict(action='event.record', project_id=pid, kind=_kind, source='本机 · 对话回收',
        evidence=dict(task=task, assignment=aid, action=action, state=state, **details)))


def _history(path, key):
    with jobs._transaction(path) as db:
        return [dict(r) for r in db.execute('''SELECT recorded_at AS at,json_extract(evidence,'$.action') AS action,
            json_extract(evidence,'$.state') AS state FROM events WHERE kind=? AND project_id=?
            AND json_extract(evidence,'$.task')=? AND json_extract(evidence,'$.assignment')=?
            ORDER BY id DESC LIMIT 20''', (_kind, *key))]


def _fire(server, key, token):
    if server.fileno() < 0 or not server.life.begin():
        return
    try:
        with _lock:
            pending = server.recoveries.get(key)
            if pending and pending[1]['revision'] == token:
                del server.recoveries[key]
                ws.check_binding()
                result = _execute(server, key, 'archive', pending[2])
                if result['state'] == 'blocked':
                    _log(server.db, key, 'schedule', 'blocked')
    finally:
        server.life.end()


def _execute(server, key, action, cmd):
    sent = False
    try:
        require(not server.review_only and not server.demo, '此窗口不允许回收对话。')
        pending = server.recoveries.get(key)
        if pending:
            if action == 'inspect':
                return pending[1]
            require(action == 'cancel' and cmd['revision'] == pending[1]['revision'], '请先核对并取消待办。')
            pending[0].cancel()
            del server.recoveries[key]
            _log(server.db, key, action, 'cancelled')
            return dict(state='cancelled', reason='已取消自动归档。')
        require(action != 'cancel', '未找到这次预约。')
        with jobs._transaction(server.db) as db:
            nodes, revision, end = _scope(db, server.db, key)
            prior, = db.execute('''SELECT MAX(id) FROM events WHERE kind=? AND project_id=?
                AND json_extract(evidence,'$.task')=? AND json_extract(evidence,'$.assignment')=?
                AND json_extract(evidence,'$.state')!='scheduled' ''', (_kind, *key)).fetchone()
        target = next(iter(nodes))
        archived = bool(nodes[target][-1])
        require(all(bool(v[-1]) == archived for v in nodes.values()), '归档状态不一致，请逐个核对下级。')
        exe = local_service.installed_codex()
        require(exe and _supported(exe, exe.stat().st_mtime_ns), '宿主未确认同时支持归档和恢复。')
        with closing(bridge.Channel(str(exe), ws.ROOT)) as client:
            bridge.initialize(client)
            turns = [watch.turn(client, tid, v[2], watch.millis()) for tid, v in nodes.items()]
            require(all(t and t[2] == 'finished' and t[3] <= end for t in turns),
                    '有未结束、交付后续办或无法核实的回合。')
            stamp = hashlib.sha256(store._json([server.nonce, prior, revision, turns]).encode()).hexdigest()
            view = dict(state='archived' if archived else 'available', thread=target, count=len(nodes),
                        revision=stamp, reason='含所选子对话及全部下级。归档不代表运行资源已释放。')
            if action == 'inspect':
                return view
            require(cmd['revision'] == stamp and (action == 'restore') == archived,
                    '对话或任务已变化，请重新核对。')
            for entry in server.recoveries.values():
                require(nodes.keys().isdisjoint(entry[3]), '所选对话已有预约。')
            if action == 'schedule':
                minutes = cmd['minutes']
                require(type(minutes) is int and 1 <= minutes <= 1440, '延迟须为 1 到 1440 分钟。')
                due, token = watch.iso(watch.millis()+minutes*60000), uuid4().hex
                view.update(state='scheduled', due=due, revision=token, reason='到时重新核对，服务停止即取消。')
                timer = threading.Timer(minutes*60, _fire, (server, key, token))
                timer.daemon = True
                _log(server.db, key, action, 'scheduled', due=due, threads=list(nodes))
                server.recoveries[key] = timer, view, dict(cmd), set(nodes)
                timer.start()
                return view
            # Commit intent before the host call. A lost reply must never cause an automatic resend.
            _log(server.db, key, action, 'requested', threads=list(nodes), revision=stamp)
            with jobs._transaction(server.db, write=True) as db:
                require(_scope(db, server.db, key)[1] == revision, '对话范围已变更，本次未操作。')
                sent = True
                if archived:
                    for tid, previous in nodes.items():
                        current = _scope(db, server.db, key)[0]
                        require(current.keys() == nodes.keys() and current[tid][:3] == previous[:3],
                                '对话范围变化，暂停后续恢复。')
                        if current[tid][-1]:
                            thread = client.rpc('thread/unarchive', threadId=tid, _timeout=5)['thread']
                            require(thread.get('id') == tid and thread.get('turns') == [], '恢复未得到确认。')
                else:
                    client.rpc('thread/archive', threadId=target, _timeout=5)
                after = _scope(db, server.db, key)[0]
                require(after.keys() == nodes.keys() and all(bool(v[-1]) != archived for v in after.values()),
                        '未取得完整回读。')
            state = 'available' if archived else 'archived'
            _log(server.db, key, action, state, threads=list(nodes))
            return dict(view, state=state, revision=None, reason='已回读全部归档状态。重新核对后可再次操作。')
    except _errors as error:
        if sent:
            _log(server.db, key, action, 'unknown')
            return dict(state='unknown', reason='回执不完整，请核对原对话与下级状态，未重发。')
        return dict(state='blocked', reason=str(error) if isinstance(error, store.StoreError)
                    else '未核实项目、宿主能力或回合元数据，保留原状。')


def command(server, cmd):
    action = cmd.get('action')
    key = tuple(store._text(cmd, name) for name in ('project', 'task', 'assignment'))
    fields = {'project', 'task', 'assignment', 'action'}
    if action != 'inspect':
        require(action in ('archive', 'restore', 'schedule', 'cancel') and cmd.get('confirm') is True
                and type(cmd.get('revision')) is str, '请先核对并明确确认本次操作。')
        fields.update(('revision', 'confirm'))
        if action == 'schedule':
            fields.add('minutes')
    require(set(cmd) == fields, '请核对回收范围。')
    with _lock:
        try:
            ws.check_binding()
        except SystemExit:
            return dict(state='blocked', reason='试用安装与本机记录不匹配。', history=[])
        if not hasattr(server, 'recoveries'):
            server.recoveries = {}
        return dict(_execute(server, key, action, cmd), history=_history(server.db, key))
