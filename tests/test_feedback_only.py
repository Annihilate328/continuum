"""Native worker feedback across simulated controller changes in temporary projects."""
from unittest.mock import patch

if __package__:
    from .test_dispatch import DispatchCase, dispatch, uid
else:
    from test_dispatch import DispatchCase, dispatch, uid


class FeedbackOnlyTests(DispatchCase):
    def enroll(self, **options):
        self.key = self.plan(limit=1)
        self.msg = self.send(self.key)
        self.thread = uid()
        self.apply(op="ack", **self.msg, proof=uid())
        self.apply(op="link", **self.msg, thread=self.thread, proof=uid(), **options)

    def job(self):
        return self.read()["board"]["jobs"][self.key]

    def view(self):
        return dispatch.process(self.root, self.name, self.thread, worker=self.key)

    def post(self, op, sid=None, **changes):
        view = self.view()
        event = {k: view[k] for k in ("id", "token", "seq", "epoch")}
        event.update(op=op, proof=uid())
        if op == "query":
            event.update(problem=uid(), proposal=uid(), tried=uid())
        else:
            event.update(stopped=uid(), confirmed=True)
            if op == "submit":
                event["result"] = uid()
        event.update(changes)
        return dispatch.process(self.root, self.name, sid or self.thread,
                                request=event, post=True)["digest"]

    def collect(self, digest):
        return self.apply(op="collect", id=self.key, digest=digest)

    def transfer(self):
        target = uid()
        self.apply(op="freeze", target=target, proof=uid())
        self.sid = target
        self.apply(op="take", proof=uid())

    def guide(self, question):
        challenge = uid()
        self.apply(op="guide", id=self.key, question_id=question, proof=uid(), reason=challenge)
        view = self.view()
        self.assertEqual((view["owner"], view["guidance"]["reason"]), (self.sid, challenge))
        return view["guidance"]["reply_id"]

    def test_worker_rereads_when_collect_crosses_snapshot(self):
        self.enroll(feedback_only=True)
        digest = self.post("query")
        waiting = dispatch.feedback.waiting
        crossed = False
        def collect_between_reads(*args, **kwargs):
            nonlocal crossed
            if not crossed:
                crossed = True
                self.collect(digest)
            return waiting(*args, **kwargs)
        with patch.object(dispatch.feedback, "waiting", side_effect=collect_between_reads):
            view = self.view()
        self.assertEqual(view["seq"], 2)
        self.assertTrue(view["paused"])
        self.assertTrue(view["waiting"])

    def test_only_native_accepts_a_boolean_and_opt_out_preserves_direct_reporting(self):
        key = self.plan()
        msg = self.send(key)
        self.apply(op="ack", **msg, proof=uid())
        for bad in (1, 0, "true", None, [], {}):
            self.reject(op="link", **msg, proof=uid(), thread=uid(), feedback_only=bad)
        self.apply(op="link", **msg, thread=uid(), proof=uid(), feedback_only=False)
        self.apply(op="submit", **msg, result=uid(), confirmed=True, proof=uid(), stopped=uid())
        self.assertNotIn("receipts", self.read()["board"]["jobs"][key]["run"])
        other = self.plan()
        run = self.apply(op="launch", id=other, channel="desktop", authority=uid())
        msg = dict(id=other, token=run["token"], worker=uid())
        self.apply(op="bind", **msg)
        self.apply(op="ack", **msg, proof=uid())
        for value in (True, False):
            self.reject(op="link", **msg, proof=uid(), thread=msg["worker"], feedback_only=value)

    def test_each_new_owner_guides_the_same_attempt_and_only_the_worker_can_deliver(self):
        self.enroll(feedback_only=True)
        result = uid()
        submit = dict(op="submit", **self.msg, result=result, confirmed=True, proof=uid(), stopped=uid())
        self.reject(**submit)
        receipts = []
        reply = None
        for epoch in range(3):
            posted = self.post("query", proof=result, **({"reply_to": reply} if epoch else {}))
            self.reject(op="collect", id=self.key, digest=uid())
            self.collect(posted)
            self.reject(op="collect", id=self.key, digest=posted)
            question = self.job()["query"]["question_id"]
            receipts.append(dict(op="query", seq=epoch + 1, epoch=epoch,
                                 digest=posted, thread=self.thread))
            self.assertEqual(self.job()["run"]["receipts"], receipts)
            self.transfer()
            self.assertTrue(self.view()["paused"])
            reply = self.guide(question)
            self.assertEqual(self.view()["epoch"], epoch + 1)
            result = self.view()["guidance"]["reason"]
        self.reject(**dict(submit, result=result, reply_to=reply))
        self.reject(op="link", **self.msg, thread=uid(), proof=uid(), feedback_only=False)
        for change in (dict(sid=self.sid), dict(sid=uid()), dict(token=uid()), dict(seq=3),
                       dict(epoch=2), dict(reply_to=uid()), dict(thread=self.thread), dict(confirmed=False)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.post("submit", **dict(dict(reply_to=reply), **change))
        digest = self.post("submit", result=result, reply_to=reply)
        self.collect(digest)
        receipts.append(dict(op="submit", seq=4, epoch=3, digest=digest, thread=self.thread))
        self.apply(op="accept", id=self.key, reason=uid(), proof=uid())
        job = self.job()
        run = job["run"]
        self.assertEqual((job["state"], job["attempts"], run["token"], run["worker"]),
                         ("accepted", 1, self.msg["token"], self.msg["worker"]))
        self.assertEqual(run["receipts"], receipts)
        self.assertEqual((run["report"]["result"], run["report"]["reply_to"]), (result, reply))

    def test_frozen_or_unconfirmed_grant_blocks_new_work(self):
        self.enroll(feedback_only=True)
        owner, target = self.sid, uid()
        self.apply(op="freeze", target="ticket", proof=uid())
        ticket = self.reserve()["ticket"]
        dispatch.handoff.update(self.root, owner, ticket, "bind", target)
        for op in ("query", "submit"):
            with self.assertRaises(ValueError):
                self.post(op)
        self.sid = target
        dispatch.handoff.update(self.root, target, ticket, "accept")
        self.apply(op="take", proof=uid(), ticket=ticket)
        for op in ("query", "submit"):
            with self.assertRaises(ValueError):
                self.post(op)
        self.apply(op="reconnect", **self.msg, proof=uid())
        self.collect(self.post("query"))
        answer = self.guide(self.job()["query"]["question_id"])
        self.transfer()
        with self.assertRaises(ValueError):
            self.post("query")
        reply = self.guide(answer)
        with self.assertRaises(ValueError):
            self.post("submit", reply_to=answer)
        self.collect(self.post("submit", reply_to=reply))
        self.assertEqual([r["epoch"] for r in self.job()["run"]["receipts"]], [1, 2])

    def test_queued_feedback_keeps_original_epoch_and_survives_interrupted_cleanup(self):
        self.enroll(feedback_only=True)
        question = self.post("query")
        self.transfer()
        self.collect(question)
        reply = self.guide(self.job()["query"]["question_id"])
        completed = self.post("submit", reply_to=reply)
        self.transfer()
        self.reject(op="guide", id=self.key, question_id=reply, proof=uid(), reason=uid())
        with patch.object(dispatch.feedback, "consumed", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.collect(completed)
        self.digest = self.read()["sha256"]
        self.reject(op="collect", id=self.key, digest=completed)
        run = self.job()["run"]
        self.assertEqual([(x["epoch"], x["digest"]) for x in run["receipts"]],
                         [(0, question), (1, completed)])
        self.assertEqual((run["received_epoch"], run["seq"]), (1, 2))

    def test_stop_preempts_queued_query_and_result_but_can_still_be_confirmed(self):
        for op in ("query", "submit"):
            with self.subTest(op=op):
                self.enroll(feedback_only=True)
                pending = self.post(op)
                self.apply(op="pause", id=self.key, reason=uid())
                state = self.collect(pending)
                self.assertEqual(state["stopping"], [self.key])
                self.assertNotIn(self.key, state["questions"])
                self.reject(op="accept", id=self.key, proof=uid(), reason=uid())
                for refused in ("query", "submit"):
                    with self.assertRaises(ValueError):
                        self.post(refused)
                self.collect(self.post("stopped"))
                self.assertEqual(self.job()["state"], "paused")
                self.assertEqual([r["op"] for r in self.job()["run"]["receipts"]], [op, "stopped"])

    def test_strict_stop_and_fault_need_worker_evidence(self):
        self.enroll(feedback_only=True)
        self.apply(op="pause", id=self.key, reason=uid())
        for op, extra in (("stopped", {}), ("issue", dict(problem=uid(), tried=uid(), proposal=uid()))):
            self.reject(op=op, **self.msg, proof=uid(), confirmed=True, stopped=uid(), **extra)
        self.reject(op="cancel", id=self.key, proof=uid(), reason=uid())
        self.collect(self.post("stopped"))
        self.assertEqual(self.job()["state"], "paused")

    def test_repeated_queries_must_answer_the_current_decision(self):
        self.enroll(feedback_only=True)
        self.collect(self.post("query"))
        first = self.guide(self.job()["query"]["question_id"])
        self.collect(self.post("query",reply_to=first))
        second = self.guide(self.job()["query"]["question_id"])
        for bad in ({}, {"reply_to": first}):
            with self.assertRaises(ValueError):
                self.post("query", **bad)
        self.collect(self.post("query",reply_to=second))
        self.assertEqual(self.job()["query"]["reply_to"], second)
