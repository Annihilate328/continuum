"""A single, explicitly granted stage check and handoff path for live file work."""
from contextlib import closing
from copy import copy
import json
import sys
import time

import agent_models
import bridge
import chat_host
import creation as work
from creation_contract import encode
import dialogue
import dispatch_queue
import jobs
from oversight import global_hold, model_hold, requests, require
import store
import workspaces as ws

# Installed runtime has the handoff helpers beside this module. Development uses
# the Skill sources directly. Never import anything from the user's project.
if not (ws.ROOT / 'CONTINUUM-MANIFEST.json').is_file():
    sys.path.insert(0, str(ws.directory(ws.ROOT / 'skills/continuum/scripts')))
import handoff

REQUEST = '接管本项目已停写的任务。先调用 inspect_files 验票，再从尚未执行的工作继续，在此交付。'


def settings(db, session):
    events = dialogue.connection_events(db, session.pid)
    prefs = agent_models.selection(events, session.pid, agent_models.CONTEXT)
    hold = global_hold(events)
    project = store._require(db, 'projects', id=session.pid)
    if hold['paused'] or project['status'] != 'active' or project['root'] != str(session.root):
        return prefs, None
    if session.task and store._require(db, 'tasks', project_id=session.pid, id=session.task)['status'] != 'running':
        return prefs, None
    return prefs, dict(context=prefs['revision'], hold=hold['revision'], project=project['version'])


def controller_event(db, session):
    row = db.execute("SELECT * FROM events WHERE project_id=? AND task_id=? AND source=? "
                     "AND kind IN ('dialogue.frozen','dialogue.accepted') ORDER BY id DESC LIMIT 1",
                     (session.pid, session.task, work.DIALOGUE)).fetchone()
    return store._event(row) if row else None


def task_ready(db, session):
    scope = session.pid, session.task
    events = [store._event(row) for row in db.execute(
        'SELECT * FROM events WHERE project_id=? AND task_id=? ORDER BY id', scope)]
    deadline = session.group.get('deadline')
    return (not (deadline and time.time() >= deadline) and not any(not r['reply'] for r in requests(events))
            and not any(model_hold(events, *scope, model)['paused'] for model in session.models.values())
            and not db.execute("SELECT 1 FROM assignments WHERE project_id=? AND task_id=? "
                               "AND status IN ('issued','active','returned') LIMIT 1", scope).fetchone())


def policy(session, *, observe=False, once=None, confirmed=False):
    """Flags come from this invocation. A preference cannot grant access."""
    if not observe and once is None:
        return None
    with jobs._transaction(session.server.db) as db:
        prefs, revision = settings(db, session)
    config = agent_models.context_grant(prefs['context'], once, confirmed)
    return Watch(session, config, config['permitted'], revision) if config and revision else None


def current_turn(session):
    """Get only the current turn id. Never load messages or subscribe a second writer."""
    with closing(bridge.Channel(session.server.creation_exe, session.root)) as client:
        bridge.initialize(client)
        page = client.rpc('thread/turns/list', threadId=session.owner, itemsView='notLoaded',
                          sortDirection='desc', limit=1)
    row, = page['data']
    require(row.get('itemsView') == 'notLoaded' and row.get('items') == []
            and row.get('status') == 'inProgress', '无法确认当前主对话的活动回合，未采样。')
    return handoff.thread_id(row['id'])


def snapshot(session, steps, left, name, args, revision):
    return dict(project=session.pid, root=str(session.root), task=session.task, owner=session.owner,
                turn=session.turn, uid=session.group['uid'], candidate=steps['candidate']['digest'],
                goal_sha256=ws.digest(session.goal.encode()), record_sha256=ws.digest(encode(steps).encode()),
                remaining=left, next=name, pending_sha256=ws.digest(encode(args).encode()),
                models=session.models, save=session.save, fix=session.fix, revision=revision)


def tool_output(session, name, args):
    if session.host:
        return chat_host.tool_output(session, name, args)
    # Direct CLI preview paths must never be encoded as PNG bytes.
    return dict(success=True), session.call(name, args)


