"""Route one live approval callback to the local operator, never to an automatic reviewer."""
import hashlib
import json
import queue
import re
import secrets
import sqlite3
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import jobs
import oversight
import store
import workspaces as ws

COMMAND = 'item/commandExecution/requestApproval'
FILES = 'item/fileChange/requestApproval'
TTL = 180
_WAKE = object()
_PROMPT = Path(__file__).resolve().with_name('operator_prompt.py')


def readable(s):
    # No hidden controls, terminal escapes, oversized commands or obvious credentials in the view.
    return (isinstance(s, str) and 0 < len(s) <= 8180 and s.strip() and
            not re.search(r'[\x00-\x08\x0b-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]|'
                          r'\.private|\.codex[/\\]|(?:password|api[_-]?key|access[_-]?token)\s*[:=]|'
                          r'-----BEGIN |bearer\s+\S+|(?:^|\s)sk-[a-zA-Z0-9_-]{15,}', s, re.I))


def local(path, root):
    if not readable(path):
        return None
    p = Path(path)
    if not p.is_absolute():
        p = root / p
    if '..' in p.parts or not p.is_relative_to(root):
        return None
    if any(':' in part or part.endswith((' ', '.')) for part in p.relative_to(root).parts):
        return None
    try:
        ws.directory(root)
        # No links, junctions or implicit network shares.
        parent = root
        for part in p.relative_to(root).parts:
            parent /= part
            if parent.exists() or parent.is_symlink():
                ws.safe(parent, directory=parent.is_dir())
        if p.resolve() != p:
            return None
    except (store.StoreError, ValueError, RuntimeError, OSError):
        return None
    return p


def describe(method, p, root, changes, targets):
    """A turn/session grant, network request or unseen patch cannot be reduced to a one-shot decision."""
    if method == COMMAND:
        choices = p.get('availableDecisions')
        if choices is not None and (type(choices) is not list or 'decline' not in choices or 'accept' not in choices):
            return None
        if p.get('kind', 'command') not in ('command', 'humanCommand') or any(p.get(k) is not None
                for k in ('networkApprovalContext', 'additionalPermissions', 'proposedNetworkPolicyAmendments',
                          'environmentId')):
            return None
        cwd = local(p.get('cwd'), root)
        if not cwd or not cwd.is_dir() or not readable(p.get('command')):
            return None
        return dict(kind='command', cwd=str(cwd), command=p['command'])
    if method != FILES or p.get('grantRoot') is not None or not targets or not changes:
        return None
    paths = []
    for name, action in changes:
        path = local(name, root)
        if not path or path not in targets or action not in ('add', 'update'):
            return None
        paths.append(dict(path=str(path.relative_to(root)), action=action))
    return dict(kind='file', cwd=str(root), files=paths)


def audit(server, job, kind, **value):
    return store.apply(server.db, dict(action='event.record', project_id=job['project_id'],
        task_id=job['task_id'], source='Codex App Server · 单次请求', kind=kind,
        evidence=dict(agent=job['request_id'], **value)))['event']['id']


def recover(server):
    # No callback can survive loss of its original stdio channel.
    with server.gate:
        if not server.db.is_file():
            return
        events = store.snapshot(server.db)['events']
        for row in oversight.requests(events):
            if row['kind']=='host.prompt' and not row['reply']:
                audit(server, dict(row,request_id=row['evidence']['agent']), 'host.reply',
                      ref=row['id'],decision='unverified',reason='原通道已关闭，未核实送达，不重发。')


def entry(server, cmd, session=None):
    ref = cmd.get('ref')
    item = server.callbacks.get(ref) if type(ref) is int else None
    oversight.require(item and (session is None or item['session'] is session) and
                      not item.get('decision') and item['until'] > time.monotonic(),
                      '请求已过期、已答复或宿主已结束，请刷新。','conflict')
    current = item['session']
    oversight.require(cmd.get('project_id') == current.job['project_id'] == server.access.get('project_id')
                      and cmd.get('task_id') == current.job['task_id'] and cmd.get('agent') == current.job['request_id']
                      and cmd.get('digest') == item['digest'], '审批范围已变化，请重新核对。','conflict')
    return item


