"""Host channel for native handoff, usage verification and isolated checks."""
import hashlib
import json
import queue
import sqlite3
import subprocess
import threading
import time
import sys
from datetime import datetime
from pathlib import Path

import jobs
import store
import oversight
import workspaces

ROOT = Path(__file__).resolve().parents[2]


def totals(db, runs, cfg=None):
    try:
        data = json.loads(db.with_name('usage.json').read_text('utf8'))
        rows=data['rows']
        if (type(rows) is not list or not rows or datetime.fromisoformat(data['checked']).tzinfo is None
                or (data['limit'] is not None and (type(data['limit']) is not int or data['limit']<0))):
            return None
        ids={r['id'] for r in rows}
        if (len(rows)!=len(ids) or (cfg and ids!={v[1] for v in cfg['threads']})
                or any(j['thread_id'] in ids for j in runs)):
            return None
        for row in rows:
            if (type(row.get('role')) is not str or type(row.get('id')) is not str or 'request_id' in row
                    or type(row.get('at')) is not str or any(type(row.get(k)) is not int or row[k]<0
                    for k in ('input','output','cached','used')) or row['input']+row['output']!=row['used']):
                return None
    except (OSError, ValueError, TypeError, KeyError, IndexError, RecursionError):
        return None
    if data['limit'] is not None and db.is_file():
        # Purging a project must never replenish a configured allowance.
        try:
            with jobs._transaction(db) as connection:
                retained = store.console_settings(connection).get('used')
            if retained:
                data['retained_used'] = retained[1]
        except (sqlite3.Error, store.StoreError):
            return None
    rows.extend(oversight.host_usage(runs))
    for key in ('used','cached','input','output'):
        values = [r.get(key) for r in data['rows']]
        data[key] = sum(values) if values and all(type(v) is int for v in values) else None
    return data


class Blocked(Exception):
    pass


class HostRequest(Blocked):
    pass


class Occupied(Blocked):
    """Only a rejected resume is known to precede the user's send."""
    def __init__(self, owner):
        self.owner = owner
        super().__init__('原对话由另一连接使用。本次消息未发出，新增分工 0 个。'
                         '可直接回到原对话继续，无需等候或新建。')


