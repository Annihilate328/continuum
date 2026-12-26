"""Opt-in native checks. Keep desktop creation requests separate from App Server tickets."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import sys
from types import SimpleNamespace

import agent_models
import bridge
from creation_contract import stamp
import dialogue
from dialogue_relay import current_turn, handoff
import desktop
import local_folder
import local_service
import native_team
from oversight import global_hold, require, requests
import store
import workspaces as ws


def policy(db, pid):
    events = dialogue.connection_events(db, pid)
    return agent_models.selection(events, pid, agent_models.CONTEXT), global_hold(events)


def project_id(root, request):
    require(root == Path.cwd().resolve(), '请在实际项目根目录办理交接。')
    result = desktop.resolve_project(root, request)
    require(result['action'] == 'desktop_ready', '未确认唯一的本机桌面项目。')
    return result['projectId']


def host(root, request):
    server = native_team._server.get()
    if server is not None:
        require(server.root == root and 'projects' not in request, '请核对受控项目和根目录。')
        return dict(server_project=server.identity()[1])
    return dict(desktop=project_id(root, request))


def measure(root, owner, threshold, signal=None):
    if signal is not None:
        # A Hook-only grant never opens a transcript or polls the host.
        turn = store._text(signal, 'turn')
        with closing(handoff.ledger(root, readonly=True)) as db:
            reading = handoff.hook_measurement(db, root, owner, threshold, signal.get('code'), turn)
        return dict(reading, action='handoff', turn=turn)
    exe = local_service.installed_codex()
    if not exe:
        return dict(action='unavailable', detail='host')
    session = SimpleNamespace(owner=owner, root=root, server=SimpleNamespace(creation_exe=exe))
    turn = current_turn(session)
    return dict(handoff.check(owner, threshold, audit=True, turn=turn), turn=turn, trigger='stage')


def read_stage(root, owner, threshold, signal):
    try:
        return measure(root, owner, threshold, signal)
    except (bridge.Blocked, OSError, ValueError, KeyError, TypeError, AttributeError, sqlite3.Error, TimeoutError):
        return dict(action='unavailable', detail='hook' if signal is not None else 'turn')


def log_reading(db, scope, reading):
    prior = db.execute("SELECT evidence FROM events WHERE project_id=? AND task_id=? AND kind='dialogue.context' "
                       "ORDER BY id DESC LIMIT 1", (scope['project_id'], scope['task_id'])).fetchone()
    if prior and json.loads(prior[0]) == reading:
        return False
    store.apply_in(db, dict(scope, action='event.record', kind='dialogue.context', evidence=reading))
    return True


def append(db, scope, kind, evidence):
    return store.apply_in(db, dict(scope, action='event.record', kind='native.' + kind,
                                   evidence=evidence), relay=True)['event']


def snapshot(db, scope):
    """All business changes matter, including an assignment that did not increment task.version."""
    pid, tid = scope['project_id'], scope['task_id']
    task = store._task(db, store._require(db, 'tasks', project_id=pid, id=tid))
    history = [store._event(r) for r in db.execute(
        "SELECT * FROM events WHERE project_id=? AND task_id=? AND kind NOT LIKE 'native.%' "
        "AND kind!='dialogue.context' ORDER BY id", (pid, tid))]
    return task, history, stamp([task, history])


def safe_point(db, scope, request, task, history):
    if task['status'] != 'running':
        return 'stopped'
    if not request:
        return 'checkpoint'
    if not isinstance(request.get('pending'), str) or not request['pending'].strip() or request.get('can_finish') is not False:
        return 'finish'
    if request.get('stopped') is not True:
        return 'inflight'
    if any(a['status'] in ('issued', 'active', 'returned') for a in task['assignments']):
        return 'inflight'
    if type(request.get('expected_version')) is not int or request['expected_version'] != task['version']:
        return 'changed'
    if any(not e['reply'] for e in requests(history)):
        return 'approval'
    from oversight import validate_closure
    try:
        validate_closure(db, dict(scope, status='cancelled'))
    except store.StoreError:
        return 'inflight'
    return None


def freeze(db, scope, root, request, reading, prefs, hold, digest, grant, previous, limit):
    # The same controller can own unrelated tasks. Only the original task may
    # spend a prior grant, even if another task reuses its project and path.
    expected = previous['ticket_hash'] if previous else None
    require(grant.get('parent_hash') == expected, '请核对上次接管的原任务和票据。')
    require(grant['sha256'] == request.get('sha256') and grant['remaining'] == limit - 1,
            '原记录摘要或授权次数不符。')
    require(all(grant.get(key) == reading[key] for key in ('used','window','threshold','observed_at','trigger')),
            '登记时用量信号已变化。')
    data = dict(owner=grant['source'], ticket_hash=ws.digest(grant['ticket'].encode()),
                checkpoint=grant['checkpoint'], sha256=grant['sha256'], remaining=grant['remaining'],
                **host(root, request), revision=prefs['revision'], hold=hold['revision'],
                project=scope['project_id'], task=scope['task_id'], snapshot=digest,
                version=request['expected_version'], pending=store._text(request, 'pending'),
                threshold=reading['threshold'], used=reading['used'], window=reading['window'],
                turn=reading['turn'], trigger=reading['trigger'], observed_at=reading['observed_at'])
    append(db, scope, 'frozen', data)
    # handoff.reserve still holds its own transaction. A crash from here on always
    # leaves a stopped task, never two active controllers.
    db.commit()


def creation_request(root, desktop_id, tid, grant):
    ticket = grant['ticket']
    program = Path(dialogue.__file__).resolve()
    skill = ws.ROOT / 'skills/continuum/SKILL.md'
    guide = skill if skill.is_file() else ws.ROOT / 'README.md'
    left = grant['remaining']
    onward = (f'本链剩余最多 {left} 次。须重新核实授权和本轮阈值，按原生协议使用同一任务和记录，'
              f'只能以 limit={left} 或更少次数申请下一次交接。' if left else '不得再建聊。')
    prompt = (f'本机原生任务接手。使用同源指引 "{guide}"。'
              f"先核对工作目录 {root} 和本机项目 {desktop_id}。"
              f"用 \"{sys.executable}\" -I -B -S \"{Path(handoff.__file__).resolve()}\" accept "
              f"--root \"{root}\" --ticket {ticket} --wait 60。"
              f"仅当 accepted 回执来源 {grant['source']}、目标为自己、票据相同、摘要 {grant['sha256']} 时，"
              f"在项目根运行同一解释器 -I -B -X utf8 \"{program}\" --project \"{root}\" --record --task {tid}，"
              "标准输入 JSON 带 action=relay.accept、ticket 和 list_projects 返回的 projects。"
              "首次验票输出丢失仅用 status 核对。仅当原账本接管回执为 accepted 时才能读取任务记录和原件。"
              "按原要求核对授权、变更、决定、预算、分工与独立验收，继续同一任务并在此交付。"
              f"{onward}不能继承原执行树、重复不明操作或扩大权限。异常保持停写。")
    return dict(target=dict(type='project', projectId=desktop_id, environment=dict(type='local')),
                title='接手原任务 · ' + ticket[:8], prompt=prompt)


def check(root, tid, opt, request=None):
    root = Path(local_folder.folder(root))
    owner = handoff.thread_id(native_team.actor()[0])
    server = native_team._server.get()
    signal = request.get('hook') if request else None
    limit = request.get('limit', 1) if request else 1
    require(type(limit) is int and 1 <= limit <= 3, '请按当次授权指定交接次数，范围为 1 到 3。')
    if server is not None:
        require(limit == 1 and tid and signal and server.root == root and signal.get('turn') == server.turn,
                '受控交接只接受当前回合的用量信号。')
    if request and 'hook' in request:
        require(isinstance(signal, dict) and set(signal) == {'turn','code'}, '请核对宿主信号。')
    if not dialogue.ledger_exists():
        return dict(reason='unregistered')
    with closing(store._connect(dialogue.DB, readonly=True)) as db:
        db.execute('BEGIN')
        p = dialogue.local_project(db, root) if store._schema(db) else None
        if not p:
            return dict(reason='unregistered')
        pid = p['id']
        if tid:
            dialogue.native_record(db, pid, tid, owner)
        prefs, hold = policy(db, pid)
        if hold['paused'] or p['status'] != 'active':
            return dict(reason='policy')
        if tid and store._require(db, 'tasks', project_id=pid, id=tid)['status'] != 'running':
            return dict(reason='stopped')
    cfg = prefs['context']
    config = agent_models.context_grant(cfg, opt.handoff_once, opt.confirmed)
    if not config:
        return dict(reason='off', mode='off')
    at = config['at']
    reading = read_stage(root, owner, at, signal)
    note = dict(reading, owner=owner, mode=cfg['mode'], permitted=config['permitted'],
                reason=agent_models.context_reason(config, reading))
    if not tid:
        if note['reason'] == 'ready':
            note['reason'] = 'checkpoint'
        return note
    scope = dict(project_id=pid, task_id=tid, source=native_team.SOURCE)
    with closing(store._connect(dialogue.DB)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        dialogue.native_record(db, pid, tid, owner)
        current, now = policy(db, pid)
        if current != prefs or now != hold or dialogue.local_project(db, root)['status'] != 'active' or now['paused']:
            note['reason'] = 'policy'
        state = native_team.relay_state(db, pid, tid)
        if state:
            left = state.get('remaining', 0) if state['stage'] == 'accepted' else 0
            require(type(left) is int and 0 <= left <= 2, '请核实交接剩余额度。')
            note['remaining'] = left
            limit = min(limit, left)
            if not limit:
                note['reason'] = 'limit'
        if note['reason'] == 'ready':
            task, history, digest = snapshot(db, scope)
            note['reason'] = safe_point(db, scope, request, task, history) or 'ready'
        if note['reason'] != 'ready':
            return dict(note, repeated=not log_reading(db, scope, note))
        channel = host(root, request)
        name = store._text(request, 'checkpoint')
        name, fingerprint = handoff.fingerprint(root, name)
        require(fingerprint == request.get('sha256'), '请核对任务记录摘要。')
        if state:
            require(channel == dict(desktop=state.get('desktop')) and state['checkpoint'] == name
                    and state['threshold'] == at, '请沿用接管时的桌面项目、任务记录和阈值。')
        if signal is None:
            latest = read_stage(root, owner, at, None)
            if (latest.get('action') != 'handoff' or latest.get('turn') != reading['turn']
                    or latest.get('window') != reading['window']
                    or latest.get('since_compaction') != reading.get('since_compaction')
                    or handoff.timestamp(latest['observed_at']) < handoff.timestamp(reading['observed_at'])):
                note = dict(latest, owner=owner, mode=cfg['mode'], reason='changed', permitted=True)
                log_reading(db, scope, note)
                return note
            reading = latest
            note.update(latest)
        if server is not None:
            server.check_reading(reading)
        log_reading(db, scope, dict(note, reason='frozen', remaining=limit - 1))
        grant = handoff.reserve(root, owner, name, limit, reading, signal['code'] if signal else None,
                                hook_turn=reading['turn'] if signal else None,
                                started_at=server.started_at if server is not None else None,
                                freeze=lambda g: freeze(db, scope, root, request, reading, prefs, hold, digest, g, state, limit))
        require(grant['action'] == 'create_once', '已用完次数或有未决交接，核对原票据，不重建。')
        handoff.verify_pending(root, owner, grant)
        if server is not None:
            return dict(grant, task=tid, project=pid)
        return dict(grant, task=tid, project=pid, request=creation_request(root, channel['desktop'], tid, grant))


def resume(root, tid, request):
    """Run only after acceptance. No project record is opened before the receipt is checked."""
    owner = handoff.thread_id(native_team.actor()[0])
    root = Path(local_folder.folder(root))
    channel = host(root, request)
    ticket = store._text(request, 'ticket')
    receipt = handoff.update(root, owner, ticket, 'status')
    require(receipt['action'] == 'accepted' and receipt['target'] == owner and receipt['accepted_at']
            and type(receipt['remaining']) is int and 0 <= receipt['remaining'] <= 2,
            '未取得本人首次接收回执。')
    require(dialogue.ledger_exists(), '未找到原登记库。')
    with closing(store._connect(dialogue.DB)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        project = dialogue.local_project(db, root)
        require(project and project['status'] == 'active', '原项目不可用。')
        pid = project['id']
        scope = dict(project_id=pid, task_id=tid, source=native_team.SOURCE)
        state = native_team.relay_state(db, pid, tid)
        require(state and state['ticket_hash'] == ws.digest(ticket.encode())
                and {key: state[key] for key in ('desktop','server_project') if key in state} == channel
                and state['project'] == pid and state['task'] == tid and state['sha256'] == receipt['sha256']
                and state['remaining'] == receipt['remaining']
                and state['checkpoint'] == receipt['checkpoint'], '票据未绑定本项目和任务。')
        def result(task, history, reused):
            return dict(action='accepted', owner=owner, project=pid, task=tid, version=task['version'],
                        status=task['status'], remaining=state['remaining'], pending=state['pending'],
                        checkpoint=state['checkpoint'],
                        goal=next(e['evidence'] for e in history if e['kind']=='task.create'),
                        team=native_team.read(db, pid, tid), reused=reused)

        if state['stage'] == 'accepted':
            require(state['owner'] == owner and state['source'] == receipt['source'], '已由其他对话接手。')
            task, history, _ = snapshot(db, scope)
            return result(task, history, True)
        require(state['stage'] == 'frozen' and state['owner'] == receipt['source'], '原主控未停写。')
        prefs, hold = policy(db, pid)
        require(not hold['paused'], '已全局暂停，保持停写。')
        recovery = {}
        if prefs['revision'] != state['revision'] or hold['revision'] != state['hold']:
            require(prefs['context']['mode'] in ('auto','ask') and request.get('reauthorized') is True
                    and request.get('confirmed_stopped') is True and request.get('revision') == prefs['revision']
                    and request.get('hold_revision') == hold['revision'],
                    '授权或暂停状态已变化，保持停写。请核实恢复授权和停写证据。')
            recovery = dict(revision=prefs['revision'], hold_revision=hold['revision'],
                            evidence=store._text(request, 'evidence'))
        require(handoff.fingerprint(root, state['checkpoint'])[1] == state['sha256'], '原记录已变化。')
        task, history, digest = snapshot(db, scope)
        require(digest == state['snapshot'] and task['status'] == 'running' and task['version'] == state['version'],
                '冻结后原任务已变化。')
        require(all(not a['thread_id'] or native_team.identity(a['thread_id']) != owner for a in task['assignments']),
                '原分工不能充当接手主控。')
        append(db, scope, 'accepted', dict(state, owner=owner, source=receipt['source'],
                                           accepted_at=receipt['accepted_at'], recovery=recovery))
        return result(task, history, False)


def release(root, tid, request):
    """Explicit recovery only for a rolled-back reservation or a confirmed closed ticket."""
    root = Path(local_folder.folder(root))
    desktop_id = project_id(root, request)
    owner = handoff.thread_id(os.environ.get('CODEX_THREAD_ID'))
    require(request.get('confirmed_stopped') is True and dialogue.ledger_exists(), '须获准并核实所有写入已停止。')
    with closing(store._connect(dialogue.DB)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        p = dialogue.local_project(db, root)
        require(p and p['status']=='active', '原项目不可用。')
        state = native_team.relay_state(db, p['id'], tid)
        require(state and state['stage']=='frozen' and state['owner']==owner and state.get('desktop')==desktop_id
                and 'server_project' not in state,
                '请核对原主控与待接管任务。')
        with closing(handoff.ledger(root)) as relay:
            relay.execute('BEGIN IMMEDIATE')
            if relay.execute("SELECT 1 FROM sqlite_master WHERE name='relay'").fetchone():
                row = relay.execute('SELECT ticket,closed,accepted FROM relay WHERE source=?', (owner,)).fetchone()
                require(not row or row[1] and not row[2] and ws.digest(row[0].encode()) == state['ticket_hash'],
                        '存在未关闭或已接收的交接。')
            scope = dict(project_id=p['id'], task_id=tid, source=native_team.SOURCE)
            append(db, scope, 'released', dict(state, remaining=0, evidence=store._text(request, 'evidence')))
            db.commit()
    return dict(action='released', task=tid, remaining=0)
