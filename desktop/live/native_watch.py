"""Session-bound native topology. No messages or acceptance decisions."""
from contextlib import closing
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import sqlite3
import stat
import threading
import time
from uuid import UUID, uuid4

import sys
if __name__ == '__main__' and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import bridge
import local_service
import native_context
import native_history
import native_lineage
import oversight
import store
import workspaces as ws

MAX_AGENTS = 128
MAX_EVENTS = 512
PATH = re.compile(r'/root(?:/[a-z0-9_]+)+')
ENDINGS = {'completed': 'finished', 'interrupted': 'interrupted', 'failed': 'failed'}
LABELS = dict(observed='发现原生委派', executing='回合开始', finished='回合结束',
              interrupted='回合中断', failed='回合失败', closed='线程关闭')


def iso(ms):
    return datetime.fromtimestamp(ms/1000, timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')


def uuid(value):
    try:
        return isinstance(value, str) and str(UUID(value)) == value and UUID(value).int != 0
    except ValueError:
        return False


def root_key(raw):
    if not isinstance(raw, str):
        return None
    path = Path(raw.removeprefix('\\\\?\\'))
    if not path.is_absolute() or '..' in path.parts or '.private' in str(path).casefold():
        return None
    return store._path_key(str(path))


def project(db_path, pid):
    with closing(store._connect(db_path, readonly=True)) as db:
        db.execute('BEGIN')
        row = db.execute("SELECT root,created_at,version FROM projects WHERE id=? AND status='active'",
                         (pid,)).fetchone()
        events = store.Events(store._event(r) for r in db.execute(
            "SELECT * FROM events WHERE kind='control.global' ORDER BY id DESC LIMIT 1"))
        events.settings = store.console_settings(db)
        hold = oversight.global_hold(events)
        if not row or hold['paused'] or not root_key(row['root']):
            raise ValueError('项目不可用或已暂停。')
        return (root_key(row['root']), row['created_at'], row['version'], hold['revision'])


def state_file():
    home = Path(os.environ.get('CODEX_HOME') or Path.home()/'.codex')
    if not home.is_absolute() or home.drive.startswith('\\\\') or '..' in home.parts:
        raise ValueError('需要本机 Codex 数据目录。')
    return home/'state_5.sqlite'


def state_reader(path):
    if '.private' in str(path).casefold():
        raise ValueError()
    for p in reversed(path.parents):
        ws.safe(p, directory=True)
    ws.safe(path, limit=64*1024**3)
    if path.resolve() != path:
        raise ValueError()
    for ext in ('-wal','-shm','-journal'):
        other = path.with_name(path.name+ext)
        if os.path.lexists(other):
            info = other.lstat()
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or
                    getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                raise ValueError()
    db = sqlite3.connect(path.as_uri()+'?mode=ro', uri=True, timeout=.4)
    try:
        db.execute('PRAGMA query_only=ON')
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('BEGIN')
        return db
    except Exception:
        db.close()
        raise


def child_project(db, expected, actual, tid, parent, agent):
    """A native child can omit the project. Require a second, exact host lineage proof."""
    if actual == expected:
        return True
    if actual is not None or not uuid(expected):
        return False
    try:
        return bool(db.execute("""SELECT 1 FROM threads WHERE id=? AND json_valid(source)
            AND json_extract(source,'$.subagent.thread_spawn.parent_thread_id')=?
            AND json_extract(source,'$.subagent.thread_spawn.agent_path')=?
            AND json_extract(source,'$.subagent.thread_spawn.depth')=?
            AND json_type(source,'$.subagent.thread_spawn.depth')='integer'
            AND (SELECT COUNT(*) FROM thread_spawn_edges WHERE child_thread_id=?)=1""",
            (tid, parent, agent, agent.count('/')-1, tid)).fetchone())
    except sqlite3.Error:
        return False  # Older metadata schemas lack the independent source record.


def branches(path, owner, root, since, now):
    """Follow only proven edges, never infer a parent from a name, order or project."""
    if not uuid(owner) or not root or now < since:
        raise ValueError()
    with closing(state_reader(path)) as db:
        lead = db.execute('SELECT cwd,project_id,agent_path,archived FROM threads WHERE id=?', (owner,)).fetchone()
        if (not lead or root_key(lead[0]) != root or lead[2] not in (None, '/root') or lead[3] not in (0,1)
                or db.execute('SELECT 1 FROM thread_spawn_edges WHERE child_thread_id=?', (owner,)).fetchone()):
            raise ValueError('请在匹配此项目的原生主控对话启用。')
        if lead[3]:
            raise Archived()
        tree = {owner: ('/root', since)}
        found = []
        stack = [owner]
        truncated = False
        while stack:
            parent = stack.pop()
            prefix, start = tree[parent]
            rows = db.execute('''SELECT t.id, t.agent_path, t.created_at_ms, t.updated_at_ms, t.cwd,
                                 t.project_id, e.status, t.archived
                                 FROM thread_spawn_edges e JOIN threads t ON t.id=e.child_thread_id
                                 WHERE e.parent_thread_id=? AND t.created_at_ms>=? AND t.created_at_ms<=?
                                 ORDER BY t.created_at_ms,t.id LIMIT ?''', (parent, start, now, MAX_AGENTS+1))
            for i,(tid, agent, created, updated, cwd, project_id, edge, archived) in enumerate(rows):
                if i >= MAX_AGENTS or len(found) >= MAX_AGENTS:
                    truncated = True
                    break
                if (not uuid(tid) or tid in tree or root_key(cwd) != root
                        or type(created) is not int or type(updated) is not int
                        or edge not in ('open','closed') or archived not in (0,1)
                        or not isinstance(agent,str) or len(agent)>255 or not PATH.fullmatch(agent)
                        or agent.rpartition('/')[0] != prefix
                        or not child_project(db, lead[1], project_id, tid, parent, agent)):
                    continue
                tree[tid] = (agent,created)
                stack.append(tid)
                found.append((tid,parent,agent,created,updated,edge=='closed' or bool(archived)))
        return found, truncated


def same_project(path, prior, target, root):
    if not uuid(prior) or not uuid(target) or prior==target:
        return False
    with closing(state_reader(path)) as db:
        rows = db.execute('''SELECT cwd,project_id,agent_path FROM threads WHERE id IN (?,?)
                             AND NOT EXISTS (SELECT 1 FROM thread_spawn_edges
                                             WHERE child_thread_id=threads.id)''',(prior,target)).fetchall()
        return (len(rows)==2 and rows[0][1]==rows[1][1] and
                all(root_key(p)==root and agent in (None,'/root') for p,_,agent in rows))


def turn(client, tid, created, now):
    # No history, preview, items, resume, subscription or additional turn.
    page = client.rpc('thread/turns/list', threadId=tid, itemsView='notLoaded',
                      sortDirection='desc', limit=1, _timeout=3)
    if not page.get('data'):
        return None
    item, = page['data']
    if item.get('itemsView')!='notLoaded' or item.get('items')!=[] or not uuid(item.get('id')):
        raise ValueError()
    start, end = item.get('startedAt'), item.get('completedAt')
    status = item.get('status')
    if type(start) is not int or not created//1000 <= start <= now//1000:
        return None
    if status in ENDINGS and type(end) is int and start <= end <= now//1000:
        final = ENDINGS[status]
    elif end is None and status in ('inProgress','interrupted'):
        # An independent stdio reader can report interrupted without a terminal timestamp.
        final = 'executing' if status=='inProgress' else 'observed'
    else:
        return None
    return item['id'], max(start*1000,created), final, max(start*1000,created,(end or 0)*1000)


class Graph:
    """Keep bounded change history in memory, wholly separate from the acceptance ledger."""
    def __init__(self, owner, since, minutes):
        self.owner, self.since = owner, since
        self.expires = since + minutes*60000 if minutes else None
        self.session = uuid4().hex
        self.history = {}
        self.recent = {}
        self.truncated = False

    def sample(self, rows, turns, now, issue='', truncated=False):
        nodes = []
        visible = set()
        def node(tid, path, parent, status, at, updated):
            visible.add(tid)
            name = path.rsplit('/',1)[-1] if parent else '当前主控'
            nodes.append(dict(id=tid, thread=tid, path=path, kind='agent' if parent else 'lead',
                              roleLabel='子 Agent' if parent else '当前主控', title=name,
                              collaboration='原生实况', status=status, rounds=[], started=iso(at),
                              updated=iso(updated), model=None, sessionModel=None, requested=None,
                              parents=[dict(id=parent,kind='delegate')] if parent else []))
        def event(tid, path, status, at, ref):
            key = (tid, ref, status)
            if key in self.history:
                return
            if len(self.history) >= MAX_EVENTS:
                self.truncated = True
                return
            self.history[key] = dict(kind=LABELS[status], at=iso(at), status=status, title=path,
                                     thread=tid, roleLabel='子 Agent')
        node(self.owner,'/root',None,'observed',self.since,self.since)
        for tid,parent,path,created,updated,closed in rows:
            if parent not in visible:
                continue
            event(tid,path,'observed',created,'edge')
            status, stamp = 'observed', created
            current = turns.get(tid)
            if current:
                ref, start, status, stamp = current
                event(tid,path,'executing',start,ref)
                if status in ENDINGS.values():
                    event(tid,path,status,stamp,ref)
            if closed:
                status = 'closed'
                stamp = self.recent.setdefault(tid, now)
                event(tid,path,status,stamp,'edge')
            node(tid,path,parent,status,created,stamp)
        events = sorted((e for e in self.history.values() if e['thread'] in visible), key=lambda e:e['at'])
        self.recent = {tid:v for tid,v in self.recent.items() if tid in visible}
        return dict(id='native-live',live=True, session=self.session, title='当前对话 · 原生实况',
                    owner=self.owner,agents=[],relations=dict(nodes=nodes,events=events),expires=iso(self.expires) if self.expires else None,
                    issue=issue,truncated=truncated or self.truncated,status='observed', profileLabel='',
                    updated=max(n['updated'] for n in nodes))


def millis():
    return time.time_ns()//1_000_000


class Turns:
    """One lazy, read-only client per grant. A slow or unavailable host cannot block /observe."""
    def __init__(self):
        self.client = None
        self.cache = {}
        self.retry = 0

    def close(self):
        if self.client:
            client,self.client = self.client,None
            client.close()

    def poll(self, rows, active):
        now = time.monotonic()
        visible = {r[0] for r in rows}
        self.cache = {k:v for k,v in self.cache.items() if k in visible}
        pending = []
        for tid,_,_,created,updated,closed in rows:
            done, checked, revision = self.cache.get(tid,(None,0,None))
            if updated != revision:
                self.cache.pop(tid,None)
                checked = 0
            delay = 120 if done and done[2] in ENDINGS.values() else 1
            if not closed and (not checked or checked+delay <= now):
                pending.append((checked,tid,created,updated))
        issue = ''
        if pending and now >= self.retry:
            try:
                for _,tid,created,updated in sorted(pending)[:8]:
                    if not active():
                        break
                    if not self.client:
                        exe = local_service.installed_codex()
                        if not exe:
                            raise ValueError()
                        self.client = bridge.Channel(str(exe),ws.ROOT)
                        self.client.rpc('initialize', clientInfo=dict(name='continuum_live',version='1'),
                                        capabilities=dict(experimentalApi=True), _timeout=4)
                        self.client.send('initialized')
                    if not active():
                        break
                    entry = turn(self.client,tid,created,millis())
                    self.cache[tid] = entry,now,updated
            except (OSError, bridge.Blocked, TypeError, ValueError, KeyError, AttributeError):
                self.retry = time.monotonic()+8
                self.close()
        if self.retry > time.monotonic():
            issue = '暂时无法核对回合状态，仅依据已确认的宿主信息显示。'
        return {k:v[0] for k,v in self.cache.items() if v[0]}, issue


def cadence(rows, statuses, quiet):
    if quiet >= 300:
        return 30
    if any(not r[-1] and statuses.get(r[0], (None,None,'observed'))[2]
           not in ENDINGS.values() for r in rows):
        return 1
    return 10 if rows or quiet >= 60 else 3


class Archived(ValueError):
    pass


FAILURES = (ValueError, OSError, sqlite3.Error, TypeError, KeyError, store.StoreError,
            OverflowError, RecursionError, IndexError)


class Watch:
    def __init__(self, db, pid, owner, minutes, binding, *, saved=None, monitor=None):
        self.db,self.pid,self.binding = db,pid,binding
        self.monitor = monitor
        self.previous = native_lineage.predecessor(db,pid,owner) if monitor else None
        self.stop = threading.Event()
        self.wake = threading.Event()
        self.cursor = uuid4().hex
        self.path = state_file()
        if self.previous and not same_project(self.path,self.previous,owner,binding[0]):
            self.previous = None
        self.graph = Graph(owner, saved['since'] if saved else millis(), minutes)
        g = self.graph
        if saved:
            g.expires = saved['expires']
            g.history = {tuple(k):v for k,v in saved['events']}
            g.recent = saved['recent'].copy()
            g.truncated = saved['truncated']
        self.until = time.monotonic()+(g.expires-millis())/1000 if g.expires else float('inf')
        branches(self.path,owner,binding[0],g.since,millis())
        self.value = dict(saved['value']) if saved else g.sample([],{},millis())
        self.value.update(session=g.session, state='active', interval=3,
                          context=self.context(self.value))
        self.worker = threading.Thread(target=self.run, name='native-metadata', daemon=True)

    def context(self,view):
        return native_context.sample(self.db,self.pid,self.graph.owner,
                                     since=self.graph.since,nodes=view['relations']['nodes'])

    def snapshot(self):
        g = self.graph
        # The current context reading is transient. Keep only topology and timing.
        return dict(schema=1, project=self.pid, owner=g.owner, previous=self.previous, binding=list(self.binding),
                    since=g.since, expires=g.expires, events=list(g.history.items()),
                    recent=g.recent.copy(), truncated=g.truncated,
                    value={k:v for k,v in self.value.items() if k!='context'})

    def active(self):
        return (not self.stop.is_set() and time.monotonic()<self.until
                and (not self.graph.expires or millis()<self.graph.expires))

    def valid(self):
        if self.active() and project(self.db,self.pid)==self.binding:
            return True
        self.stop.set()
        return False

    def run(self):
        turns = Turns()
        last, changed, next_relay, due = None, time.monotonic(), 0, 0
        outcome = 'stopped'
        try:
            while self.active():
                self.wake.wait(max(0,due-time.monotonic()))
                self.wake.clear()
                if not self.valid():
                    break
                try:
                    rows,truncated = branches(self.path,self.graph.owner,self.binding[0],self.graph.since,millis())
                    now = time.monotonic()
                    # A visible idle view can request an early edge check. Keep the
                    # original schedule for turns, context and relay when unchanged.
                    if last and now < due and rows==last[0]:
                        continue
                    if self.monitor and now >= next_relay:
                        next_relay = now+5
                        target = native_lineage.successor(self.db,self.pid,self.graph.owner,self.graph.since)
                        if target and self.monitor.transfer(self,target):
                            outcome = 'transferred'
                            break
                    # A verified edge does not have to wait for a cold host RPC.
                    known = {n['id'] for n in self.value['relations']['nodes']}
                    if self.monitor and any(row[0] not in known for row in rows):
                        early = self.graph.sample(rows,last[1] if last else {},millis(),truncated=truncated)
                        self.monitor.publish(self,dict(self.value,**early,interval=1))
                    statuses,issue = turns.poll(rows,self.valid)
                    # An RPC can finish after stop, pause or a binding change.
                    if not self.valid():
                        break
                    view = self.graph.sample(rows,statuses,millis(),issue,truncated)
                    context = self.context(view)
                    signature = (rows,statuses,context.get('used'),context.get('action'))
                    if signature != last:
                        last,changed = signature,now
                    view.update(context=context,state='active',interval=cadence(rows,statuses,now-changed))
                    if view['interval'] >= 10:
                        turns.close()
                except Archived:
                    outcome = 'archived'
                    break
                except sqlite3.Error:
                    view = dict(self.value, interval=10, issue='宿主元数据暂不可用，稍后自动重试。')
                    view.pop('context',None)
                if not self.active():
                    break
                if self.monitor:
                    self.monitor.publish(self,view)
                else:
                    self.value = view
                due = time.monotonic()+view['interval']
        except FAILURES:
            pass
        finally:
            self.stop.set()
            try:
                if self.monitor:
                    self.monitor.finish(self,outcome)
            finally:
                self.value = None
                self.graph.history.clear()
                self.graph.recent.clear()
                turns.close()


class Monitor:
    """One collection per verified (local project, native lead). GETs never start work."""
    def __init__(self):
        self.lock = threading.Condition()
        self.watches = {}
        self.saved = {}
        self.used = {}
        self.history = None
        self.closing = False

    def close(self):
        with self.lock:
            self.closing = True
            for w in self.watches.values():
                w.stop.set()
                w.wake.set()
        return self

    def join(self,timeout):
        until = time.monotonic()+timeout
        for w in list(self.watches.values()):
            if w.worker.ident:
                w.worker.join(max(0,until-time.monotonic()))

    def restore(self,db):
        with self.lock:
            self.history = native_history.History(db)
            for entry in self.history.sessions():
                key = None
                try:
                    pid,owner = key = entry['project'],entry['owner']
                    binding = project(db,pid)
                    if (not uuid(owner) or tuple(entry['binding'][:2])!=binding[:2]
                            or entry['value']['owner']!=owner):
                        continue
                    self.saved[key] = entry
                    if entry['value']['state']!='active':
                        continue
                    if (tuple(entry['binding'])!=binding or entry['expires'] and millis()>=entry['expires']):
                        self.end(key,'stopped')
                        continue
                    self.begin(db,pid,owner,0,binding,entry)
                except Archived:
                    self.end(key,'archived')
                except FAILURES:
                    if key and key in self.saved:
                        self.end(key,'stopped')

    def save(self,key,entry):
        if entry!=self.saved.get(key):
            self.history.save(entry)
            self.saved[key] = entry

    def begin(self,db,pid,owner,minutes,binding,entry=None):
        key = pid,owner
        w = Watch(db,pid,owner,minutes,binding,saved=entry,monitor=self)
        self.save(key,w.snapshot())
        self.watches[key] = w
        w.worker.start()
        return w

    def wait_for_change(self,pid,cursor):
        # Reuse the authorized worker. Never wait with a DB transaction or the
        # monitor lock held. A stale cursor falls through to a fresh projection.
        with self.lock:
            w = next((w for w in self.watches.values() if w.pid==pid and w.cursor==cursor),None)
            if not w or not w.active() or w.value['interval']<=1:
                return
            end = time.monotonic()+min(4,w.value['interval'])
            def changed():
                return not w.active() or w.cursor!=cursor
            while (left:=end-time.monotonic())>0:
                w.wake.set()
                if self.lock.wait_for(changed,min(.4,left)):
                    break

    def publish(self,w,view):
        with self.lock:
            if w.active() and not self.closing and w.value!=view:
                w.value = view
                w.cursor = uuid4().hex
                self.lock.notify_all()
                self.save((w.pid,w.graph.owner),w.snapshot())

    def end(self,key,state):
        entry = self.saved[key]
        if entry['value']['state']=='active':
            self.save(key,dict(entry,value=dict(entry['value'],state=state,interval=30,issue='')))

    def finish(self,w,state):
        with self.lock:
            key = w.pid,w.graph.owner
            if self.watches.get(key) is w and not self.closing:
                self.watches.pop(key)
                self.end(key,state)

    def transfer(self,w,target):
        with self.lock:
            if (not w.active() or self.closing or w.graph.expires
                    or not same_project(w.path,w.graph.owner,target,w.binding[0])):
                return False
            key = w.pid,target
            if native_lineage.predecessor(w.db,w.pid,target)!=w.graph.owner or project(w.db,w.pid)!=w.binding:
                return False
            if key not in self.watches:
                if key in self.saved or os.path.lexists(self.history.path(*key)):
                    return False
                try:
                    self.begin(w.db,w.pid,target,0,project(w.db,w.pid))
                except FAILURES:
                    return False
            new = self.watches[key]
            new.previous = w.graph.owner
            self.save(key,dict(self.saved[key],previous=w.graph.owner))
            return True

    def linked(self,pid,value):
        previous = self.saved.get((pid,value['owner']),{}).get('previous')
        if not previous:
            return value
        rows = value['relations']
        lead,*others = rows['nodes']
        parent = dict(lead,id=previous,thread=previous,kind='previous',roleLabel='上任主控',
                      status='transferred',title='上任主控',parents=[],started='',updated='')
        current = dict(lead,parents=[dict(id=previous,kind='handoff')])
        return dict(value,relations=dict(rows,nodes=[parent,current,*others]))

    def attach(self, view, pid):
        with self.lock:
            if view.get('project')!=pid:
                return
            p = next((p for p in view['projects'] if p['id']==pid),None)
            if (not p or p.get('linked') or p.get('unavailable') or p['status']!='active'
                    or view.get('paused')):
                return
            binding = (root_key(p['root']),p['created_at'],p['version'],p.get('dispatch',{}).get('globalRevision'))
            sessions = []
            for key,entry in self.saved.items():
                if key[0]!=pid or tuple(entry['binding'][:2])!=binding[:2]:
                    continue
                w = self.watches.get(key)
                value = entry['value']
                if value['state']=='active':
                    if not w or not w.active() or w.binding!=binding:
                        continue
                    value = dict(w.value,cursor=w.cursor)
                sessions.append(self.linked(pid,value))
            if sessions:
                sessions.sort(key=lambda v:(v['state']=='active',v['updated']),reverse=True)
                p['nativeSessions'] = sessions
                if sessions[0]['state']=='active':
                    p['nativeLive'] = sessions[0]

    def command(self, db, nonce, cmd):
        with self.lock:
            if self.closing:
                raise ValueError()
            if cmd.get('action')=='stop':
                key = cmd.get('project'),cmd.get('owner')
                if not all(isinstance(v,str) for v in key):
                    raise ValueError()
                w = self.watches.get(key)
                if not w or cmd!=dict(action='stop',project=w.pid,owner=w.graph.owner,session=w.graph.session):
                    raise ValueError()
                w.stop.set()
                w.wake.set()
                self.end(key,'stopped')
                self.lock.notify_all()
                return dict(stopped=True)
            token = cmd.get('proof')
            if (cmd.keys()!={'action','proof'} or cmd['action']!='start' or not isinstance(token,str)
                    or not re.fullmatch('[0-9a-f]{48}', token)):
                raise ValueError()
            now = millis()
            self.used = {k:v for k,v in self.used.items() if v+30000>=now}
            if token in self.used:
                raise ValueError()
            folder = ws.directory(db.parent)
            proof = folder/('native-'+token+'.json')
            ws.safe(proof,limit=2048)
            import json
            entry = json.loads(ws.read(proof))
            if type(entry) is not dict:
                raise ValueError()
            mode = entry.pop('mode','start')
            if (set(entry)!={'owner','project','root','nonce','at','minutes'}
                    or mode not in ('start','follow')
                    or entry['nonce']!=nonce or type(entry['at']) is not int or not 0<=now-entry['at']<30000
                    or type(entry['minutes']) is not int or not 0<=entry['minutes']<=240
                    or not uuid(entry['owner']) or not isinstance(entry['project'],str)):
                raise ValueError()
            self.used[token] = entry['at']
            pid,owner = key = entry['project'],entry['owner']
            binding = project(db,pid)
            if binding[0]!=entry['root']:
                raise ValueError()
            if not self.history:
                self.history = native_history.History(db)
            w = self.watches.get(key)
            if w and w.active():
                if w.binding!=binding:
                    raise ValueError()
                branches(w.path,owner,binding[0],w.graph.since,millis())
                w.value = dict(w.value,context=w.context(w.value))
                w.wake.set()
            else:
                if mode=='follow' and os.path.lexists(self.history.path(*key)):
                    return dict(active=False,project=pid,owner=owner,state='stopped')
                w = self.begin(db,pid,owner,entry['minutes'],binding)
            return dict(active=True,project=pid,owner=owner,expires=w.value['expires'],context=w.value['context'])


def cli():
    import argparse
    import http.client
    import json
    import secrets
    from urllib.parse import urlencode
    import launch
    import maintenance
    import local_folder
    parser = argparse.ArgumentParser(description='本机当前主控的原生实况及上下文提醒')
    parser.add_argument('action',choices=('start','follow','stop','status'))
    parser.add_argument('--project',required=True)
    parser.add_argument('--minutes',default=0,type=int,choices=range(1,241),metavar='1..240')
    args = parser.parse_args()
    owner = os.environ.get('CODEX_THREAD_ID')
    if not uuid(owner):
        raise ValueError('请从本轮主控对话运行。')
    root = ws.external_project(Path(local_folder.folder(args.project)))
    db = ws.DATA/'live/control.db'
    with closing(store._connect(db,readonly=True)) as conn:
        row = conn.execute('SELECT id FROM projects WHERE root_key=? AND status=?',
                           (store._path_key(root),'active')).fetchone()
    if not row:
        raise ValueError('请先选择本机已启用项目。')
    pid = row['id']
    addr = '127.0.0.1:'+str(launch.PORT)
    def request(path, data=None):
        with closing(http.client.HTTPConnection('127.0.0.1',launch.PORT,timeout=8)) as c:
            if data is None:
                c.request('GET',path)
            else:
                c.request('POST',path,json.dumps(data),{'Origin':'http://'+addr,'Content-Type':'application/json',
                          'X-Continuum':info['nonce'],'X-Continuum-Workspace':info['workspace']})
            r = c.getresponse()
            if r.status!=200:
                raise ValueError('请核对服务、项目和当前授权。')
            return json.loads(r.read(16*1024*1024))
    if args.action in ('follow','start') and launch.probe()=='free':
        import contextlib
        branches(state_file(),owner,project(db,pid)[0],millis(),millis())
        with contextlib.redirect_stdout(sys.stderr):
            launch.start_background()
    if request('/api/identity')!=maintenance.identity():
        raise ValueError('工作区不匹配。')
    info = request('/api/observe?'+urlencode(dict(project=pid,agents=1)))
    if (info.get('project')!=pid or info.get('readonly') or info.get('workspace')!=maintenance.identity()['workspace']
            or Path(info['ledger'])!=db):
        raise ValueError()
    p = next(p for p in info['projects'] if p['id']==pid and not p.get('linked'))
    live = next((s for s in p.get('nativeSessions',[]) if s['owner']==owner and s['state']=='active'),None)
    if args.action=='status':
        return dict(active=bool(live and live['owner']==owner),project=pid,
                    expires=live['expires'] if live else None,context=live.get('context') if live else None)
    if args.action=='stop':
        if not live or live['owner']!=owner:
            raise ValueError()
        return request('/api/native-live',dict(action='stop',project=pid,owner=owner,session=live['session']))
    token = secrets.token_hex(24)
    path = ws.directory(db.parent)/('native-'+token+'.json')
    with path.open('x', encoding='utf8') as f:
        json.dump(dict(owner=owner,project=pid,root=store._path_key(root),nonce=info['nonce'],
                       at=millis(),minutes=args.minutes,mode=args.action),f)
    try:
        result = request('/api/native-live',dict(action='start',proof=token))
    finally:
        path.unlink(missing_ok=True)
    result['url'] = 'http://'+addr+'/#run?'+urlencode(dict(p=pid,tab='team',live=1,owner=owner))
    return result


if __name__=='__main__':
    import http.client
    import json
    try:
        print(json.dumps(cli(),ensure_ascii=False))
    except (OSError,ValueError,KeyError,TypeError,StopIteration,store.StoreError,sqlite3.Error,http.client.HTTPException):
        raise SystemExit('未能核实原生实况。请核对当前主控、项目、服务和授权状态。')