class Watch:
    def __init__(self, session, config, granted, revision):
        self.session = session
        self.config, self.granted, self.revision = config, granted, revision
        self.previous = self.bound = None

    def active(self, db):
        session = self.session
        if session.group:
            event = controller_event(db, session)
            work.check_control(session.server, dict(events=[event] if event else []), session.group)
        return self.revision and settings(db, session)[1] == self.revision

    def measure(self, session):
        try:
            # drive() already checks the host tool call against the active turn.
            turn = handoff.thread_id(session.turn) if session.host else current_turn(session)
            require(not session.turn or session.turn == turn, '当前回合已变化。')
            session.turn = turn
            reading = handoff.check(session.owner, self.config['at'], audit=True, turn=turn)
            if reading['action'] == 'unavailable':
                return dict(action='unavailable', detail=reading.get('detail', 'reading'))
            used, window = reading['used'], reading['window']
            require(reading['threshold'] == self.config['at'] and handoff.fresh(reading['observed_at'])
                    and type(used) is int and type(window) is int and window > 0 and 0 <= used <= window
                    and reading['action'] == ('handoff' if used*100 >= window*self.config['at'] else 'monitor'),
                    '上下文读数不完整。')
            return dict(reading, percent=100*used/window, trigger='stage')
        except (ValueError, OSError, KeyError, TypeError, AttributeError, OverflowError, bridge.Blocked):
            return dict(action='unavailable', detail='turn')

    def log(self, db, reading, reason):
        session = self.session
        note = dict(reading, mode=self.config['mode'], permitted=self.granted, reason=reason)
        body = dict(note, owner=session.owner, turn=session.turn)
        if session.task:
            row = db.execute("SELECT evidence FROM events WHERE project_id=? AND task_id=? AND source=? "
                             "AND kind='dialogue.context' ORDER BY id DESC LIMIT 1",
                             (session.pid, session.task, work.DIALOGUE)).fetchone()
            if row and json.loads(row[0]) == body:
                return False
            session.record('context', db=db, **note)
        changed = self.previous != body
        self.previous = body
        return changed

    def invoke(self, session, name, args):
        require(session is self.session, '采样与交接许可不能跨任务复用。')
        scope = session.pid, str(session.root), session.owner
        if not self.bound:
            self.bound = scope, session.task
        require(scope == self.bound[0] and (not self.bound[1] or self.bound[1] == session.task),
                '主控或任务已变化，未复用授权。')
        if session.task:
            self.bound = scope, session.task
        dialogue.arguments(name, args)
        if session.frozen:
            raise bridge.Blocked('原主控已停写，请核对交接回执。')
        if session.group and session.group['uid'] not in session.server.creating:
            require(session.host, '本轮已停写，未采样或交接。')
            return chat_host.tool_output(session, name, args)
        with jobs._transaction(session.server.db) as db:
            active = self.active(db)
        if not active:
            return tool_output(session, name, args)
        reading = self.measure(session)
        reason = agent_models.context_reason(self.config, reading)
        with jobs._transaction(session.server.db, write=bool(session.task)) as db:
            active = self.active(db)
            changed = active and self.log(db, reading, reason)
        over = reason in ('ready','permission','confirm')
        if active and reason == 'ready' and session.group and name in ('test_files', 'review_files', 'revise_files'):
            result = self.transfer(session, name, args, reading)
            if result is not None:
                return dict(success=True, contentItems=chat_host.content(result)), result
            if self.previous and self.previous['reason'] == 'changed':
                reason = 'changed'
        reply, value = tool_output(session, name, args)
        if not changed or reason == 'below':
            return reply, value
        if reason == 'unavailable':
            note = '当前上下文读数不可核实，保留进度并继续。'
        elif reason == 'changed':
            note = '交接前复核未通过，未换聊。'
        else:
            note = '当前上下文占用 %.1f%%。' % reading['percent']
            if over and not self.granted and self.config['mode'] in ('ask', 'auto'):
                note += '尚无换聊许可。可提示用户确认，不得自行建聊。'
        if session.host:
            reply['contentItems'].append(dict(type='inputText', text=note))
        elif isinstance(value, dict):
            value['context_note'] = note
        return reply, value

    def transfer(self, session, name, args, initial=None):
        with jobs._transaction(session.server.db, write=True) as db:
            steps, left, _ = session._state(db)
            if name not in dialogue.next_checks(steps, left, session.fix) or work.eligible(steps):
                return None
            if name == 'revise_files':
                try:
                    dialogue.revision_reason(steps, args)
                    if args.get('restore'):
                        work.restore_point(dispatch_queue.data_in(db), steps['start'], args['restore'])
                except store.StoreError:
                    # The caller can correct invalid arguments without freezing or transferring.
                    return None
            if (not initial or initial.get('action') != 'handoff' or session is not self.session or not self.granted
                    or settings(db, session)[1] != self.revision or not task_ready(db, session)):
                return None
            record = snapshot(session, steps, left, name, args, self.revision)
            reading = self.measure(session)
            if (reading.get('action') != 'handoff' or session.turn != record['turn']
                    or reading['window'] != initial['window']
                    or reading.get('since_compaction') != initial.get('since_compaction')
                    or handoff.timestamp(reading['observed_at']) < handoff.timestamp(initial['observed_at'])
                    or agent_models.context_reason(self.config, reading) != 'ready'):
                self.log(db, reading, 'changed')
                return None
            root = ws.directory(ws.base(record['uid']) / 'handoff', create=True)
            require(handoff.pending(root)['action'] == 'clear', '存在未决交接，请先核对。')
            # Keep coordination outside the deliverable folder. The frozen scope
            # includes the actual project, task, source, checks and remaining cap.
            path = root / 'progress.json'
            payload = encode(record).encode()
            with path.open('xb') as stream:
                stream.write(payload)

            def freeze(grant):
                require(grant['sha256'] == ws.digest(payload) and grant['remaining'] == 0,
                        '交接记录或次数不一致。')
                self.log(db, reading, 'frozen')
                session.record('frozen', db=db, sha256=grant['sha256'], remaining=left, next=name,
                               threshold=reading['threshold'], used=reading['used'], window=reading['window'])
                # The ticket stays invisible until the original writer has durably stopped.
                db.commit()
                session.frozen = True
                session.server.creating.discard(record['uid'])
                self.granted = False

            grant = handoff.reserve(root, session.owner, path.name, 1, reading, freeze=freeze)
            require(grant['action'] == 'create_once' and session.frozen, '交接未取得唯一凭据。')
        chat_host.notify('frozen', task=session.task, next=name, remaining=left, **reading)
        return receive(session, root, grant, record, args)


