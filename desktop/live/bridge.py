"""One explicitly admitted turn. Only an isolated development copy can be writable."""
import hashlib
import json
import os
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
import home_approvals

ROOT = Path(__file__).resolve().parents[2]
MODELS = oversight.CHANNELS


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
        self.deadline = time.monotonic()+600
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

    def answer(self, request_id, decision, until):
        """Write one short JSON line synchronously on the original pipe. No queued approval writer."""
        if self.write_timeout or self.process.poll() is not None:
            raise Blocked('原通道不可用，未重发答复')
        if decision not in ('accept','decline','cancel'):
            raise Blocked('不支持的答复')
        def packet(choice):
            return (json.dumps({'id':request_id,'result':{'decision':choice}})+'\n').encode('ascii')
        body=packet(decision)
        cancel=packet('cancel')
        try:
            # Normal writes are flushed before Session reads callbacks. This worker is
            # the only stdin writer. Never let a blocked write outlive the deadline.
            fd=self.process.stdin.fileno()
            os.set_blocking(fd,False)
            if os.get_blocking(fd) or len(body)>4096 or len(cancel)>4096:
                raise OSError()
            if time.monotonic()>=until:
                decision,body='cancel',cancel
            if os.write(fd,body)!=len(body):
                raise OSError()
            if decision=='accept' and time.monotonic()>=until:
                raise OSError()
            os.set_blocking(fd,True)
            return decision
        except (AttributeError,OSError,ValueError,NotImplementedError):
            # No continuation or retry, even if the OS accepted a partial write.
            self.write_timeout=True
            if self.process.poll() is None:
                self.process.kill()
            raise Blocked('未能确认在期限内送达，原通道已停止，不重发。') from None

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

    def next(self, until, session=None, *, tool_turn=None):
        try:
            msg = session.read(until) if session else self.inbox.get(timeout=max(0,until-time.monotonic()))
            while session and msg and 'method' in msg and 'id' in msg:
                if not session.offer(msg):
                    raise HostRequest('宿主需要额外权限或请求范围不明，未批准，须在宿主核对')
                msg = session.read(until)
        except queue.Empty:
            raise Blocked('等待 Codex 超时')
        if msg is None:
            raise Blocked('Codex 连接关闭')
        if 'method' in msg and 'id' in msg:
            data = msg.get('params', {})
            if (tool_turn and all(tool_turn) and msg['method'] == 'item/tool/call'
                    and (data.get('threadId'), data.get('turnId')) == tool_turn):
                return msg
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


def terminal_metadata(config, job):
    """No thread enumeration, resume, tool output or conversation loading."""
    if (not job.get('turn_id') or not job.get('thread_id') or
            job['project_id']!=config['project_id'] or not job['receipts'].get('thread')):
        raise Blocked('缺少已核实的线程或回合 ID，请在宿主核对')
    client=Channel(config['exe'])
    try:
        initialize(client)
        return terminal_turn(client, job)
    finally:
        client.close()


def terminal_turn(client, job):
    """Confirm one terminal turn using metadata only."""
    page=client.rpc('thread/turns/list',threadId=job['thread_id'],
                    sortDirection='desc',itemsView='notLoaded',limit=1)
    if len(page.get('data',[]))!=1 or page.get('nextCursor'):
        raise Blocked('没有唯一的独立回合证据，保留占位')
    turn=page['data'][0]
    if (turn.get('itemsView')!='notLoaded' or turn.get('items')!=[] or
            turn.get('id')!=job['turn_id']):
        raise Blocked('宿主回合不匹配，保留占位')
    start=job['receipts'].get('started',{}).get('host_start')
    if start is not None and turn.get('startedAt')!=start:
        raise Blocked('启动时间不匹配，保留占位')
    if (turn.get('status') not in ('completed','failed','interrupted') or
            type(turn.get('completedAt')) is not int):
        raise Blocked('宿主未确认终止，保留占位')
    return dict(host_start=turn.get('startedAt'),host_end=turn['completedAt'],
                duration_ms=turn.get('durationMs'),outcome=turn['status'])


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


