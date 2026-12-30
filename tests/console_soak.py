"""Operator-started 48-hour health study for a single isolated local viewer.

No Codex calls, timers registered with the OS, account data or host session reads.
Preparation pins inputs only. Sampling requires a separate explicit command.
"""
from contextlib import contextmanager
import hashlib
import json
import math
import os
from pathlib import Path
import re
import secrets
import sys
import time
from uuid import uuid4

HERE = Path(__file__).resolve().parent
DEV = HERE.parent
VERSION = 'console-health-1'
LIMIT = 54*3600
CHUNK = 120
SLOW_US = 100_000
TOPICS = ('运行总览与告警准确性', '长时间运行与异常恢复', '交接连续性与控制边界')
QUESTIONS = (
    '沿读数产生、关联与展示核对项目归属。检查同名任务、旧主控残留、跨项目混入，以及无关成功是否错误消除告警。',
    '沿队列、持久化与启动路径检查冲突和故障恢复，核对进程退出或观测停止后是否误报运行中。',
    '核对冻结后的写入权、条件审批、回执丢失恢复、接管与执行者回传竞争、超时和唯一交付。',
)
# Ordered, disjoint code-review inputs. Only known product or test files.
AUDITS = (
    ('desktop/live', 'operations.py observer.py operations.js monitor.js agent_models.py native_team.py '
     'project_links.py work_profile.py operations.css monitor_graph.js team_graph.js monitor.html '
     'tests/verify_operations.py tests/verify_operations_api.py tests/verify_operations_view.py '
     'tests/verify_context_view.py tests/verify_observer.py tests/monitor.test.cjs'),
    ('desktop/live', 'server.py local_service.py launch.py maintenance.py store.py jobs.py dispatch_queue.py '
     'oversight.py run_control.py workspaces.py restart_guard.py project_trash.py bridge.py '
     'retry_policy.py tests/verify_storage.py tests/verify_v12_upgrade.py tests/verify_run_control.py '
     'tests/verify_live.py tests/verify_portable.py'),
    ('skills/continuum/scripts', 'handoff.py dispatch.py context_hook.py context_meter.py desktop.py feedback.py '
     'usage.py workflow.py'),
)
EXTRA = ((), ('desktop/windows/Continuum.cs', 'desktop/windows/verify_desktop.py'),
         ('desktop/live/native_relay.py', 'desktop/live/dialogue_relay.py', 'desktop/live/dialogue.py',
          'desktop/live/tests/verify_native_relay.py', 'desktop/live/tests/verify_file_relay.py',
          'desktop/live/tests/verify_relay_soak.py', 'tests/test_desktop.py', 'tests/test_active_workload.py'))
# Follow the actual upstream producers, UI consumers and counterexamples for
# each review. A source file can belong to only one scope in this study.
RELATED = (
    (
        ('desktop/live',
         'app.js decision_view.js home_approvals.py native_usage.py schedule_export.py '
         'receipt_export.py resource_pool.py team_load.py resources.py wait_metrics.py '
         'tracking_state.py share_monitor.py project_inventory.py tests/verify_issue_view.py '
         'tests/verify_links.py tests/verify_native_team.py tests/verify_work_profile.py '
         'tests/ops_demo.py'),
        ('tests',
         'test_context_meter.py test_usage.py test_verify_context.py verify_context.py '
         'test_context_hook.py test_console_soak_probe.py test_console_soak_report.py '
         'console_soak_probe.py console_soak_report.py'),
    ),
    (
        ('desktop/live',
         'orchestrator.py autonomy.py adaptive.py checkpoint.py delivery.py quality.py '
         'contracts.py goals.py goal_match.py development.py local_folder.py backup_health.py '
         'backup_delta.py startup_status.py team_pacing.py team_rules.py local_release.py '
         'release_checks.py workspace_package.py portable.py project_tests.py project_memory.py '
         'template_access.py template_migration.py tests/verify_retry_policy.py '
         'tests/verify_file_tree.py tests/verify_continuity.py tests/verify_connect.py '
         'tests/verify_node.py'),
        ('desktop/windows',
         'verify_candidate.py WindowProbe.cs'),
        ('tests',
         'test_server.py test_native_retry.py test_chain_recovery.py test_package.py'),
    ),
    (
        ('tests',
         'test_desktop_precheck.py test_chain_workload.py test_desktop_chain.py '
         'test_desktop_workload.py test_feedback_only.py test_dispatch.py test_coordination.py '
         'test_hook_relay.py test_handoff.py test_takeover.py test_verify_hooks.py '
         'test_verify_threshold.py test_strict_review.py test_continuity.py test_workflow.py '
         'verify_hooks.py verify_takeover.py verify_threshold.py native_threshold.py '
         'desktop_chain_workload.py desktop_active_workload.py desktop_workload.py '
         'test_desktop_health.py'),
        ('skills/continuum/scripts',
         'app_server.py'),
        ('desktop/live',
         'server_relay.py tests/test_server_relay.py coordination.py'),
    ),
)
EXPECTED = dict(projects=3, agents=6, transfers=2, alerts=4)


