"""A single, explicitly granted stage check and handoff path for live file work."""
from contextlib import closing
from copy import copy
import sys

import agent_models
import bridge
import chat_host
import creation as work
from creation_contract import encode
import dialogue
import dispatch_queue
import jobs
from oversight import require
import store
import workspaces as ws

# Installed runtime has the handoff helpers beside this module. Development uses
# the Skill sources directly. Never import anything from the user's project.
if not (ws.ROOT / 'CONTINUUM-MANIFEST.json').is_file():
    sys.path.insert(0, str(ws.directory(ws.ROOT / 'skills/continuum/scripts')))
import handoff

REQUEST = '接管本项目已停写的任务。先调用 inspect_files 验票，再从尚未执行的工作继续，在此交付。'


def policy(session, *, observe=False, once=None):
    """Flags come from this invocation. A preference cannot grant access."""
    if not observe and once is None:
        return None
    with jobs._transaction(session.server.db) as db:
        prefs = agent_models.selection(store.read_events(db), session.pid, agent_models.CONTEXT)
    config = prefs['context']
    if once is not None:
        threshold = config['at'] if once == 0 else once
        require(type(threshold) is int and 1 <= threshold <= 100, '请指定本轮交接百分比。')
        config = dict(mode='auto', warn=min(config['warn'], threshold), at=threshold)
    elif config['mode'] == 'off':
        return None
    return Watch(session, config, once is not None, prefs['revision'])


def current_turn(session):
    """Get only the current turn id. Never load messages or subscribe a second writer."""
    with closing(bridge.Channel(session.server.creation_exe, session.root)) as client:
        bridge.initialize(client)
        page = client.rpc('thread/turns/list', threadId=session.owner, itemsView='notLoaded',
                          sortDirection='desc', limit=1)
    row = next(iter(page.get('data', [])), {})
    require(row.get('itemsView') == 'notLoaded' and row.get('items') == []
            and row.get('status') == 'inProgress', '无法确认当前主对话的活动回合，未采样。')
    return handoff.thread_id(row['id'])


def snapshot(session, steps, left, name, args):
    return dict(project=session.pid, root=str(session.root), task=session.task, owner=session.owner,
                turn=session.turn, uid=session.group['uid'], candidate=steps['candidate']['digest'],
                goal_sha256=ws.digest(session.goal.encode()), record_sha256=ws.digest(encode(steps).encode()),
                remaining=left, next=name, pending_sha256=ws.digest(encode(args).encode()),
                models=session.models, save=session.save, fix=session.fix)