class Channel:
    def __init__(self, exe, cwd=ROOT):
        # A standalone CLI launched from the packaged desktop app lacks its Core
        # package identity. Fail closed on Windows if native isolation cannot run.
        args = [exe]
        if sys.platform == 'win32':
            args.extend(['-c', 'windows.sandbox=mxc'])
        # The server process cwd is also a workspace root on Windows. Changing only
        # command/exec or thread/start cwd would leave the main project writable.
        self.process = subprocess.Popen([*args,'app-server','--stdio'], cwd=cwd,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, encoding='utf8', creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        self.inbox = queue.Queue()
        self.serial = 0
        self.write_timeout = False
        self.subscriptions = set()
        threading.Thread(target=self.read, daemon=True).start()

    def read(self):
        try:
            for line in self.process.stdout:
                self.inbox.put(json.loads(line))
        finally:
            self.inbox.put(None)

    def close(self):
        # Only subscriptions this client acquired. Never unload another writer,
        # archive a thread or wait for the server's inactivity grace period.
        if not self.write_timeout and self.process.poll() is None:
            for sid in tuple(self.subscriptions):
                try:
                    self.rpc('thread/unsubscribe', threadId=sid, _timeout=2)
                except (Blocked, OSError, ValueError):
                    break
        self.subscriptions.clear()
        if self.write_timeout:
            self.process.kill()
            self.process.wait()
            return
        try:
            self.process.stdin.close()
            self.process.wait(5)
        except (OSError, subprocess.TimeoutExpired):
            self.process.kill()
            self.process.wait()

    def send(self, method, **params):
        self.serial += 1
        message = dict(method=method, params=params)
        if method != 'initialized':
            message['id'] = self.serial
        self.write_message(message,bounded=method in ('turn/start', 'thread/unsubscribe'))
        return self.serial

    def write_message(self, message, *, bounded=False):
        if self.write_timeout:
            raise Blocked('连接不可用')
        def write():
            self.process.stdin.write(json.dumps(message)+'\n')
            self.process.stdin.flush()
        if bounded:
            # Bound the time holding the final dispatch lock even if stdout works
            # but the app server stops draining its stdin.
            done=threading.Event()
            errors=[]
            def deliver():
                try:
                    write()
                except Exception as exc:
                    errors.append(exc)
                finally:
                    done.set()
            threading.Thread(target=deliver,daemon=True).start()
            if not done.wait(8):
                self.write_timeout=True
                raise Blocked('原通道发送超时，未确认是否送达，请核对宿主')
            if errors:
                raise errors[0]
        else:
            write()

    def next(self, until):
        try:
            msg = self.inbox.get(timeout=max(0,until-time.monotonic()))
        except queue.Empty:
            raise Blocked('等待 Codex 超时')
        if msg is None:
            raise Blocked('Codex 连接关闭')
        if 'method' in msg and 'id' in msg:
            raise HostRequest('宿主请求额外权限或交互，未批准，须在宿主核对')
        return msg

    def rpc(self, method, *, _timeout=45, **params):
        seq = self.send(method, **params)
        until = time.monotonic()+_timeout
        while True:
            msg = self.next(until)
            if msg.get('id') == seq:
                if 'error' in msg:
                    if (method == 'thread/resume' and
                            'already has an active writer' in str(msg['error'].get('message', ''))):
                        raise Occupied(params['threadId'])
                    raise Blocked(method+' 未通过，核对本机权限与套餐')
                if method in ('thread/start', 'thread/resume'):
                    self.subscriptions.add(msg['result']['thread']['id'])
                elif method == 'thread/unsubscribe':
                    self.subscriptions.discard(params['threadId'])
                return msg['result']


def initialize(client):
    client.rpc('initialize', clientInfo=dict(name='continuum_live',version='1'),
               capabilities=dict(experimentalApi=True))
    client.send('initialized')


def terminal_progress(turn):
    # Never relay raw provider messages or request details into the project log.
    status = turn['status']
    if status == 'failed' and isinstance(turn.get('error'), dict):
        code = turn['error'].get('codexErrorInfo')
        if code == 'cyberPolicy':
            return '宿主安全审核拒绝本回合，提示可能涉及网络安全风险。未自动重发。'
        if code == 'usageLimitExceeded':
            return '宿主报告已达使用上限。未自动重发。'
    return 'Codex 回执 · ' + status


def verify_sandbox(client,cwd=ROOT,relative=workspaces.PROBE):
    """Check actual file access in this server before any paid turn, without writing."""
    path = cwd / relative
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    probe = """
import hashlib, os, pathlib, sys
path=pathlib.Path(sys.argv[1])
print(hashlib.sha256(path.read_bytes()).hexdigest())
try:
    fd=os.open(path, os.O_WRONLY)
except PermissionError:
    print('WRITE_DENIED')
else:
    os.close(fd)
    sys.exit(1)
"""
    check = client.rpc('command/exec', cwd=str(cwd), timeoutMs=20000,
                       sandboxPolicy=dict(type='readOnly',networkAccess=False),
                       command=[sys.executable,'-I','-S','-B','-c',probe,relative])
    if check.get('exitCode') != 0 or check.get('stdout','').splitlines()!=[digest,'WRITE_DENIED']:
        raise Blocked('只读沙箱核查未通过，未创建任务线程')
    return digest


def check_account(client, model):
    account = client.rpc('account/read', refreshToken=False).get('account') or {}
    if account.get('type') != 'chatgpt':
        raise Blocked('未核实现有 ChatGPT 登录，未下达')
    models = client.rpc('model/list',limit=100)['data']
    if not any(model in (m['id'],m['model']) and any(
            e['reasoningEffort']=='high' for e in m['supportedReasoningEfforts']) for m in models):
        raise Blocked('套餐未返回指定模型和 High 档位，未下达')


def thread_receipt(info, folder, model, sandbox_type='readOnly'):
    """The requested selection alone is not proof of the model or permissions."""
    thread, sandbox = info['thread'], info['sandbox']
    if not (Path(thread['cwd']) == folder == Path(info['cwd'])
            and thread['modelProvider'] == 'openai' and not thread['turns']
            and thread['status']['type'] == 'idle' and info['approvalsReviewer'] == 'user'
            and sandbox['type'] == sandbox_type and not sandbox.get('networkAccess')
            and info['approvalPolicy'] == 'on-request'
            and info['model'] == model and info['reasoningEffort'] == 'high'):
        raise Blocked('工程、模型或隔离权限未匹配，未发送任务')
    return dict(model=info['model'], effort=info['reasoningEffort'], sandbox=sandbox['type'],
                provider=thread['modelProvider'], network=False, login='chatgpt', reviewer=info['approvalsReviewer'])