def ask_operator(item, can_accept):
    """Only this child can return a choice. No command, path or answer in HTTP, argv or files."""
    if sys.platform!='win32' or _PROMPT.is_symlink() or _PROMPT.resolve()!=_PROMPT:
        raise OSError('无法使用本机确认框')
    job=item['session'].job
    payload=json.dumps(dict(project=job['project_id'],task=job['task_id'],ref=item['ref'],
        digest=item['digest'],details=item['details'],until=item['until'],can_accept=can_accept),
        ensure_ascii=False).encode('utf-8')+b'\n'
    if len(payload)>65536 or item['cancel'].is_set() or time.monotonic()>=item['until']:
        raise ValueError()
    with subprocess.Popen([sys.executable,'-I','-S','-B',str(_PROMPT)],
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
            cwd=_PROMPT.parent,creationflags=subprocess.CREATE_NO_WINDOW) as child:
        try:
            child.stdin.write(payload)
            child.stdin.flush()
            while child.poll() is None:
                if time.monotonic()>=item['until'] or item['cancel'].wait(0.15):
                    return None
            if child.returncode:
                raise OSError('本机确认不可用')
            reply=json.loads(child.stdout.read(512))
            if (type(reply) is not dict or reply.get('digest')!=item['digest']
                    or reply.get('ref')!=item['ref'] or reply.get('decision') not in (None,'accept','decline')
                    or (not can_accept and reply.get('decision')=='accept')):
                raise ValueError()
            return reply.get('decision')
        finally:
            child.stdin.close()
            if child.poll() is None:
                try:
                    child.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    child.terminate()


def collect(server, cmd, item, can_accept):
    current=item['session']
    try:
        decision=ask_operator(item,can_accept)
        if decision is None:
            return
        with server.gate:
            # A reaction in a stale dialog can never be attached to a different request.
            oversight.require(entry(server,cmd,current) is item,'原请求已结束。','conflict')
            current.validate(accept=decision=='accept')
            oversight.require(item['until']>time.monotonic(),'请求已过期。','conflict')
            audit(server,current.job,'host.choice',ref=item['ref'],decision=decision,
                  reason='已收到本机确认框的单次选择，尚待原通道发送。')
            item['decision']=decision
            current.client.inbox.put(_WAKE)
    except (OSError, ValueError, sqlite3.Error, subprocess.SubprocessError, RuntimeError):
        # Never downgrade to a browser answer or retry an unconfirmed action.
        with server.gate:
            item['notice']='未确认答复，请核对本机确认框、暂停状态或请求期限。'
    finally:
        with server.gate:
            item['presenting']=False


def control(server, cmd):
    """HTTP can only request presentation, never supply either answer."""
    with server.gate:
        fields={'action','project_id','task_id','agent','ref','digest'}
        oversight.require(set(cmd)==fields and cmd.get('action')=='present',
                          '只能打开本机确认框，网页接口不接收权限决定。','invalid')
        item=entry(server,cmd)
        oversight.require(not any(v['presenting'] for v in server.callbacks.values()),
                          '请先处理已打开的本机确认框。','conflict')
        current=item['session']
        current.validate()
        try:
            current.validate(accept=True)
            can_accept=True
        except store.StoreError:
            can_accept=False
        item['presenting']=True
        item['notice']=''
        try:
            threading.Thread(target=collect,args=(server,cmd,item,can_accept),daemon=True).start()
        except RuntimeError:
            item['presenting']=False
            raise store.StoreError('blocked','本机确认框未启动，未批准。')
        return dict(ref=item['ref'],status='presenting')


def status(server):
    return [dict(ref=ref, status='sending' if v.get('decision') else
                 'presenting' if v['presenting'] else 'waiting',notice=v['notice'],
                 remaining=max(0,int(v['until']-time.monotonic()))) for ref,v in server.callbacks.items()]