def check_frozen(db, session, grant, record):
    event = controller_event(db, session)
    require(event and event['kind'] == 'dialogue.frozen' and session.frozen and session.pid == record['project']
            and session.task == record['task'] and settings(db, session)[1] == record['revision']
            and task_ready(db, session), '原任务未停写或交接条件已变化。')
    prior = event['evidence']
    require(prior['owner'] == record['owner'] == grant['source'] and prior['turn'] == record['turn']
            and prior['sha256'] == grant['sha256'] == ws.digest(encode(record).encode()),
            '主控、回合或冻结记录发生变化。')


def receive(source, root, grant, record, args):
    """The old controller stays blocked on its outstanding call. No task is re-created."""
    target = copy(source)
    target.server = copy(source.server)
    target.server.creating = {record['uid']}
    target.server.creation_tickets = {}
    target.turn = None
    model = target.models['plan']
    with closing(bridge.Channel(target.server.creation_exe, target.root)) as client:
        bridge.initialize(client)
        handoff.verify_pending(root, source.owner, grant)
        with jobs._transaction(source.server.db) as db:
            check_frozen(db, source, grant, record)
        info = bridge.prepare(client, model, ws.Environment(target.root), tools=chat_host.specs(target),
                              instructions=chat_host.instructions(target) +
                              ' This is a verified handoff. First call inspect_files to accept. The returned '
                              'goal is the user request. The maker has finished. Never repeat completed work.')
        host = bridge.thread_receipt(info, target.root, model)
        require(not source.host or source.host == host, '接收方模型或权限不匹配。')
        target.owner = handoff.thread_id(info['thread']['id'])
        target.host = host
        handoff.update(root, source.owner, grant['ticket'], 'bind', target.owner)
        handoff.verify_pending(root, source.owner, grant, target.owner)
        with jobs._transaction(target.server.db, write=True) as db:
            check_frozen(db, target, grant, record)
            target.record('opened', db=db, host=host, limit=source.limit, models=target.models,
                          predecessor=source.owner, goal_sha256=record['goal_sha256'])
        receiver = Receiver(root, grant, record, args)
        payload = dict(input=[dict(type='text', text=REQUEST)])
        try:
            answer, saved = chat_host.drive(client, target, payload, relay=receiver)
            require(not target.frozen, '接收方没有验票，保留原任务。')
            proof = chat_host.readback(client, target, answer, saved, request=REQUEST)
            target.record('returned', **proof)
            require(handoff.update(root, source.owner, grant['ticket'], 'status') == receiver.receipt,
                    '接管回执无法复核。')
            source.record('transferred', target=target.owner, target_turn=target.turn,
                          sha256=grant['sha256'], receipt=proof['receipt'])
            return dict(saved or {}, successor=target.owner, successor_turn=target.turn, successor_answer=answer,
                        instruction='任务已移交。返回核实的成果链接或受阻原因，附上后续对话入口 '
                                    f'[继续修改](codex://threads/{target.owner})。不要继续调用工具。')
        finally:
            # A failed host turn can no longer service tool calls. Close only the
            # accepted controller's open attempt. Never reopen the original writer.
            if receiver.receipt:
                target.stop('接管回合已结束或中断，核对工具回执和保存状态后再继续。')


