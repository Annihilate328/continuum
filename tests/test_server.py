"""In-memory protocol checks against an isolated task record. No Codex process is started."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import sys
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import patch

if __package__:
    from .test_dispatch import DispatchCase, SCRIPTS, dispatch, handoff, uid
    from .test_usage import bill, counters
else:
    from test_dispatch import DispatchCase, SCRIPTS, dispatch, handoff, uid
    from test_usage import bill, counters

with patch.object(sys, "path", [str(SCRIPTS), *sys.path]), patch.dict(sys.modules, dispatch=dispatch,
                                                                         usage=dispatch.usage):
    import app_server


class Host(app_server.Client):
    """Only metadata and terminal messages for the current operation."""

    def __init__(self, root, project, storage):
        super().__init__(None, root, billing=True)
        self.project_id, self.storage = project, storage
        self.opened, self.sent, self.created, self.resumed = set(), [], [], []
        self.changed, self.fault = {}, None

    def thread(self, sid):
        info = dict(id=sid, sessionId=sid, projectId=self.project_id, cwd=str(self.root),
                    modelProvider=self.storage[sid]["provider"], turns=[], ephemeral=False,
                    status=dict(type="idle" if sid in self.opened else "notLoaded"))
        return dict(info, **self.changed)

    def rpc(self, method, **params):
        sid = params.get("threadId")
        if method == "project/read":
            assert params["projectId"] == self.project_id
            return dict(project=dict(id=self.project_id, roots=[dict(path=str(self.root))]))
        if method in ("thread/start", "thread/resume"):
            assert params["sandbox"] == "read-only" and params["approvalPolicy"] == "on-request"
            if method == "thread/start":
                sid = uid()
                self.storage[sid] = dict(provider=uid(), model=params["model"])
                self.created.append(sid)
            else:
                assert params["excludeTurns"] and sid in self.storage
                self.resumed.append(sid)
                if self.fault == "resume":
                    raise OSError()
            self.opened.add(sid)
            return dict(thread=self.thread(sid), sandbox=dict(type="readOnly"),
                        approvalPolicy="on-request", model=self.storage[sid]["model"])
        if method == "thread/read":
            assert params["includeTurns"] is False
            return dict(thread=self.thread(sid))
        row = self.storage[sid]
        if method == "thread/turns/list":
            assert params == dict(threadId=sid, itemsView="notLoaded", limit=1, sortDirection="desc")
            return dict(data=[dict(id=row["last"], status="completed", items=[])])
        if method == "turn/start":
            assert sid in self.opened
            self.sent.append(sid)
            key = params["input"][0]["text"].split("\n", 1)[0].split()[-1]
            if self.fault == "send":
                raise OSError()
            row["last"] = uid()
            turn = dict(id=row["last"], status="completed")
            self.event("turn/started", dict(threadId=sid, turn=turn))
            event = dict(threadId=sid, turnId=turn["id"])
            row["total"] = {k: v + row.get("total", {}).get(k, 0) for k, v in counters().items()}
            row["effort"] = params["effort"]
            self.event("thread/tokenUsage/updated", dict(event, tokenUsage=dict(total=row["total"])))
            if self.fault == "receipt":
                key = uid()
            self.event("item/completed", dict(event, item=dict(
                type="agentMessage", phase="final_answer", text=key + "\n" + uid())))
            self.event("turn/completed", dict(threadId=sid, turn=turn))
            return dict(turn=turn)
        if method == "account/usage/read":
            assert set(params) == {"threadId"}
            if self.fault == "metrics":
                raise app_server.Refused(method)
            return bill(sid, row["total"], uid() if self.fault == "route" else row["model"], row["effort"])
        raise AssertionError(method)


class TurnNotificationTests(DispatchCase):
    def feed_after_response(self, *events):
        host = app_server.Client(None, self.root)
        identity = uid()
        start = dict(id=identity, startedAt=100)
        stream = iter(events)
        host.rpc = lambda method, **kwargs: dict(turn=start)

        def step():
            kind = next(stream)
            if kind == "before":
                active = host.turns[self.sid]
                self.assertIsNone(active["meter"].turn)
                with self.assertRaises(ValueError):
                    app_server.Transfer(host, self.sid, uid(), self.name, self.digest, 1, authority=uid())
                with self.assertRaises(ValueError):
                    app_server.take_control(host, self.sid, uid(), uid())
                return
            if kind in ("end", "error", "wrong_end"):
                end = dict(id=uid() if kind == "wrong_end" else identity, status="completed")
                if kind == "error":
                    end["error"] = {}
                host.event("turn/completed", dict(threadId=self.sid, turn=end))
                return
            turn = dict(id=uid() if kind == "wrong_id" else identity,
                        startedAt=101 if kind == "wrong_time" else None)
            host.event("turn/started", dict(threadId=self.sid, turn=turn))
            self.assertEqual(host.turns[self.sid]["meter"].started_at, 100)

        host.step = step
        try:
            return host.run_turn(self.sid, uid(), fresh=True, watch_hook=True)
        finally:
            self.assertFalse(host.turns)

    def test_response_alone_cannot_authorize_work(self):
        for events in [("before", "end"), ("wrong_id",), ("wrong_time",), ("start", "wrong_end"),
                       ("start", "start"), ("start", "error")]:
            with self.subTest(events=events), self.assertRaises(ValueError):
                self.feed_after_response(*events)
        _, sample, _ = self.feed_after_response("before", "start", "end")
        self.assertEqual(sample["status"], "completed")


class ServerTests(DispatchCase):
    def setUp(self):
        super().setUp()
        self.project, self.storage = uid(), {}
        self.host = Host(self.root, self.project, self.storage)
        self.model, self.effort = uid(), uid()
        self.choice = dict(model=self.model, effort=self.effort, tools=[], basis=uid())

    def operate(self, op, key, **options):
        event = dict(op=op, id=key, **options)
        if op == "reconnect":
            event.update(proof=uid())
        elif op not in ("usage", "inspect"):
            event.update(authority=uid())
        if op == "launch":
            event.update(channel="server", project=self.project, candidates=[self.choice])
            event.setdefault("wakes", 2)
        result = app_server.execute(self.host, self.name, self.sid, self.digest, event,
                                    "" if op in ("reconnect", "usage", "inspect") else uid())
        self.digest = result["sha256"]
        return result

    def bind_new_owner(self):
        old, target = self.sid, uid()
        self.apply(op="freeze", target="ticket", proof=uid())
        ticket = self.reserve()["ticket"]
        handoff.update(self.root, old, ticket, "bind", target)
        self.host = Host(self.root, self.project, self.storage)
        self.sid = target
        self.reject(op="take", ticket=ticket, proof=uid())
        handoff.update(self.root, target, ticket, "accept")
        self.apply(op="take", ticket=ticket, proof=uid())
        return old

    def finish(self, key, outcome, **options):
        self.apply(op="submit", id=key, worker=outcome["worker"], token=outcome["token"],
                   proof=outcome["proof"], confirmed=True, stopped=uid(), result=uid(), **options)
        self.apply(op="accept", id=key, reason=uid(), proof=uid())

    def test_tree_resumed_by_new_owner_from_ticket(self):
        parent = self.plan(delegations=1)
        upper = self.operate("launch", parent)
        leaf = self.plan(parent=parent)
        lower = self.operate("launch", leaf, grant=uid(), manager_token=upper["token"])
        original = self.sid
        with self.assertRaises(ValueError):
            self.operate("wake", parent)
        self.bind_new_owner()
        self.assertRaises(ValueError, app_server.execute, self.host, self.name, original,
                          self.digest, dict(op="wake", id=parent, authority=uid()), uid())
        with self.assertRaises(ValueError):
            self.operate("reconnect", leaf)
        self.reject(op="reconnect", id=parent, worker=upper["worker"], token=upper["token"], proof=uid())
        self.operate("reconnect", parent)
        state = self.operate("reconnect", leaf)
        self.assertEqual(set(state["wakeable"]), {parent, leaf})
        lower2 = self.operate("wake", leaf)
        self.assertNotEqual(lower["usage"]["turn"], lower2["usage"]["turn"])
        self.assertEqual(lower["worker"], lower2["worker"])
        self.assertEqual(lower["token"], lower2["token"])
        with self.assertRaises(ValueError):
            self.operate("wake", leaf)
        self.reject(op="submit", id=parent, token=upper["token"], worker=upper["worker"],
                    proof=upper["proof"], stopped=uid(), result=uid(), confirmed=True)
        self.finish(leaf, lower2)
        upper2 = self.operate("wake", parent)
        self.finish(parent, upper2)
        self.assertEqual(self.host.created, [])
        self.assertEqual(self.host.sent, self.host.resumed)
        self.assertEqual(self.host.sent, [lower["worker"], upper["worker"]])
        board = self.read()["board"]
        self.assertEqual(board["usage"]["turns"], 4)
        self.assertEqual(board["usage"]["tokens"]["totalTokens"],
                         sum(row["total"]["totalTokens"] for row in self.storage.values()))
        self.assertEqual(board["owner"], self.sid)
        for job in board["jobs"].values():
            self.assertEqual(job["state"], "accepted")
            self.assertEqual(job["attempts"], 1)
            self.assertEqual(job["usage"]["turns"], 2)

    def test_guidance_consumes_one_wake(self):
        key = self.plan()
        first = self.operate("launch", key, wakes=1)
        question = dict(op="question", id=key, token=first["token"], worker=first["worker"],
                        proof=first["proof"], problem=uid(), tried=uid(), proposal=uid())
        query = self.apply(**question)
        self.reject(**question)
        with self.assertRaises(ValueError):
            self.operate("wake", key)
        self.apply(op="guide", id=key, question_id=query["question_id"], reason=uid(), proof=uid())
        self.reject(**question)
        reply = self.read()["board"]["jobs"][key]["run"]["guidance"]["reply_id"]
        self.reject(op="submit", id=key, worker=first["worker"], token=first["token"],
                    proof=first["proof"], stopped=uid(), result=uid(), confirmed=True, reply_to=reply)
        last = self.operate("wake", key)
        self.assertEqual(self.read()["board"]["jobs"][key]["run"]["wakes"], 0)
        self.finish(key, last, reply_to=reply)

    def test_preflight_and_completion_without_extra_turn(self):
        key = self.plan()
        with self.assertRaises(ValueError):
            self.operate("launch", self.plan(writes=[uid()]))
        self.reject(op="launch", id=key, channel="server", authority=uid(), project=self.project,
                    candidates=[self.choice], wakes=1)
        with self.assertRaises(ValueError):
            self.operate("launch", key, wakes=True)
        self.assertFalse(self.host.created)
        first = self.operate("launch", key)
        self.reject(op="observe", id=key, token=first["token"], worker=first["worker"],
                    proof=uid(), model=self.model, effort=self.effort)
        self.finish(key, first)
        self.assertEqual(len(self.host.sent), 1)

    def test_setting_agreement_alone_does_not_verify_and_a_conflict_blocks(self):
        self.host.billing = False
        self.host.changed = dict(model=self.model, reasoningEffort=self.effort)
        first = self.operate("launch", self.plan())
        self.assertFalse(first["usage"]["config_changed"])
        self.assertEqual(first["usage"]["configured"]["model"], self.model)
        self.assertEqual(first["usage"]["comparison"], "unknown")
        self.host.changed["reasoningEffort"] = uid()
        key = self.plan()
        other = self.operate("launch", key)
        self.assertEqual(other["action"], "check")
        self.assertEqual(other["usage"]["comparison"], "unknown")
        self.assertIn(key, self.read()["stopping"])

    def test_pending_wake_survives_connection_loss(self):
        key = self.plan(delegations=1)
        lower = self.plan(parent=key)
        result = self.operate("launch", key)
        self.bind_new_owner()
        self.operate("reconnect", key)
        self.host.fault = "send"
        with self.assertRaises(OSError):
            self.operate("wake", key)
        state = self.read()
        self.digest = state["sha256"]
        self.assertEqual(state["waking"], [key])
        self.assertFalse(state["ready"])
        self.assertIn(lower, state["blocked"])
        self.reject(op="freeze", target="ticket", proof=uid())
        with self.assertRaises(ValueError):
            self.operate("wake", key)
        self.host.changed = dict(status=dict(type="active"))
        check = self.operate("inspect", key)
        self.assertEqual(check["sha256"], state["sha256"])
        self.assertFalse(check["retry"])
        self.assertEqual(check["state"], "active")
        self.assertEqual(check["recorded"], check["latest"]["turn"])
        self.host.changed = {}
        self.storage[result["worker"]]["last"] = uid()
        after = self.operate("inspect", key)
        self.assertNotEqual(after["recorded"], after["latest"]["turn"])
        self.assertFalse(after["retry"])
        self.assertEqual(self.read()["waking"], [key])
        self.apply(op="lost", id=key, reason=uid())
        self.reject(op="resume", id=key, proof=uid(), reason=uid())
        self.apply(op="stopped", id=key, token=result["token"], worker=result["worker"],
                   proof=uid(), stopped=uid(), confirmed=True)
        self.apply(op="resume", id=key, proof=uid(), reason=uid())
        self.assertEqual(self.host.sent, [result["worker"]])

    def test_wake_race(self):
        key = self.plan()
        original = self.operate("launch", key)
        self.bind_new_owner()
        self.operate("reconnect", key)
        barrier = Barrier(2)
        digest = self.digest

        def attempt():
            barrier.wait(timeout=5)
            try:
                return app_server.execute(self.host, self.name, self.sid, digest,
                                          dict(op="wake", id=key, authority=uid()), uid())["receipt"]
            except ValueError:
                return False

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [pool.submit(attempt) for _ in range(2)]
            self.assertEqual(sum(f.result() for f in results), 1)
        self.assertEqual(self.host.sent, [original["worker"]])
        self.assertEqual(self.read()["board"]["usage"]["turns"], 2)

    def test_identity_and_previous_turn_fences(self):
        key = self.plan()
        worker = self.operate("launch", key)["worker"]
        self.bind_new_owner()
        for changed in [dict(sessionId=uid()), dict(parentThreadId=uid()), dict(attachedToThreadId=uid()),
                        dict(id=uid()), dict(ephemeral=True), dict(forkedFromId=uid()), dict(cwd=uid()),
                        dict(projectId=uid()), dict(modelProvider=uid()), dict(status=dict(type="active"))]:
            self.host.changed = changed
            with self.assertRaises(ValueError):
                self.operate("reconnect", key)
        self.host.changed = {}
        self.operate("reconnect", key)
        self.storage[worker]["last"] = uid()
        with self.assertRaises(ValueError):
            self.operate("wake", key)
        self.assertFalse(self.host.sent)
        self.assertFalse(self.host.resumed)

    def test_drift_lost_receipt_and_unknown_costs(self):
        for fault in ("route", "receipt", "metrics"):
            self.host.fault = fault
            key = self.plan(policy=dict(models=[self.model]))
            response = self.operate("launch", key)
            self.assertEqual(response["action"], "check")
            self.assertIn(key, self.read()["unverified" if fault == "metrics" else "stopping"])
            self.reject(op="submit", id=key, token=response["token"], worker=response["worker"],
                        proof=response["proof"], result=uid(), confirmed=True, stopped=uid())
        self.host.billing = False
        key = self.plan()
        result = self.operate("launch", key)
        self.assertEqual(result["action"], "review")
        self.assertIsNone(result["usage"]["route"])
        self.assertFalse(result["usage"]["costs"])
        self.finish(key, result)

    def test_late_usage_replaces_unknown_without_another_turn(self):
        key = self.plan(policy=dict(models=[self.model]), delegations=1)
        self.host.billing = False
        with self.assertRaises(ValueError):
            self.operate("launch", key)
        self.assertFalse(self.host.created)
        self.host.billing = True
        self.host.fault = "metrics"
        initial = self.operate("launch", key)
        child = self.plan(parent=key)
        self.assertTrue(initial["pending_usage"])
        self.assertIn(child, self.read()["blocked"])
        before = self.read()["board"]["usage"]
        self.assertEqual(before["comparison"], dict(unknown=1))
        self.host.fault = None
        measured = self.operate("usage", key)
        self.assertEqual(measured["usage"]["comparison"], "matched")
        self.assertEqual(measured["unverified"], [])
        self.assertEqual(measured["ready"], [child])
        self.assertEqual(self.host.sent, [initial["worker"]])
        with self.assertRaises(ValueError):
            self.operate("usage", key)
        after = self.read()["board"]["usage"]
        self.assertEqual(after["tokens"], before["tokens"])
        self.assertEqual(after["turns"], 1)
        self.assertEqual(after["coverage"]["totalTokens"], 1)
        self.assertEqual(after["coverage"]["estimatedUsageCreditsMicros"], 1)
        self.assertEqual(after["comparison"], dict(matched=1))
        self.apply(op="cancel", id=child, proof=uid(), reason=uid())
        self.finish(key, initial)

    def test_late_drift_does_not_clear_a_stop(self):
        key = self.plan()
        self.host.fault = "metrics"
        result = self.operate("launch", key)
        self.host.billing = False
        with self.assertRaises(ValueError):
            self.operate("usage", key)
        self.host.billing = True
        self.apply(op="pause", id=key, reason=uid())
        self.host.fault = "route"
        result = self.operate("usage", key)
        self.assertIn(key, result["stopping"])
        self.assertEqual(result["usage"]["comparison"], "different")
        self.assertEqual(len(self.host.sent), 1)

    def test_no_approval_or_automatic_resend(self):
        with patch.object(self.host, "send") as send:
            with self.assertRaises(ValueError):
                self.host.request(dict(id=uid(), method=uid()))
            self.assertIn("error", send.call_args.args[0])
            self.assertEqual(self.host.approvals, 1)
        key = self.plan()
        self.operate("launch", key)
        self.bind_new_owner()
        self.operate("reconnect", key)
        self.host.fault = "resume"
        with self.assertRaises(OSError):
            self.operate("wake", key)
        self.digest = self.read()["sha256"]
        with self.assertRaises(ValueError):
            self.operate("wake", key)
        self.assertFalse(self.host.sent)
        self.assertEqual(len(self.host.resumed), 1)

    def pending_transfer(self, *, older=False, updates=(), terminal=(), prior=None):
        key = self.plan()
        self.operate("launch", key)
        self.apply(op="freeze", target="ticket", proof=uid())
        source, target = self.host, Host(self.root, self.project, self.storage)
        self.storage[self.sid] = dict(provider=uid())
        source.child = SimpleNamespace(pid=uid(), poll=lambda: None)
        target.child = SimpleNamespace(pid=uid(), poll=lambda: None)
        turn = uid()
        data = dict(action="handoff", used=1, window=1, observed_at=datetime.now(timezone.utc).isoformat())
        code = handoff.record_hook(self.root, self.sid, 1, data, turn=turn)
        started = int(handoff.timestamp(data["observed_at"]).timestamp()) + int(older)
        meter = SimpleNamespace(turn=turn, started_at=started, feed=lambda *args: None)
        source.turns[self.sid] = dict(meter=meter, watch_hook=True)
        run = dict(eventName="postToolUse", source="project", status="completed", handlerType="command",
                   executionMode="sync", entries=[dict(kind="context", text="--from-hook " + code)])
        args = source, self.sid, self.project, self.name, self.digest, 1
        source.event("hook/completed", dict(threadId=self.sid, turnId=turn, run=run))
        self.assertEqual(handoff.pending(self.root)["action"], "clear")
        if prior:
            source.event("thread/tokenUsage/updated", dict(threadId=self.sid, turnId=turn, tokenUsage=prior))
        self.assertRaises(ValueError, app_server.Transfer, *args, authority="")
        transfer = app_server.Transfer(*args, authority=uid())
        self.assertIsNone(transfer.grant)
        self.assertRaises(ValueError, transfer.bind, target, self.model, [])
        for wrong in (dict(source="user"), dict(executionMode="async"), dict(status="failed"),
                      dict(entries=run["entries"] * 2), dict(sourcePath=uid())):
            source.event("hook/completed", dict(threadId=self.sid, turnId=turn, run=dict(run, **wrong)))
            self.assertIsNone(transfer.grant)
        meter.turn = uid()
        with self.assertRaises(ValueError):
            source.event("hook/completed", dict(threadId=self.sid, turnId=meter.turn, run=run))
        with patch.dict(sys.modules, dispatch=dispatch):
            meter.turn = turn
            source.event("hook/completed", dict(threadId=self.sid, turnId=uid(), run=run))
            self.assertIsNone(transfer.grant)
            if older:
                with self.assertRaisesRegex(ValueError, "turn start"):
                    source.event("hook/completed", dict(threadId=self.sid, turnId=turn, run=run))
                self.assertIsNone(transfer.grant)
                self.assertEqual(handoff.pending(self.root)["action"], "clear")
                return
            if prior:
                with self.assertRaisesRegex(ValueError, "push"):
                    source.event("hook/completed", dict(threadId=self.sid, turnId=turn, run=run))
                self.assertIsNone(transfer.grant)
                self.assertEqual(handoff.pending(self.root)["action"], "clear")
                return
            source.event("hook/completed", dict(threadId=self.sid, turnId=turn, run=run))
            ticket = transfer.grant["ticket"]
            source.event("hook/completed", dict(threadId=self.sid, turnId=turn, run=run))
            self.assertEqual(ticket, transfer.grant["ticket"])
            self.assertRaises(ValueError, app_server.Transfer, *args, authority=uid())
        self.assertRaises(ValueError, transfer.bind, target, self.model, [])
        for method, fields in updates:
            source.event(method, dict(threadId=self.sid, turnId=turn, **fields))
        end = dict(id=turn, status="completed", items=list(terminal))
        source.event("turn/completed", dict(threadId=self.sid, turn=end))
        return key, transfer, target, dict(turn=turn, status="completed")

    def verify_reserved_stop(self, **options):
        _, transfer, target, _ = self.pending_transfer(**options)
        self.assertRaises(ValueError, transfer.bind, target, self.model, [])
        self.assertFalse(target.created or target.sent)
        self.assertEqual(handoff.pending(self.root)["stage"], "reserved")

    def test_compaction_after_signal_stops_before_receiver_creation(self):
        item = dict(type="contextCompaction", id=uid())
        self.verify_reserved_stop(updates=[("item/started", dict(item=item))])

    def test_push_before_freeze_conflicts_with_signal(self):
        self.pending_transfer(prior=dict(last=dict(totalTokens=0), modelContextWindow=1))

    def test_ambiguous_update_after_reservation_prevents_creation(self):
        self.verify_reserved_stop(updates=[("thread/tokenUsage/updated", dict(
            tokenUsage=dict(last=dict(totalTokens=True), modelContextWindow=1)))])

    def test_compaction_reported_only_on_completion_prevents_binding(self):
        self.verify_reserved_stop(terminal=[dict(type="contextCompaction", id=uid())])

    def test_low_then_high_push_cannot_revive_a_reserved_signal(self):
        self.verify_reserved_stop(updates=[("thread/tokenUsage/updated", dict(
            tokenUsage=dict(last=dict(totalTokens=n), modelContextWindow=1))) for n in (0, 1)])

    def test_changed_window_stops_even_when_still_above_threshold(self):
        self.verify_reserved_stop(updates=[("thread/tokenUsage/updated", dict(
            tokenUsage=dict(last=dict(totalTokens=2), modelContextWindow=2)))])

    def test_consistent_push_does_not_create_an_extra_reservation(self):
        _, transfer, target, _ = self.pending_transfer(updates=[("thread/tokenUsage/updated", dict(
            tokenUsage=dict(last=dict(totalTokens=1), modelContextWindow=1)))])
        transfer.bind(target, self.model, [])
        self.assertEqual(len(target.created), 1)
        self.assertEqual(handoff.pending(self.root)["stage"], "bound")

    def test_observation_before_host_start_cannot_reserve_even_with_same_turn_hash(self):
        self.pending_transfer(older=True)

    def test_busy_receiver_is_not_bound_or_sent_input(self):
        _, transfer, target, _ = self.pending_transfer()
        target.changed["status"] = dict(type="active", activeFlags=["waitingOnApproval"])
        with self.assertRaises(ValueError):
            transfer.bind(target, self.model, [])
        self.assertEqual(len(target.created), 1)
        self.assertFalse(target.sent)
        self.assertEqual(handoff.pending(self.root)["stage"], "reserved")

    def test_unavailable_new_worker_gets_no_input(self):
        key = self.plan()
        self.host.changed["canAcceptDirectInput"] = False
        with self.assertRaises(ValueError):
            self.operate("launch", key)
        self.assertEqual(len(self.host.created), 1)
        self.assertFalse(self.host.sent)

    def test_expired_reservation_does_not_create_a_receiver(self):
        _, transfer, target, _ = self.pending_transfer()
        later = handoff.time.time() + handoff.ACCEPT_TTL + 1
        with patch.object(handoff.time, "time", return_value=later):
            self.assertRaises(ValueError, transfer.bind, target, self.model, [])
            self.assertTrue(handoff.pending(self.root)["expired"])
        self.assertFalse(target.created)
        self.assertEqual(handoff.pending(self.root)["stage"], "reserved")

    def test_interrupted_creation_does_not_authorize_another_send(self):
        _, transfer, target, _ = self.pending_transfer()
        rpc = target.rpc

        def lost(method, **params):
            result = rpc(method, **params)
            if method == "thread/start":
                raise OSError("lost response")
            return result

        with patch.object(target, "rpc", lost):
            self.assertRaises(OSError, transfer.bind, target, self.model, [])
        self.assertRaises(ValueError, transfer.bind, target, self.model, [])
        self.assertEqual(len(target.created), 1)
        self.assertFalse(target.sent)
        self.assertEqual(handoff.pending(self.root)["stage"], "reserved")

    def test_bound_but_expired_does_not_start_a_turn(self):
        _, transfer, target, done = self.pending_transfer()
        transfer.bind(target, self.model, [])
        self.host.child.poll = lambda: 0
        later = handoff.time.time() + handoff.ACCEPT_TTL + 1
        with patch.object(handoff.time, "time", return_value=later):
            self.assertRaises(ValueError, transfer.begin, done, uid(), self.effort)
        self.assertFalse(target.sent)
        self.assertEqual(handoff.pending(self.root)["stage"], "bound")

    def test_bound_but_changed_does_not_start_a_turn(self):
        _, transfer, target, done = self.pending_transfer()
        transfer.bind(target, self.model, [])
        self.host.child.poll = lambda: 0
        with (self.root / self.name).open("ab") as stream:
            stream.write(b"\n")
        self.assertRaises(ValueError, transfer.begin, done, uid(), self.effort)
        self.assertFalse(target.sent)
        self.assertEqual(handoff.pending(self.root)["stage"], "bound")

    def test_signal_binding_exit_and_partial_receipt_recovery(self):
        key, transfer, target, done = self.pending_transfer()
        receiver = transfer.bind(target, self.model, [])
        self.assertEqual(len(target.created), 1)
        self.assertRaises(ValueError, transfer.bind, target, self.model, [])
        self.assertRaises(ValueError, transfer.begin, done, uid(), self.effort)
        self.assertFalse(target.sent)
        self.host.child.poll = lambda: 0
        transfer.begin(done, uid(), self.effort)
        self.assertRaises(ValueError, transfer.begin, done, uid(), self.effort)
        self.assertEqual(target.sent, [receiver])
        ticket = transfer.grant["ticket"]
        target.turns[receiver] = dict(meter=SimpleNamespace(turn=uid()))
        self.assertEqual(handoff.update(self.root, receiver, ticket, "accept")["action"], "accepted")
        first = app_server.take_control(target, receiver, ticket, uid())
        again = app_server.take_control(target, receiver, ticket, uid())
        self.assertEqual(first, again)
        self.assertEqual(first[1]["board"]["epoch"], 1)
        self.assertEqual(first[1]["board"]["owner"], receiver)
        self.assertEqual(first[1]["recheck"], [key])