class Watch:
    def __init__(self, session, config, granted, revision):
        self.session = session
        self.config, self.granted, self.revision = config, granted, revision
        self.warned = False

    def measure(self, session):
        if not session.turn:
            session.turn = current_turn(session)
        return handoff.check(session.owner, self.config['at'], audit=True, turn=session.turn)

    def invoke(self, session, name, args):
        require(session is self.session, '采样与交接许可不能跨任务复用。')
        dialogue.arguments(name, args)
        if session.frozen:
            raise bridge.Blocked('原主控已停写，请核对交接回执。')
        if session.group and session.group['uid'] not in session.server.creating:
            require(session.host, '本轮已停写，未采样或交接。')
            return chat_host.tool_output(session, name, args)
        reading = self.measure(session)
        if session.task:
            session.record('context', mode=self.config['mode'], permitted=self.granted, **reading)
        over = reading['action'] == 'handoff'
        if over and self.granted and session.group and name in ('test_files', 'review_files', 'revise_files'):
            result = self.transfer(session, name, args)
            if result is not None:
                return dict(success=True, contentItems=chat_host.content(result)), result
        if session.host:
            reply, value = chat_host.tool_output(session, name, args)
        else:
            # The direct CLI returns preview paths. It must never encode them as PNG bytes.
            reply, value = dict(success=True), session.call(name, args)
        if reading.get('percent', 0) >= self.config['warn'] and (not self.warned or over):
            self.warned = True
            note = '当前上下文占用 %.1f%%。' % reading['percent']
            if over and not self.granted and self.config['mode'] in ('ask', 'auto'):
                note += '尚无换聊许可。可提示用户确认，不得自行建聊。'
            if session.host:
                reply['contentItems'].append(dict(type='inputText', text=note))
            else:
                value['context_note'] = note
        return reply, value

    def transfer(self, session, name, args):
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
            prefs = agent_models.selection(store.read_events(db), session.pid, agent_models.CONTEXT)
            require(prefs['revision'] == self.revision, '交接偏好已更改，未建聊。')
            record = snapshot(session, steps, left, name, args)
            root = ws.directory(ws.base(record['uid']) / 'handoff', create=True)
            require(handoff.pending(root)['action'] == 'clear', '存在未决交接，请先核对。')
            # Keep coordination outside the deliverable folder. The frozen scope
            # includes the actual project, task, source, checks and remaining cap.
            path = root / 'progress.json'
            with path.open('xb') as stream:
                stream.write(encode(record).encode())
            reading = self.measure(session)
            if reading['action'] != 'handoff':
                path.unlink()
                return None
            grant = handoff.reserve(root, session.owner, path.name, 1, reading)
            require(grant['action'] == 'create_once' and grant['remaining'] == 0, '交接未取得唯一凭据。')
            session.record('frozen', db=db, sha256=grant['sha256'], remaining=left, next=name,
                           threshold=reading['threshold'], used=reading['used'], window=reading['window'])
        session.frozen = True
        session.server.creating.discard(session.group['uid'])
        self.granted = False
        chat_host.notify('frozen', task=session.task, next=name, remaining=left, **reading)
        return receive(session, root, grant, record, args)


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
        target.record('opened', host=host, limit=source.limit, models=target.models, predecessor=source.owner,
                      goal_sha256=record['goal_sha256'])
        receiver = Receiver(root, grant, record, args)
        payload = dict(input=[dict(type='text', text=REQUEST)])
        answer, saved = chat_host.drive(client, target, payload, relay=receiver)
        require(not target.frozen, '接收方没有验票，保留原任务。')
        proof = chat_host.readback(client, target, answer, saved, request=REQUEST)
        target.record('returned', **proof)
        require(handoff.update(root, source.owner, grant['ticket'], 'status') == receiver.receipt,
                '接管回执无法复核。')
        source.record('transferred', target=target.owner, target_turn=target.turn,
                      sha256=grant['sha256'], receipt=proof['receipt'])
        target.stop('接收主控已完成回合，未确认保存。')
        return dict(saved or {}, successor=target.owner, successor_turn=target.turn, successor_answer=answer,
                    instruction='任务已移交。返回核实的成果链接或受阻原因，附上后续对话入口 '
                                f'[继续修改](codex://threads/{target.owner})。不要继续调用工具。')


class Receiver:
    def __init__(self, root, grant, record, args):
        self.root, self.grant, self.record, self.args = root, grant, record, args
        self.receipt = None

    def invoke(self, target, name, args):
        if self.receipt:
            return chat_host.tool_output(target, name, args)
        require(name == 'inspect_files' and args == {}, '接收主控须先验票。')
        record = self.record
        receipt = handoff.update(self.root, target.owner, self.grant['ticket'], 'accept')
        require(receipt['action'] == 'accepted' and receipt['source'] == record['owner']
                and receipt['target'] == target.owner and receipt['sha256'] == self.grant['sha256']
                and receipt['remaining'] == 0, '交接身份或冻结记录不匹配。')
        self.receipt = receipt
        target.server.successor = target.owner
        with jobs._transaction(target.server.db, write=True) as db:
            target.record('accepted', db=db, predecessor=record['owner'], sha256=receipt['sha256'],
                          accepted_at=receipt['accepted_at'], remaining=record['remaining'])
            steps, left, _ = target._state(db)
            now = snapshot(target, steps, left, record['next'], self.args)
            now.update(owner=record['owner'], turn=record['turn'])
            require(now == record and ws.digest(encode(now).encode()) == receipt['sha256'],
                    '当前分工、候选或额度发生变化，未接续。')
        target.frozen = False
        chat_host.notify('accepted', owner=target.owner, task=target.task, remaining=left)
        value = dict(target.inspect(), goal=target.goal, brief=target.group['brief'],
                     pending=dict(tool=record['next'], arguments=self.args))
        return dict(success=True, contentItems=chat_host.content(value)), value