def stamp_matches(target, steps, left, record, args, receipt):
    now = snapshot(target, steps, left, record['next'], args, record['revision'])
    now.update(owner=record['owner'], turn=record['turn'])
    return now == record and ws.digest(encode(now).encode()) == receipt['sha256']


class Receiver:
    def __init__(self, root, grant, record, args):
        self.root, self.grant, self.record, self.args = root, grant, record, args
        self.receipt = None
        self.pending = True

    def invoke(self, target, name, args):
        if self.receipt:
            require(target.owner == self.receipt['target'] and target.task == self.record['task']
                    and target.pid == self.record['project'] and not target.frozen, '接收方身份已变化。')
            if self.pending and name == 'inspect_files' and args == {}:
                with jobs._transaction(target.server.db) as db:
                    steps, left, _ = target._state(db)
                    require(stamp_matches(target, steps, left, self.record, self.args, self.receipt),
                            '接管后候选或额度变化，禁止重发待办。')
                return self.context(target)
            self.pending = False
            return chat_host.tool_output(target, name, args)
        require(name == 'inspect_files' and args == {}, '接收主控须先验票。')
        record = self.record
        with jobs._transaction(target.server.db, write=True) as db:
            check_frozen(db, target, self.grant, record)
            receipt = handoff.update(self.root, target.owner, self.grant['ticket'], 'accept')
            if receipt['action'] == 'already_accepted':
                receipt = handoff.update(self.root, target.owner, self.grant['ticket'], 'status')
                require(handoff.fingerprint(self.root, receipt['checkpoint'])[1] == self.grant['sha256'],
                        '接收后记录变化，保持停写。')
            require(receipt['action'] == 'accepted' and receipt['source'] == record['owner']
                    and receipt['target'] == target.owner and receipt['sha256'] == self.grant['sha256']
                    and receipt['remaining'] == 0, '交接身份或冻结记录不匹配。')
            target.server.successor = target.owner
            target.record('accepted', db=db, predecessor=record['owner'], sha256=receipt['sha256'],
                          accepted_at=receipt['accepted_at'], remaining=record['remaining'])
            steps, left, _ = target._state(db)
            require(stamp_matches(target, steps, left, record, self.args, receipt),
                    '当前分工、候选或额度发生变化，未接续。')
        self.receipt = receipt
        target.frozen = False
        chat_host.notify('accepted', owner=target.owner, task=target.task, remaining=left)
        return self.context(target)

    def context(self, target):
        value = dict(target.inspect(), goal=target.goal, brief=target.group['brief'],
                     pending=dict(tool=self.record['next'], arguments=self.args))
        return dict(success=True, contentItems=chat_host.content(value)), value