def require(condition, message='invalid health record'):
    if not condition:
        raise ValueError(message)


def packed(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def content(path):
    require(path.resolve(strict=True) == path and path.is_file() and path.stat().st_nlink == 1)
    return path.read_bytes()


# Validate archived manifests against their exact inventory, never schedule retired files.
RETIRED = frozenset("app.js decision_view.js schedule_export.py project_inventory.py "
                    "autonomy.py delivery.py goals.py goal_match.py local_release.py".split())


def targets(epoch, *, archived=False):
    base, names = AUDITS[epoch]
    primary = [base+'/'+name for name in names.split()] + list(EXTRA[epoch])
    follow_up = [prefix+'/'+name for prefix,files in RELATED[epoch] for name in files.split()]
    return primary + [p for p in follow_up if archived or Path(p).name not in RETIRED]


def plan():
    scopes = []
    for epoch in range(3):
        scope = []
        for name in targets(epoch):
            raw = content(DEV/name)
            scope.append(dict(file=name, sha256=sha(raw), lines=len(raw.decode('utf8').splitlines())))
        scopes.append(scope)
    files = [e['file'] for group in scopes for e in group]
    require(len(set(files)) == len(files), 'duplicate source in review')
    return scopes


def prepare(root, job, project, handoff, write_new, encoded):
    require(handoff.pending(root)['action'] == 'clear')
    require(re.fullmatch('AC-[A-F0-9]{8}', job) and not any(root.glob(job+'*')))
    scopes = plan()
    spec = dict(job=job, project=handoff.thread_id(project), request=str(uuid4()),
                workload=VERSION, scopes=scopes, hashes=[sha(packed(s)) for s in scopes],
                interval=60, target_hours=48, slow_us=SLOW_US, expected=EXPECTED)
    profile = dict(job=job, mode='soak', workload=VERSION, request=spec['request'],
                   manifest=sha(encoded(spec)))
    write_new(root/(job+'.json'), encoded(spec))
    write_new(root/(job+'-profile.json'), encoded(profile))
    return dict(profile, hashes=spec['hashes'])


def validate_spec(spec):
    require(spec['workload'] == VERSION and spec['interval'] == 60 and spec['target_hours'] == 48
            and spec['expected'] == EXPECTED and spec['slow_us'] == SLOW_US)
    files = [[s["file"] for s in group] for group in spec["scopes"]]
    require(any(files == [targets(i, archived=older) for i in range(3)] for older in (False, True)))
    require([sha(packed(group)) for group in spec['scopes']] == spec['hashes'])


def brief(case, script):
    legacy = [s['file'] for s in case.spec['scopes'][0]] == targets(0, archived=True)
    return f"""# {case.job} · Continuum {'1.4' if legacy else '1.5'} 控制台可靠性体检

请求 {case.spec['request']}。输入清单 {case.profile['manifest']}。
持续观测同一隔离控制台 48 小时。三项目为固定样例，响应、延迟和错误是现场实测。只在本独立项目工作，不读其他记录库、对话正文或个人设置，不修改产品、Hook 和权限。新主控接管分工裁决，原生父树不变。输出单份 HTML 诊断报告及其 JSON 验收凭证，包含可复核依据、异常区间和改进建议。服务指标、宿主交接和多日验收分开判断。

在项目根用 & '{sys.executable}' -I -B -S -X utf8 '{script}' 动作 {case.job} [参数]。
仅首任在 start 后派出一个原生子 Agent，使用 gpt-6-luna 和 low，fork_turns=none。由它在唯一回合内执行 hello，回传真实线程编号供首任 attach。它随即循环 listen，收到 answer 指令后用 answer 加 reply_id 回传，直到 done。原执行者只读分钟观测并走反馈通道，禁止重派、续发、代填。主控管裁决和复算，不接管执行线程。
仅接手者按项目协议完成验票后执行 take。传入只含 ticket 字段的 JSON 对象，禁止直接传裸字符串。PowerShell 用 (@{{ticket=$ticket}} | ConvertTo-Json -Compress) | & '{sys.executable}' -I -B -S -X utf8 '{script}' take {case.job} ; exit $LASTEXITCODE，其中 $ticket 是本次已验票据，不在正文回显。第二次接手模拟已提交而回执丢失，退出 73 时只用相同输入 recover，严禁重新 take。
主控 attach、take 或 recover 成功后立刻执行 lead {case.job}，不附加代号、执行者或其他参数。每次 lead 返回 guided 或 waiting 时都立即再次执行 lead {case.job}，即便已下达要求仍要继续。只有 lead 返回 review 才开始 batch。review 只是返回值，不能作为命令。继任者须发完本代 17 条指令并收齐回传才会进入 review，首条 guided 后不能提前审查。子线程 waiting 重新调用 listen。工具会话未结束时在同一 functions.exec 内循环 while(r.session_id) r=await tools.write_stdin({{session_id:r.session_id,chars:"",yield_time_ms:300000}})，再用 functions.wait 等完整回执。禁止额外睡眠、跳过到期复查、并开定时器或补记。interrupted 或间隔超限时各方立即停写并报告。
每代开始 review 时，先核对桌面协议、工具及项目单根。按问题追踪实现、调用者、反例与测试，区分源码风险、已经复现的缺陷与未覆盖范围。不要读取清单外的项目材料。每批用单独一次脚本命令，路径、动作和编号写全，按序做实质审查，禁止并行、跳号或重复。每批结束关注宿主自然发来的信号。收到有效信号就结束本代审查，不再取下一批。审查未完的内容会计入未覆盖范围。
review 后按 epoch 与批次从 0 开始运行 batch {case.job} 代号 批号，逐段核对本代专题与真实观测，优先记录可复现的缺陷和依据。只读清单内有用代码，禁止重复回显、填充上下文、主动查用量、伪造信号。没有证据就写清未覆盖范围。用 note {case.job} 代号 接收标准输入 JSON，字段 finding、evidence、next 分别写结论、证据位置及具体建议。只记录一次，如需提前交接请先保存已核结论与未覆盖范围。禁止复制标识、用户内容和密钥。
只有本代收到真实 80% PostToolUse 信号且有实质待办，才在回传已验和 note 落盘后原样执行它返回的 if_signalled 命令，即 & '{sys.executable}' -I -B -S -X utf8 '{script}' freeze {case.job} 代号。该脚本负责冻结分工和保存本代快照。禁止直接调用 dispatch.py 冻结，禁止补建快照。仅收到 frozen 后另行执行返回的 readback 命令，核对 frozen 为真、snapshot、sha256、question、worker 和 seq 与冻结回执一致，缺失或不符立即停写。确认活动子线程与余次，按项目 AGENTS.md 的 reserve --limit 3、desktop.py request 和审批绑定协议继续。各次余次为 2、1、0。无信号且清单确已耗尽时，先 note，随后执行 incomplete {case.job} 代号，保留未达标结论，由所有角色按停止标记自然退出。禁止中断、关掉、重派或续发原执行者，禁止在正常交接后提前结束原回合。绑定和验票成功后，前任必须保留原回合，立即执行 & '{sys.executable}' -I -B -S -X utf8 '{script}' status {case.job}，每次 waiting 按 sleep_seconds 用 clock.sleep 等待后再次执行同一命令，直至同一份 delivered 或 interrupted。handoff.py status 只核对票据，不能代替交付回读。末代用 lead 完成报告并核查 status。仅首任核对原执行者的最终宿主回执。禁止替其他角色执行或重复交付。
"""


def file_of(root, job, n):
    return root/f'{job}-samples-{n//CHUNK:02d}.jsonl'


@contextmanager
def keep_awake(set_state=None):
    """Request system availability only on the live observation thread."""
    if set_state is None:
        if os.name != 'nt':
            yield False
            return
        import ctypes
        set_state = ctypes.WinDLL('kernel32').SetThreadExecutionState
        set_state.argtypes = [ctypes.c_uint32]
        set_state.restype = ctypes.c_uint32
    continuous, system = 0x80000000, 1
    previous = set_state(continuous | system)
    require(previous, 'system availability request failed')
    try:
        yield True
    finally:
        require(set_state(previous | continuous), 'system availability release failed')


def continuous(previous, wall, mono):
    if previous is None:
        return True
    elapsed, duration = wall-previous[0], mono-previous[1]
    return 55 <= elapsed <= 180 and 55 <= duration <= 180 and abs(elapsed-duration) < 10


def on_schedule(first, n, wall, mono):
    return abs(wall-first[0]-n*60) < 30 and abs(mono-first[1]-n*60) < 30


def interrupt_study(root, spec):
    """Publish one scoped cancellation. Never overwrite a concurrent stop."""
    job = spec['job']
    require(re.fullmatch('AC-[A-F0-9]{8}',job))
    require(json.loads(content(root/(job+'.json'))) == spec)
    if (root/(job+'-delivery.json')).exists():
        return
    target = root/(job+'-stop.json')
    data = packed(dict(job=job,project=spec['project'],request=spec['request'],action='stop'))
    if not target.exists():
        tmp = root/(job+'-'+uuid4().hex+'.tmp')
        with tmp.open('xb') as stream:
            stream.write(data)
        try:
            if os.name == 'nt':
                tmp.rename(target)  # Windows rename fails if the target exists.
            else:
                os.link(tmp,target)
        except FileExistsError:
            pass
        finally:
            tmp.unlink(missing_ok=True)
    require(json.loads(content(target)) == json.loads(data), 'stop identity mismatch')


def observe(root, spec):
    """Started by the operator only after the actual desktop permission check."""
    from console_soak_probe import probe
    validate_spec(spec)
    job = spec['job']
    require(plan() == spec['scopes'] and not any(root.glob(job+'-samples-*')))
    require(not (root/(job+'.md')).exists() and not (root/(job+'-stop.json')).exists())
    try:
        with keep_awake() as awake, probe() as sample:
            _observe(root, spec, sample, awake)
    except Exception:
        interrupt_study(root,spec)
        raise


def _observe(root, spec, sample, awake):
    job = spec['job']
    prior = previous = None
    anchor = time.monotonic()
    for n in range(LIMIT//60):
        if any((root/(job+suffix)).exists() for suffix in ('-stop.json','-delivery.json')):
            return
        wall, mono = time.time(), time.monotonic()
        require(mono-anchor <= LIMIT, 'observation timeout')
        require(continuous(previous,wall,mono), 'probe discontinuity before sample')
        if not n:
            first = wall, mono
        require(on_schedule(first, n, wall, mono), 'missed observation slot')
        row = dict(sample(), n=n, wall=wall, mono=mono, pid=os.getpid(),
                   request=spec['request'], previous=prior)
        if any((root/(job+suffix)).exists() for suffix in ('-stop.json','-delivery.json')):
            return
        finish = time.time(),time.monotonic()
        require(0 <= finish[0]-wall < 30 and 0 <= finish[1]-mono < 30
                and abs((finish[0]-wall)-(finish[1]-mono)) < 10, 'interrupted probe')
        previous = wall,mono
        raw = packed(row)
        dest = file_of(root, job, n)
        if n % CHUNK:
            require(dest.resolve(strict=True) == dest and dest.stat().st_nlink == 1)
        with dest.open('ab' if n % CHUNK else 'xb') as f:
            f.write(raw+b'\n')
            f.flush()
            os.fsync(f.fileno())
        prior = sha(raw)
        if not n:
            print(json.dumps(dict(action='sampling', job=job, pid=os.getpid(), ok=row['ok'], keep_awake=awake)), flush=True)
        until = max(anchor+(n+1)*60, mono+55.25)
        while time.monotonic() < until:
            if any((root/(job+suffix)).exists() for suffix in ('-stop.json','-delivery.json')):
                return
            time.sleep(min(3,max(0,until-time.monotonic())))

    if not (root/(job+'-delivery.json')).exists():
        interrupt_study(root,spec)


def samples(root, spec, end=None):
    """Read a validated prefix. A concurrent append cannot change earlier decisions."""
    result, prior = [], None
    if end is not None:
        require(type(end) is int and 0 < end <= LIMIT//60)
    for n in range(0,LIMIT//60,CHUNK):
        path = file_of(root,spec['job'],n)
        if not path.exists():
            break
        raw = content(path)
        require(len(raw) < 262144)
        lines = raw.split(b'\n')[:-1]
        require(0 < len(lines) <= CHUNK)
        for raw in lines:
            row = json.loads(raw)
            require(packed(row) == raw and row['request'] == spec['request'] and row['previous'] == prior
                    and row['n'] == len(result) and type(row['ok']) is bool and row['pid'] > 0)
            require(type(row['latency_us']) is int and row['latency_us'] >= 0
                    and isinstance(row['issues'],list) and row['ok']==(not row['issues']))
            if row['ok']:
                require(all(row[k]==v for k,v in EXPECTED.items()))
            if result:
                last = result[-1]
                require(continuous((last['wall'],last['mono']), row['wall'], row['mono'])
                        and row['pid']==result[0]['pid'], 'probe discontinuity')
                first = result[0]
                require(on_schedule((first['wall'],first['mono']), len(result), row['wall'], row['mono']),
                        'missed observation slot')
            result.append(row)
            prior = sha(raw)
            if len(result)==end:
                return result,prior
        if len(lines)<CHUNK:
            break
    require(result and end is None,'missing samples')
    return result,prior


def fresh(case):
    rows, anchor = samples(case.root,case.spec)
    require(-1 <= time.time()-rows[-1]['wall'] < 180, 'stale samples')
    return rows,anchor


def question(case, epoch, seq):
    rows, anchor = fresh(case)
    # Each new instruction pins its own evidence and asks a specific diagnostic question.
    focus = ('availability','latency','integrity','recovery')[(seq-2)%4]
    return dict(owner=case.sid,epoch=epoch,seq=seq,focus=focus,end=len(rows),anchor=anchor,
                nonce=secrets.token_hex(12))


def metrics(rows, focus):
    recent = rows[-60:]
    times = sorted(r['latency_us'] for r in recent if r['ok'])
    bad = [(r['n'],r['issues']) for r in recent if not r['ok']]
    details = dict(availability=len(recent)-len(bad),
                   latency=times[math.ceil(.95*len(times))-1] if times else None,
                   integrity=sum(any(i!='request' for i in r['issues']) for r in recent),
                   recovery=sum(not a['ok'] and b['ok'] for a,b in zip(recent,recent[1:])))
    return dict(rows=len(recent), count=len(bad), total=sum(times), focus=focus,
                value=details[focus], incidents=sha(packed(bad)))


def result(case, view, reply_id):
    i, seq, reply = view['epoch'],view['seq'],view['guidance']
    if not i:
        require(seq == 1 and reply_id=='initial' and not reply)
        rows,anchor = fresh(case)
        focus='availability'
    else:
        require(reply['reply_id']==reply_id and reply['epoch']==i)
        guide=json.loads(reply['reason'])
        require(guide['owner']==view['owner'] and guide['seq']==seq and guide['epoch']==i)
        rows,anchor=samples(case.root,case.spec,guide['end'])
        require(anchor==guide['anchor'])
        focus=guide['focus']
    return dict(worker=case.sid, owner=view['owner'], epoch=i, seq=seq, reply=reply_id,
                source=anchor, end=len(rows), **metrics(rows,focus))


def verify(case, value, run, owner, i, seq, reply):
    require(value['epoch']==i and value['seq']==seq and value['worker']==run['thread']
            and value['owner']==owner)
    if i:
        guide=json.loads(reply['reason'])
        require(reply['reply_id']==value['reply'] and reply['epoch']==guide['epoch']==i
                and guide['seq']==seq and guide['owner']==owner and guide['anchor']==value['source']
                and guide['end']==value['end'] and guide['focus']==value['focus'])
    else:
        require(seq==1 and value['reply']=='initial' and value['focus']=='availability')
    rows,anchor=samples(case.root,case.spec,value['end'])
    require(value['source']==anchor and all(value[k]==v for k,v in metrics(rows,value['focus']).items()))


def batches(spec, epoch):
    for entry in spec['scopes'][epoch]:
        for start in range(0,entry['lines'],175):
            yield entry,start


def receipt_name(case, epoch, index):
    return f'{case.job}-section-{epoch}-{index:03d}.json'


def coverage(case, epoch, owner):
    groups = list(batches(case.spec, epoch))
    paths = sorted(case.root.glob(f'{case.job}-section-{epoch}-*.json'))
    require(0 < len(paths) <= len(groups), 'empty or excessive review')
    for k, path in enumerate(paths):
        entry, start = groups[k]
        expected = dict(owner=owner, request=case.spec['request'], epoch=epoch,
                        batch=k, source=entry['sha256'], start=start)
        require(path.name == receipt_name(case, epoch, k) and content(path) == packed(expected))
    return dict(reviewed=len(paths), planned=len(groups), remaining=len(groups)-len(paths))


def batch(case, epoch, index):
    groups = list(batches(case.spec,epoch))
    require(0 <= index < len(groups))
    require(not (case.root/f'{case.job}-review-{epoch}.json').exists(), 'review closed')
    if index:
        require((case.root/receipt_name(case,epoch,index-1)).is_file(), 'missing prior section')
    entry,start=groups[index]
    raw=content(DEV/entry['file'])
    require(sha(raw)==entry['sha256'],'source changed')
    lines=raw.decode('utf8').splitlines()[start:start+175]
    case.check_active()
    section = dict(owner=case.sid, request=case.spec['request'], epoch=epoch,
                   batch=index, source=entry['sha256'], start=start)
    case.write_artifact(receipt_name(case, epoch, index), packed(section))
    print(f"{entry['file']} {start+1}-{start+len(lines)} {sha(packed(lines))}")
    print('\n'.join(lines))
    return dict(epoch=epoch,batch=index,topic=TOPICS[epoch],question=QUESTIONS[epoch],
                file=entry['file'],first=start+1,last=start+len(lines))


def note(case, epoch, fields):
    _,j,run,i = case.current(case.read())
    require(i == epoch and i < 3 and 'query' in j and run['seq']==1+i*case.rounds)
    case.retain(j,run,i)
    require(set(fields)=={'finding','evidence','next'} and all(
        isinstance(v,str) and 4<=len(v.strip())<=1000 for v in fields.values()))
    counts=coverage(case,i,case.sid)
    body=packed(dict(fields,epoch=i,topic=TOPICS[i],owner=case.sid,request=case.spec['request'],
                     coverage=counts))
    path=case.root/f'{case.job}-review-{i}.json'
    if not path.exists():
        case.write_artifact(path.name,body)
    require(content(path)==body)
    return dict(epoch=i,sha256=sha(body),coverage=counts)


def read_note(case, epoch, owner):
    raw=content(case.root/f'{case.job}-review-{epoch}.json')
    obj=json.loads(raw)
    require(obj['owner']==owner and obj['epoch']==epoch and obj['request']==case.spec['request']
            and obj['topic']==TOPICS[epoch] and packed(obj)==raw)
    require(obj['coverage']==coverage(case,epoch,owner))
    return obj


def incomplete(case, epoch):
    # A spent review with no handoff signal is an unsuccessful trial, never a pass.
    _,j,run,i = case.current(case.read())
    require(i==epoch and i<3 and 'query' in j and run['seq']==1+i*case.rounds)
    doc=read_note(case, i, case.sid)
    require(doc['coverage']['remaining']==0, 'unfinished review')
    stop=dict(job=case.job,project=case.spec['project'],request=case.spec['request'],action='stop')
    case.write_artifact(case.job+'-stop.json',packed(stop))
    return dict(action='interrupted',delivered=False,epoch=i,reason='review exhausted without handoff')


def product(case, leads, decisions):
    from console_soak_report import render
    notes=[read_note(case,i,leads[i]) for i in range(3)]
    end = json.loads(decisions[-1]['reason'])['end']
    rows,anchor=samples(case.root,case.spec,end)
    require(rows[-1]['wall']-rows[0]['wall']>=48*3600 and
            rows[-1]['mono']-rows[0]['mono']>=48*3600, 'less than 48h of observations')
    for epoch,note in enumerate(notes):
        frozen=content(case.root/f'{case.job}-frozen-{epoch}.md')
        board, = [json.loads(line) for line in frozen.splitlines() if line.startswith(b'{"owner":')]
        require(board['transfer']==sha(packed(note)), 'review changed after freeze')
    require(plan()==case.spec['scopes'], 'source changed during study')
    summary=dict(job=case.job,request=case.spec['request'],sha256=anchor)
    raw=render(rows,notes,summary)
    case.check_active()
    name=case.job+'-health.html'
    if not (case.root/name).exists():
        case.write_artifact(name,raw)
    require(content(case.root/name)==raw)
    return dict(study=VERSION,rows=len(rows),count=sum(not r['ok'] for r in rows),
                total=sum(r['latency_us'] for r in rows if r['ok']),last_sample=anchor,
                report=name,report_sha256=sha(raw),reviews=[sha(packed(n)) for n in notes])


def preflight(root, job, project, request):
    from desktop_active_workload import handoff, valid_project
    require(re.fullmatch('AC-[A-F0-9]{8}', job) and valid_project(root) and not root.is_relative_to(DEV))
    raw = content(root/(job+'.json'))
    spec = json.loads(raw)
    profile = json.loads(content(root/(job+'-profile.json')))
    require(spec['job']==profile['job']==job and spec['project']==handoff.thread_id(project)
            and profile['workload']==VERSION and profile['mode']=='soak'
            and profile['request']==spec['request']==handoff.thread_id(request)
            and profile['manifest']==sha(raw), 'different job, project or request')
    validate_spec(spec)
    require(plan()==spec['scopes'] and handoff.pending(root)['action']=='clear')
    require({p.name for p in root.glob(job+'*')}=={job+'.json',job+'-profile.json'},'prior activity detected')
    return spec


def main():
    import argparse
    sys.path.insert(0,str(HERE))
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument('action',choices=['preflight','observe'])
    parser.add_argument('job')
    parser.add_argument('--project',required=True)
    parser.add_argument('--request',required=True)
    args = parser.parse_args()
    root=Path.cwd().resolve()
    spec=preflight(root, args.job, args.project, args.request)
    if args.action=='preflight':
        print(json.dumps(dict(job=args.job,inputs='verified',started=False,host_permission='unverified')))
        return
    # Project settings cannot attest to the desktop session's effective policy.
    observe(root,spec)


if __name__=='__main__':
    main()
