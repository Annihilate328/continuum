"""Bridge a verified App Server tool callback to the native task ledger.

The host owns tool validation, invocation limits, project approval and ticket
acceptance. No method changes the process environment or starts a conversation.
"""
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import dialogue
import native_relay
import native_team
from oversight import require

# native_relay loads the local Skill scripts or the bundled copies.
import app_server


class Controller:
    """A short-lived capability for one identified, active host turn."""

    def __init__(self, client, sid, project):
        require(isinstance(client, app_server.Client) and sid in client.turns,
                '需要已核验的受控客户端和活动回合。')
        self.client, self.root, self.db = client, client.root, dialogue.DB
        self.sid, self.project = app_server.thread_id(sid), app_server.thread_id(project)
        self.meter = client.turns[sid]['meter']
        self.turn, self.started_at = self.meter.turn, self.meter.started_at
        self.identity()
        client.project(project)
        status = client.read_worker(sid, project)['status']
        require(status['type'] == 'active' and not status.get('activeFlags'),
                '主控未运行或存在待决操作。')
        # RPCs above may themselves deliver a completion or approval request.
        self.identity()

    def identity(self):
        active = self.client.turns.get(self.sid)
        require(active and active.get('meter') is self.meter and 'end' not in active
                and self.meter.thread == self.sid and self.turn and self.turn == self.meter.turn
                and type(self.started_at) is int and self.started_at == self.meter.started_at
                and not self.meter.invalid and not self.meter.rerouted and not self.client.approvals
                and self.client.child.poll() is None and self.db == dialogue.DB
                and self.root == self.client.root == Path(self.root).resolve(strict=True),
                '受控主控、项目或回合已变化。')
        return self.sid, self.project

    @contextmanager
    def _bind(self):
        self.identity()
        require(native_team._server.get() is None, '不能嵌套主控登记。')
        token = native_team._server.set(self)
        try:
            yield
        finally:
            native_team._server.reset(token)

    def record(self, tid, request, *, request_id=None):
        if tid is None:
            app_server.thread_id(request_id)
        else:
            require(tid and request_id is None, '更新任务请沿用原编号。')
        with self._bind():
            return dialogue.record_native(str(self.root), tid, request, request_id=request_id)

    def resume(self, tid, ticket):
        with self._bind():
            return native_relay.resume(str(self.root), tid, dict(ticket=ticket))

    def check_reading(self, reading):
        self.identity()
        active = self.client.turns[self.sid]
        require(reading['trigger'] == 'PostToolUse' and reading['turn'] == self.turn
                and reading['threshold'] == 80 and active.get('window') == (reading['used'], reading['window']),
                '信号与同回合最近用量不符。')

    def checkpoint(self, tid, code, started_at, *, checkpoint, sha256, pending,
                   expected_version, stopped, can_finish):
        with self._bind():
            active = self.client.turns[self.sid]
            transfer = active.get('transfer')
            require(active.get('watch_hook') and isinstance(transfer, NativeTransfer)
                    and transfer.controller is self and transfer.tid == tid and not transfer.invalidated
                    and not transfer.grant and transfer.record == checkpoint and transfer.expected == sha256
                    and transfer.pending == pending and transfer.version == expected_version
                    and type(started_at) is int and started_at == self.started_at, '请核对当前交接授权。')
            request = dict(checkpoint=checkpoint, sha256=sha256, pending=pending, stopped=stopped,
                           can_finish=can_finish, expected_version=expected_version,
                           hook=dict(turn=self.turn, code=code))
            opt = SimpleNamespace(handoff_once=0, confirmed=False)
            grant = native_relay.check(str(self.root), tid, opt, request)
            require(grant.get('action') == 'create_once' and grant.get('task') == tid,
                    '原任务未冻结，请核对交接条件和在途结果。')
            return grant


class NativeTransfer(app_server.Transfer):
    """Arm only after the owner stops writing and identifies unfinished work."""

    def __init__(self, controller, tid, record, sha256, pending, expected_version=2):
        sid, project = controller.identity()
        self.controller, self.tid = controller, tid
        self.pending, self.version = pending, expected_version
        super().__init__(controller.client, sid, project, record, sha256, 80, authority=sid)

    def check_record(self):
        self.controller.identity()
        require(native_relay.handoff.fingerprint(self.source.root, self.record) == (self.record, self.expected),
                '核对原任务记录路径和摘要。')

    def reserve(self, code, started_at):
        return self.controller.checkpoint(self.tid, code, started_at, checkpoint=self.record,
            sha256=self.expected, pending=self.pending, expected_version=self.version,
            stopped=True, can_finish=False)