class Session:
    """The execution thread is the sole writer to its Codex process, even during approval."""
    def __init__(self, server, client, job, env, thread, turn):
        self.server, self.client, self.job = server, client, job
        self.thread, self.turn = thread, turn
        self.folder = env.folder if env else ws.ROOT
        self.writer = bool(env and env.writable)
        self.patches = {}
        self.seen = set()
        self.pending = {}
        self.delivered = {}

    def validate(self, accept=False):
        import orchestrator
        s = self.server
        pid, tid, rid = (self.job[k] for k in ('project_id','task_id','request_id'))
        oversight.require(s.access.get('project_id')==pid and Path(s.access['root'])==ws.ROOT
                          and s.db.resolve()==ws.ROOT/'records/live/control.db'
                          and self.client.process.poll() is None, '原宿主通道不再可用。')
        with jobs._transaction(s.db) as c:
            row = store._require(c, 'jobs', request_id=rid)
            oversight.require((row['project_id'],row['task_id'],row['thread_id'],row['turn_id'],row['status'])
                              == (pid,tid,self.thread,self.turn,'running'), '原回合不在执行中。','conflict')
            task = store._require(c,'tasks',project_id=pid,id=tid)
            project = store._require(c,'projects',id=pid)
            oversight.require(Path(project['root'])==ws.ROOT and task['status'] in ('running','paused','blocked'),
                              '原项目或任务已经变化。')
            data = orchestrator.data_in(c)
            f = orchestrator.owner(data,pid,tid)
            if accept:
                oversight.require(task['status']=='running' and project['status']=='active' and
                                  not oversight.global_hold(data['events'])['paused'] and
                                  not oversight.model_hold(data['events'],pid,tid,row['model'])['paused'],
                                  '当前已暂停，仅允许拒绝。')
                oversight.require(f or not rid.startswith('wf-'),'协作授权已结束，仅允许拒绝。')
            if f:
                keys=[key for key,node in f['nodes'].items() if node['task_id']==tid and
                      node['jobs'] and node['jobs'][-1]==rid]
                oversight.require(len(keys)==1,'分工已经变化。')
                if accept:
                    # restart is a display field. Test the execution permit and the live phase directly.
                    oversight.require(f['id'] in s.permits and not f['paused'] and
                                      keys[0] in orchestrator.phase_keys(f),
                                      '协作已暂停或已失去当前阶段的许可。')
                    if 'development' in f:
                        import development
                        development.authorized(s,f,data)
                if accept and f['task_id']!=tid:
                    parent=store._require(c,'tasks',project_id=pid,id=f['task_id'])
                    oversight.require(parent['status']=='running' and not
                                      oversight.model_hold(data['events'],pid,f['task_id'],row['model'])['paused'],
                                      '主任务已暂停，仅允许拒绝。')
                if self.writer:
                    oversight.require(keys[0] in f['branches'] and self.folder==ws.location(f['id'],rid),
                                      '当前工作副本不符。')
                    return {self.folder / name for name in f['development']['targets'][keys[0]]}
            oversight.require(not self.writer, '当前无有效开发范围。')
        return set()

    def remember(self, method, params):
        if type(params) is not dict or params.get('threadId') != self.thread:
            return
        if method == 'serverRequest/resolved':
            rid = params.get('requestId')
            with self.server.gate:
                if rid in self.pending:
                    self.finish(rid, 'withdrawn','宿主已收回请求，未由本页答复。')
                elif rid in self.delivered:
                    audit(self.server,self.job,'host.resolved',ref=self.delivered.pop(rid),
                          reason='已收到宿主结束该请求的通知，执行结果另核。')
            return
        if params.get('turnId')!=self.turn:
            return
        item=params.get('item')
        if type(item) is not dict:
            return
        if method=='item/started' and item.get('type')=='fileChange' and self.writer:
            # Keep only the paths from the corresponding file-change item, never the diff.
            self.patches[item['id']] = [(v.get('path'),None if v['kind'].get('move_path') else
                                         v['kind'].get('type')) for v in item['changes']]
        if method=='item/completed':
            self.patches.pop(item.get('id'),None)
            with self.server.gate:
                for rid, v in list(self.pending.items()):
                    if v['item']==item.get('id'):
                        self.finish(rid,'withdrawn','操作已经结束，未发送新的答复。')

    def offer(self, msg):
        method, rid, p = msg['method'],msg['id'],msg.get('params',{})
        if (method not in (COMMAND,FILES) or type(p) is not dict or type(rid) not in (str,int) or rid in self.seen
                or p.get('threadId')!=self.thread or p.get('turnId')!=self.turn or not p.get('itemId')
                or type(p['itemId']) is not str or not all(readable(self.job[k]) for k in ('project_id','task_id'))
                or len(self.pending)>=8):
            return False
        with self.server.gate:
            root = self.folder
            targets = self.validate()
            changes = self.patches.get(p['itemId'])
            details = describe(method, p, root, changes, targets)
            if not details:
                return False
            nonce = secrets.token_hex(16)
            digest = hashlib.sha256(json.dumps([nonce,self.thread,self.turn,rid,p['itemId'],
                p.get('approvalId'),details],ensure_ascii=False,sort_keys=True).encode('utf8')).hexdigest()
            remaining = min(TTL,self.client.deadline-time.monotonic()-5)
            if remaining<=0:
                return False
            until = time.monotonic()+remaining
            expires = datetime.fromtimestamp(time.time()+remaining,timezone.utc).isoformat()
            category = '执行命令' if method==COMMAND else '修改文件'
            ref = audit(self.server,self.job,'host.prompt',category=details['kind'],digest=digest,
                        expires=expires,reason='请求'+category+'，仅本人可逐条答复。')
            record=dict(ref=ref,session=self,digest=digest,until=until,expires=expires,
                        cancel=threading.Event(),presenting=False,notice='',
                        details=details,decision=None,item=p['itemId'])
            self.seen.add(rid)
            self.pending[rid] = self.server.callbacks[ref] = record
            return True

    def finish(self, rid, decision, reason):
        v = self.pending.pop(rid)
        v['cancel'].set()
        self.server.callbacks.pop(v['ref'],None)
        audit(self.server,self.job,'host.reply',ref=v['ref'],decision=decision,reason=reason)

    def close(self):
        with self.server.gate:
            for rid in list(self.pending):
                self.finish(rid,'unverified','原回合或通道已结束，未能确认答复，不会自动重发。')
            self.patches.clear()

    def flush(self):
        with self.server.gate:
            for rid, v in list(self.pending.items()):
                expired = v['until'] <= time.monotonic()
                decision = v['decision']
                if not expired and not decision:
                    continue
                if not expired:
                    try:
                        targets = self.validate(accept=decision=='accept')
                        files = v['details'].get('files',[])
                        if any(local(x['path'],self.folder) not in targets for x in files):
                            raise store.StoreError('conflict','目标路径已变化')
                        if v['details']['kind']=='command':
                            cwd=local(v['details']['cwd'],self.folder)
                            if not cwd or not cwd.is_dir():
                                raise store.StoreError('conflict','工作路径已变化')
                    except store.StoreError:
                        decision = 'cancel'
                if v['until'] <= time.monotonic():
                    expired = True
                    decision = 'cancel'
                # Timeout cancels this request. It never becomes an approval or a user refusal.
                sent=self.client.answer(rid,decision,v['until'])
                if sent=='cancel' and sent!=decision:
                    expired=True
                decision=sent
                self.delivered[rid] = v['ref']
                if expired:
                    self.finish(rid,'expired','已超时，发送取消，未批准。')
                elif decision=='cancel':
                    self.finish(rid,'withdrawn','原范围已变化，发送取消，未批准。')
                else:
                    accepted = decision=='accept'
                    self.finish(rid,'sent_accept' if accepted else 'sent_decline',
                                '已发送'+('仅本次同意' if accepted else '拒绝')+'，实际执行看宿主回执。')

    def read(self, until):
        while True:
            limit=min([until,*[item['until'] for item in self.pending.values()]])
            if time.monotonic()>=until:
                return None
            if limit<=time.monotonic() and self.pending:
                self.flush()
                continue
            try:
                msg=self.client.inbox.get(timeout=max(0,limit-time.monotonic()))
            except queue.Empty:
                if time.monotonic()>=until:
                    return None
                self.flush()
                continue
            if msg is _WAKE:
                self.flush()
                continue
            if msg and 'method' in msg and 'id' not in msg:
                self.remember(msg['method'],msg.get('params',{}))
            return msg