def prepare(client, model,env=None, *, tools=None, instructions=None):
    check_account(client, model)
    folder=env.folder if env else ROOT
    writer=bool(env and env.writable)
    config={'model_reasoning_effort':'high','web_search':'disabled'}
    if writer:
        config['sandbox_workspace_write']=dict(exclude_tmpdir_env_var=True,exclude_slash_tmp=True,
                                                writable_roots=[str(folder)],network_access=False)
    extra = {}
    if tools:
        if writer or not instructions or not env:
            raise Blocked('对话工具只可用于有明确范围的只读工作区')
        extra.update(dynamicTools=tools, developerInstructions=instructions)
    info = client.rpc('thread/start', cwd=str(folder),
                      sandbox='workspace-write' if writer else 'read-only',
                      approvalPolicy='on-request', approvalsReviewer='user', ephemeral=False,
                      model=model, modelProvider='openai', allowProviderModelFallback=False,
                      config=config, **extra, **({'runtimeWorkspaceRoots':[str(folder)]} if env else {}))
    return info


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


def execute(db, config, cmd, gate, recheck, schema=None,env=None, *, server=None,
            creating=False, pictures=(), testing=None, checker=None):
    client = None
    approval = None
    sent = False
    def save(**fields):
        # Serialize receipt updates with admission. Only retry a rolled-back
        # SQLite write, never a host request or an actual version conflict.
        for attempt in range(3):
            try:
                with gate:
                    return jobs.update(db,cmd['request_id'],**fields)
            except store.StoreError as exc:
                code=getattr(exc.__cause__,'sqlite_errorcode',0) & 255
                if attempt==2 or code not in (sqlite3.SQLITE_BUSY,sqlite3.SQLITE_LOCKED):
                    raise
                time.sleep(.1*(attempt+1))
    try:
        save(status='starting',progress='核实现有 ChatGPT 登录和模型')
        folder=env.folder if env else ROOT
        writer=bool(env and env.writable)
        if creating and (not env or writer or server or not schema
                         or not folder.is_relative_to(workspaces.SCRATCH)
                         or folder.name!=cmd['request_id'] or not cmd['request_id'].startswith('create-')
                         or any(p.parent!=folder or p.suffix!='.png' for p in pictures)):
            raise Blocked('创作只能在本次独立的只读目录中进行。')
        if writer and (not folder.is_relative_to(workspaces.SCRATCH) or folder==ROOT or
                       cmd['model']!=env.write_model or cmd['model'] not in MODELS or folder.name!=cmd['request_id']):
            raise Blocked('开发目录或模型越界，拒绝下达')
        client = Channel(config['exe'],folder)
        initialize(client)
        proof=(workspaces.verify_write(client,env) if writer else
               dict(engine='MXC' if sys.platform=='win32' else 'native',
                    sha256=verify_sandbox(client,folder,env.probe if env else workspaces.PROBE),write_denied=True))
        save(progress='隔离检查通过，正在核实套餐',receipt=('sandbox',proof))
        extra = {}
        test_run = None
        if checker or testing:
            import project_tests
        if checker:
            if testing or not creating or not cmd['request_id'].endswith('-build'):
                raise Blocked('仅开发回合可检查待交回的文件。')
            extra = dict(tools=[checker.tool], instructions=checker.instructions)
            schema = checker.answer
        elif testing:
            if not creating or not cmd['request_id'].endswith('-test'):
                raise Blocked('仅授权的独立测试回合可以调用项目测试。')
            extra = dict(tools=[project_tests.TOOL], instructions=project_tests.INSTRUCTIONS)
        info = prepare(client,cmd['model'],env,**extra)
        th = info['thread']
        sid = th['id']
        save(thread_id=sid,progress='已建独立线程，核实沙箱权限')
        policy=env.policy() if env else dict(type='readOnly',networkAccess=False)
        actual=info['sandbox']
        if writer and not (all(Path(d)==folder for d in actual.get('writableRoots',[]))
                           and actual.get('excludeTmpdirEnvVar') and actual.get('excludeSlashTmp')):
            raise Blocked('宿主写入边界与申请不符，未发送任务')
        receipt = thread_receipt(info, folder, cmd['model'], policy['type'])
        save(progress=('宿主确认隔离开发 · ' if writer else '宿主确认只读线程 · ')+info['model']+' High',
             receipt=('thread',dict(receipt, workspace=folder.name if env else None)))
        prompt = ('本机 Continuum 管理台只读分工。只在当前项目内核实，禁止访问 .private、会话、'
                  '凭据和其他项目。不得写文件、转派、联网、外发、登录、审批或改变设置。'
                  '仅返回结论及可核对的依据，不含敏感内容。任务：\n'
                  +cmd['instruction'])
        if writer:
            prompt=('本机 Continuum 管理台隔离开发，用户授权仅在当前副本内修改本次分工指定的源码，'
                    +('另允许只读核实本次指定的外置交接文件，禁止读取交接区内其他文件。' if env.incoming else '')+
                    '不得读取主工程、同级副本、.private、任何会话或凭据。不得授权、转派、联网、登录、外发、'
                    '修改环境设置、运行 Git 写操作或启动后台任务。不得修改输入文件或留下额外文件。'
                    '只运行本地检查，结束前停止写入并交回成果。\n'+cmd['instruction'])
        if creating:
            prompt=('本机分工的一次只读创作回合。禁止写文件、联网、登录、获取权限、查看 .private、'
                    '外发、改变设置或派发其他任务。不要使用插件。'
                    + ('仅通过 check_files 提交文件，答复只给状态与摘要。\n' if checker else '只在答复中交回本轮结果。\n')
                    +cmd['instruction'])
        with gate:
            recheck()
            jobs.mark_sending(db,cmd['request_id'],sid)
            sent = True
            seq = client.send('turn/start',threadId=sid,model=cmd['model'],effort='high',
                              sandboxPolicy=policy,
                              approvalPolicy='on-request',approvalsReviewer='user',
                              input=[dict(type='text',text=prompt)]+(
                                  [dict(type='localImage',path=str(p)) for p in pictures] if creating else []),
                              **({'outputSchema':schema} if schema else {}))
        turn = None
        final = ''
        interrupted = False
        observed=0
        finished_items=set()
        received, last_progress = 0, 0.0
        def progress_deadline():
            # Only matching, forward host progress extends an opted-in turn.
            # Silence, approval callbacks and repeats cannot extend the wait.
            if env and env.continuation and not interrupted:
                client.deadline=time.monotonic()+600
        while True:
            msg = client.next(client.deadline,approval,tool_turn=(sid,turn) if testing or checker else None)
            if 'method' not in msg and msg.get('id')==seq:
                if 'error' in msg:
                    raise Blocked('宿主未确认 turn/start')
                ack=msg.get('result',{}).get('turn',{}).get('id')
                if ack and not turn:
                    save(turn_id=ack,progress='宿主已受理，等待启动回执')
                if ack and turn and ack!=turn:
                    raise Blocked('受理回合与启动通知不一致')
                continue
            p = msg.get('params',{})
            if p.get('threadId')!=sid:
                continue
            method = msg.get('method')
            if method=='turn/started':
                if turn:
                    raise Blocked('出现非预期回合')
                turn = p['turn']['id']
                progress_deadline()
                save(status='running',turn_id=turn,progress='Codex 已启动 · '+cmd['model']+' High',
                     receipt=('started',dict(host_start=p['turn'].get('startedAt'))))
                if server and cmd['project_id']==config['project_id']:
                    approval=home_approvals.Session(server,client,cmd,env,sid,turn)
            elif not turn or p.get('turnId',p.get('turn',{}).get('id'))!=turn:
                continue
            elif method=='item/tool/call':
                if checker and p.get('callId') and not p.get('namespace') and p['tool'] == checker.tool['name']:
                    recheck()
                    if len(checker.proof['attempts']) >= checker.limit and not checker.proof.get('exhausted'):
                        checker.proof.pop('call', None)
                        checker.proof.pop('sha256', None)
                        checker.proof['exhausted'] = True
                        result = dict(passed=False, remaining=0, error='自检已停止，本次未执行。请立即结束并报告。')
                    else:
                        result = checker.check(p['callId'], p.get('arguments'))
                        progress_deadline()
                    project_tests.respond(client, msg, result)
                    continue
                if (not testing or not p.get('callId') or p.get('namespace')
                        or p['tool'] != project_tests.TOOL['name'] or p.get('arguments') != {}):
                    raise Blocked('测试工具不接受命令、路径或额外参数。')
                if test_run is None:
                    save(progress='正在隔离副本运行项目自带测试')
                    with gate:
                        recheck()
                    test_run = dict(testing(), call=p['callId'], thread=sid, turn=turn)
                project_tests.respond(client, msg, test_run)
            elif method=='thread/tokenUsage/updated':
                counts = p['tokenUsage']['total']
                cached = counts['cachedInputTokens']
                inputs = counts['inputTokens']-cached
                outputs = counts['outputTokens']
                used = inputs+outputs
                usage = p['tokenUsage']
                if used+cached>observed:
                    observed=used+cached
                    progress_deadline()
                save(used=used,cached=cached,input_tokens=inputs,output_tokens=outputs,
                     context=(usage.get('last',{}).get('totalTokens'), usage.get('modelContextWindow')))
                if config['limit'] is not None and not interrupted and used>=oversight.PER_TURN:
                    client.send('turn/interrupt',threadId=sid,turnId=turn)
                    interrupted=True
                    save(progress='已请求预算中止，等待回执')
            elif creating and method=='item/agentMessage/delta' and isinstance(p.get('delta'),str):
                # Only count a matched thread/turn. Deltas are not the committed document.
                received += len(p['delta'])
                at = time.monotonic()
                if p['delta'] and at-last_progress>=5:
                    progress_deadline()
                    save(progress=f'正在接收回复 · 已收到 {received:,} 个字符')
                    last_progress=at
            elif method in ('item/started','item/completed'):
                item = p['item']
                kind = item['type']
                if kind=='agentMessage' and method=='item/completed' and item.get('phase')!='commentary':
                    text = item.get('text','')
                    # Creation returns complete UTF-8 documents, never a truncated source file.
                    final = (text if len(text)<=1024*1024 else '') if creating else text[:12000]
                if kind in ('commandExecution','reasoning','agentMessage','plan','fileSearch','fileChange'):
                    if method=='item/completed' and item.get('id') and item['id'] not in finished_items:
                        finished_items.add(item['id'])
                        progress_deadline()
                    save(progress=kind+(' · 进行中' if method=='item/started' else ' · 已完成'))
            elif method=='turn/completed':
                outcome = p['turn']['status']
                if testing and outcome == 'completed' and not test_run:
                    raise Blocked('测试回合未调用项目测试，不能视为通过。')
                if approval:
                    approval.close()
                    approval=None
                if env:
                    client.close()
                    client = None
                save(status='completed' if outcome=='completed' else 'failed',
                     progress=terminal_progress(p['turn']),result=checker.result(final) if checker else final or None,
                     receipt=('finished',dict(host_start=p['turn'].get('startedAt'),
                                              host_end=p['turn'].get('completedAt'),
                                              duration_ms=p['turn'].get('durationMs'),outcome=outcome,
                                              **({'process_closed':True} if env else {}),
                                              **({'self_check':checker.proof} if checker else {}),
                                              **({'test_run':test_run} if test_run else {}))))
                return
    except Exception as exc:
        save(status='unknown' if sent else 'failed',
             progress=str(exc) if isinstance(exc,(Blocked,store.StoreError)) else '未能核实执行状态 · '+type(exc).__name__)
        if isinstance(exc,HostRequest):
            store.apply(db,dict(action='event.record',project_id=cmd['project_id'],task_id=cmd['task_id'],
                                kind='host.request',source='Codex App Server',request_id='host:'+cmd['request_id'],
                                evidence=dict(agent=cmd['request_id'],reason=str(exc))))
    finally:
        try:
            if approval:
                approval.close()
        finally:
            if client:
                client.close()

