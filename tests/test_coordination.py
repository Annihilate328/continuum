"""Exercise branch planning, resource selection and local feedback with transient identities."""
import hashlib
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

if __package__:
    from .test_dispatch import DispatchCase, SCRIPTS, dispatch, uid
else:
    from test_dispatch import DispatchCase, SCRIPTS, dispatch, uid


def choice(model=None, tools=None):
    return dict(model=model or uid(), effort=uid(), tools=tools or [], basis=uid())


class BranchTests(DispatchCase):
    def test_concurrent_snapshot_retries_do_not_repeat_a_dispatch(self):
        key = self.plan()
        original = dispatch.handoff.read_checkpoint
        reads = [ValueError("checkpoint replaced"), ValueError("checkpoint changed")]
        def read(root, name):
            if reads:
                raise reads.pop()
            return original(root, name)
        with patch.object(dispatch.handoff, "read_checkpoint", side_effect=read):
            result = self.apply(op="launch", id=key, channel="native")
        self.assertEqual((result["action"], self.read()["board"]["jobs"][key]["attempts"]),
                         ("dispatch_once", 1))

    def test_windows_rename_rechecks_the_old_digest_before_retry(self):
        if os.name != "nt":
            return
        attempt = PermissionError("busy")
        with patch.object(type(self.file), "replace", side_effect=attempt) as rename, \
                patch.object(dispatch.handoff, "fingerprint", side_effect=[
                    (self.name, self.digest), (self.name, uid())]):
            with self.assertRaisesRegex(ValueError, "changed"):
                self.plan()
        self.assertEqual(rename.call_count, 1)
        self.assertEqual(self.file.read_bytes(), self.original)

    def test_descendants_and_retries_share_ancestor_budget(self):
        path = uid()
        top = self.plan(writes=[path], delegations=2)
        mid = self.plan(parent=top, writes=[path + "/" + uid()], delegations=5)
        last = self.plan(parent=mid)
        self.reject(op="launch", id=mid, channel="native", grant=uid())
        top_msg = self.send(top)
        self.apply(op="ack", **top_msg, proof=uid())
        self.reject(op="launch", id=mid, channel="native")
        self.reject(op="launch", id=mid, channel="native", grant=uid(), manager_token=uid())
        mid_msg = self.send(mid, grant=uid(), manager_token=top_msg["token"])
        self.apply(op="ack", **mid_msg, proof=uid())
        last_msg = self.send(last, grant=uid(), manager_token=mid_msg["token"])
        for msg in (mid_msg, top_msg):
            self.reject(op="submit", **msg, result=uid(), proof=uid(), confirmed=True, stopped=uid())
        self.apply(op="stopped", **last_msg, confirmed=True, proof=uid(), stopped=uid())
        result = self.apply(op="resume", id=last, reason=uid(), proof=uid())
        self.assertIn("budget:" + top, result["blocked"][last])
        self.reject(op="launch", id=last, channel="native", grant=uid(), manager_token=mid_msg["token"],
                    route="new", reason=uid())
        self.apply(op="cancel", id=last, reason=uid(), proof=uid())
        for msg in (mid_msg, top_msg):
            self.apply(op="submit", **msg, result=uid(), proof=uid(), confirmed=True, stopped=uid())
            self.apply(op="accept", id=msg["id"], reason=uid(), proof=uid())
        self.assertFalse(self.read()["live"])

    def test_tree_rejects_cycles_conflicts_and_scope_expansion(self):
        from_types = dict(goal=uid(), inputs=uid(), check=uid(), limits=uid(), limit=1)
        def deny(parent, needs=None, writes=None):
            self.reject(op="plan", id=uid(), parent=parent, needs=needs or [], writes=writes or [], **from_types)
        path = uid()
        root = self.plan(delegations=4, writes=[path])
        child = self.plan(parent=root, writes=[path], delegations=2)
        dependent = self.plan(needs=[root])
        deny(root, writes=[path + uid()])
        deny(child, [dependent])
        deny(root, [root])
        deny(dependent)
        leaf = self.plan(parent=child, writes=[path + "/" + uid()])
        peer = self.plan(parent=root, writes=[path])
        parent = self.send(root)
        self.apply(op="ack", **parent, proof=uid())
        token = parent["token"]
        msg = self.send(child, grant=uid(), manager_token=token)
        self.apply(op="ack", **msg, proof=uid())
        self.reject(op="launch", id=peer, channel="native", grant=uid(), manager_token=token)
        self.send(leaf, grant=uid(), manager_token=msg["token"])
        result = self.apply(op="lost", id=root, reason=uid())
        self.assertCountEqual(result["stopping"], [root, child, leaf])
        self.assertEqual(result["lost"], [root])
        self.reject(op="cancel", id=root, reason=uid(), proof=uid())
        self.reject(op="launch", id=peer, channel="native", grant=uid(), manager_token=token)

    def test_local_hold_reaches_read_only_children(self):
        root = self.plan(delegations=1)
        child = self.plan(parent=root)
        manager = self.send(root)
        self.apply(op="ack", **manager, proof=uid())
        self.send(child, grant=uid(), manager_token=manager["token"])
        result = self.apply(op="ask", id=root, scope="local", question=uid())
        self.assertCountEqual(result["stopping"], [root, child])
        self.apply(op="stopped", **manager, proof=uid(), stopped=uid(), confirmed=True)
        self.reject(op="answer", id=root, question_id=result["question_id"],
                    answer=uid(), source=uid(), outcome="cancel")

    def test_choice_preference_cannot_expand_hard_limits(self):
        model, tool = uid(), uid()
        a, b, c = choice(), choice(model, [tool]), choice(model, [uid()])
        self.apply(op="configure", policy=dict(models=[model], tools=[tool]),
                   lead=dict(prefer=[a["model"]]), candidates=[b, a], proof=uid())
        self.assertEqual(self.read()["board"]["selection"], a)
        key = self.plan(policy=dict(prefer=[a["model"]], efforts=[b["effort"]]))
        self.reject(op="launch", id=key, channel="native", candidates=[a, c])
        self.reject(op="launch", id=key, channel="native")
        result = self.apply(op="launch", id=key, channel="native", candidates=[c, a, b])
        self.assertEqual(result["requested"], b)
        msg = dict(id=key, token=result["token"], worker=uid())
        self.apply(op="bind", **msg)
        self.assertNotIn("observed", self.read()["board"]["jobs"][key]["run"])
        self.reject(op="configure", policy={}, lead={}, proof=uid())
        self.assertTrue(self.apply(op="observe", **msg, model=model, effort=b["effort"],
                                   proof=uid())["matches"])
        drift = self.apply(op="observe", **msg, model=model, effort=uid(), proof=uid())
        self.assertEqual((drift["matches"], drift["stopping"]), (False, [key]))

    def test_policy_hierarchy_and_handoff(self):
        a, b = choice(), choice()
        parent = self.plan(policy=dict(tools=[], models=[a["model"]]), delegations=3)
        sub = self.plan(parent=parent, policy=dict(prefer=[b["model"]]))
        target = uid()
        self.apply(op="freeze", target=target, proof=uid())
        self.sid = target
        self.apply(op="take", proof=uid())
        manager = self.send(parent, candidates=[a])
        self.apply(op="ack", **manager, proof=uid())
        for bad in (b, dict(a, tools=[uid()]), dict(a, basis=" ")):
            self.reject(op="launch", id=sub, channel="native", candidates=[bad], grant=uid(),
                        manager_token=manager["token"])
        result = self.apply(op="launch", id=sub, channel="native", candidates=[b, a], grant=uid(),
                            manager_token=manager["token"])
        self.assertEqual(result["requested"], a)
        self.assertEqual(result["manager_token"], manager["token"])

    def test_all_hold_can_end_a_stopped_branch_on_explicit_answer(self):
        top = self.plan(delegations=2)
        child = self.plan(parent=top)
        other = self.plan()
        root = self.send(top)
        self.apply(op="ack", **root, proof=uid())
        sub = self.send(child, grant=uid(), manager_token=root["token"])
        asked = self.apply(op="ask", id=top, scope="all", question=uid())
        answer = dict(op="answer", id=top, question_id=asked["question_id"], outcome="cancel",
                      source=uid(), answer=uid())
        for msg in (root, sub):
            self.reject(**answer)
            self.apply(op="stopped", **msg, confirmed=True, proof=uid(), stopped=uid())
        result = self.apply(**answer)
        self.assertEqual(result["ready"], [other])
        self.assertEqual(self.read()["board"]["jobs"][child]["cancelled_by"], asked["question_id"])

    def test_parent_relinquishes_paths_until_child_is_closed(self):
        base, thread = uid(), uid()
        path = base + "/" + uid()
        top = self.plan(delegations=1, writes=[base])
        child = self.plan(parent=top, writes=[path])
        root = self.send(top)
        self.apply(op="ack", **root, proof=uid())
        self.apply(op="link", **root, thread=thread, proof=uid())
        def reserved():
            return dispatch.process(self.root, self.name, thread, worker=top)["reserved"]
        self.assertFalse(reserved())
        sub = self.send(child, grant=uid(), manager_token=root["token"])
        self.assertEqual(reserved(), [path])
        self.apply(op="stopped", **sub, confirmed=True, proof=uid(), stopped=uid())
        self.assertEqual(reserved(), [path])
        self.apply(op="cancel", id=child, reason=uid(), proof=uid())
        self.assertFalse(reserved())

    def test_hard_controller_constraints_rechecked_after_take_with_live_worker(self):
        a, b = choice(), choice()
        self.apply(op="configure", policy={}, lead=dict(models=[a["model"]]),
                   candidates=[b, a], proof=uid())
        key = self.plan()
        self.assertEqual(self.read()["ready"], [])
        self.reject(op="launch", id=key, channel="native")
        verify = dict(op="check_lead", model=a["model"], effort=a["effort"], proof=uid())
        self.assertTrue(self.apply(**verify)["matches"])
        msg = self.send(key)
        self.apply(op="ack", **msg, proof=uid())
        self.apply(op="link", **msg, thread=uid(), proof=uid())
        target = uid()
        self.apply(op="freeze", target=target, proof=uid())
        self.sid = target
        self.assertTrue(self.apply(op="take", proof=uid())["check_lead"])
        self.assertNotIn("actual_lead", self.read()["board"])
        self.assertFalse(self.apply(**dict(verify, model=b["model"]))["matches"])
        self.reject(op="reconnect", **msg, proof=uid())
        self.reject(**dict(verify, candidates=[b]))
        self.apply(**dict(verify, proof=uid(), candidates=[a]))
        self.apply(op="reconnect", **msg, proof=uid())
        self.apply(op="submit", **msg, result=uid(), proof=uid(), confirmed=True, stopped=uid())
        self.apply(op="accept", id=key, proof=uid(), reason=uid())

    def test_hard_worker_constraints_require_observation_and_drift_cannot_be_erased(self):
        for mismatch in (False, True):
            route = choice()
            key = self.plan(policy=dict(models=[route["model"]]))
            msg = self.send(key, candidates=[route])
            self.apply(op="submit", **msg, confirmed=True, result=uid(), proof=uid(), stopped=uid())
            accept = dict(op="accept", id=key, proof=uid(), reason=uid())
            self.reject(**accept)
            observe = dict(op="observe", **msg, model=route["model"], effort=route["effort"], proof=uid())
            if mismatch:
                self.apply(**dict(observe, model=uid()))
            self.apply(**observe)
            if mismatch:
                self.reject(**accept)
            else:
                self.apply(**accept)

    def test_specific_preferences_and_native_continuation(self):
        a, b = choice(), choice()
        self.apply(op="configure", lead=dict(prefer=[uid()]), policy=dict(prefer=[a["model"]]),
                   proof=uid())
        key = self.plan(policy=dict(prefer=[b["model"]]))
        msg = self.send(key, candidates=[a, b])
        self.assertEqual(self.read()["board"]["jobs"][key]["run"]["requested"], b)
        self.apply(op="stopped", **msg, confirmed=True, proof=uid(), stopped=uid())
        self.apply(op="resume", id=key, proof=uid(), reason=uid())
        retry = dict(op="launch", id=key, channel="native", route="continue", reason=uid())
        self.reject(**retry, candidates=[a])
        self.assertEqual(self.apply(**retry)["requested"], b)


class FeedbackTests(DispatchCase):
    def setUp(self):
        super().setUp()
        self.key = self.plan()
        self.thread = uid()
        self.msg = self.send(self.key)
        self.apply(op="ack", **self.msg, proof=uid())
        self.apply(op="link", **self.msg, thread=self.thread, proof=uid())

    def view(self, sid=None):
        return dispatch.process(self.root, self.name, sid or self.thread, worker=self.key)

    def post(self, op="query", sid=None, **extra):
        details = self.view()
        event = dict(op=op, **{k: details[k] for k in ("epoch", "id", "token", "seq")})
        if op == "query":
            event.update(problem=uid(), tried=uid(), proposal=uid(), proof=uid())
        else:
            event.update(proof=uid(), confirmed=True, stopped=uid())
        event.update(extra)
        return dispatch.process(self.root, self.name, sid or self.thread, request=event, post=True)

    def inspect(self):
        return dispatch.process(self.root, self.name, self.sid)

    def collect(self):
        return self.apply(op="collect", id=self.key, digest=self.inspect()["inbox"][self.key])

    def guide(self):
        result = self.collect()
        self.assertEqual(result["questions"], [self.key])
        question = self.read()["board"]["jobs"][self.key]["query"]["question_id"]
        self.reject(op="guide", id=self.key, question_id=uid(), proof=uid(), reason=uid())
        self.apply(op="guide", id=self.key, question_id=question, proof=uid(), reason=uid())
        self.reject(op="guide", id=self.key, question_id=question, proof=uid(), reason=uid())
        return self.view()["guidance"]

    def test_live_worker_posts_during_ticket_handoff_and_gets_new_ruling(self):
        owner, target = self.sid, uid()
        frozen = self.apply(op="freeze", target="ticket", proof=uid())
        ticket = self.reserve()["ticket"]
        dispatch.handoff.update(self.root, owner, ticket, "bind", target)
        posted = self.post()
        self.assertEqual(hashlib.sha256(self.file.read_bytes()).hexdigest(), frozen["sha256"])
        self.assertTrue(self.view()["paused"])
        self.assertEqual(self.inspect()["inbox"], {})
        self.reject(op="collect", id=self.key, digest=posted["digest"])
        self.sid = target
        dispatch.handoff.update(self.root, target, ticket, "accept")
        self.apply(op="take", ticket=ticket, proof=uid())
        self.assertEqual(self.inspect()["inbox"], {self.key: posted["digest"]})
        self.reject(op="collect", id=self.key, digest=uid())
        reply = self.guide()
        self.assertEqual(reply["epoch"], 1)
        self.assertEqual(self.inspect()["inbox"], {})
        self.reject(op="collect", id=self.key, digest=posted["digest"])
        with self.assertRaises(ValueError):
            self.post("submit", result=uid(), reply_to=uid())
        self.post("submit", result=uid(), reply_to=reply["reply_id"])
        self.collect()
        self.apply(op="accept", id=self.key, proof=uid(), reason=uid())
        job = self.read()["board"]["jobs"][self.key]
        self.assertEqual((job["state"], job["attempts"], job["run"]["thread"]),
                         ("accepted", 1, self.thread))
        self.assertEqual(job["run"]["received_epoch"], 1)
        self.assertEqual(job["run"]["report"]["reply_to"], reply["reply_id"])

    def test_wrong_identity_stale_sequence_and_cross_job_messages(self):
        for bad in (dict(sid=uid()), dict(token=uid()), dict(seq=2), dict(epoch=1),
                    dict(thread=uid()), dict(op="guide"), dict(proof=uid() * 240)):
            with self.subTest(bad=list(bad)), self.assertRaises(ValueError):
                self.post(**bad)
        self.assertFalse(self.inspect()["inbox"])
        other = self.send(self.plan())
        self.apply(op="ack", **other, proof=uid())
        self.reject(op="link", **other, thread=self.thread, proof=uid())

    def test_competing_feedback_and_interrupted_collection(self):
        barrier = Barrier(3)
        def attempt(_):
            barrier.wait(timeout=5)
            try:
                return self.post()["digest"]
            except ValueError:
                return None
        with ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(attempt, range(3)))
        self.assertEqual(results.count(None), 2)
        original = self.inspect()["inbox"]
        with patch.object(type(self.file), "replace", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.collect()
        self.assertEqual(self.inspect()["inbox"], original)
        with patch.object(dispatch.feedback, "consumed", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.collect()
        self.digest = self.read()["sha256"]
        self.assertFalse(self.inspect()["inbox"])
        self.post("stopped")
        self.collect()
        self.assertEqual(self.read()["unresolved"][self.key], "paused")

    def test_human_hold_old_controller_and_lost_worker(self):
        self.post()
        self.collect()
        q = self.read()["board"]["jobs"][self.key]["query"]["question_id"]
        human = self.apply(op="ask", id=self.key, scope="local", question=uid())
        self.reject(op="guide", id=self.key, question_id=q, proof=uid(), reason=uid())
        self.apply(op="answer", id=self.key, question_id=human["question_id"],
                   answer=uid(), source=uid(), outcome="return")
        self.apply(op="lost", id=self.key, reason=uid())
        self.assertTrue(self.view()["paused"])
        self.reject(op="launch", id=self.key, channel="native", route="new", reason=uid())
        self.reject(op="cancel", id=self.key, reason=uid(), proof=uid())
        self.post("stopped")
        self.collect()
        self.apply(op="resume", id=self.key, reason=uid(), proof=uid())
        self.send(self.key, route="new", reason=uid())

    def test_successor_cannot_take_back_a_lost_scope_without_stop_evidence(self):
        target = uid()
        self.apply(op="lost", id=self.key, reason=uid())
        self.apply(op="freeze", target=target, proof=uid())
        self.sid = target
        self.apply(op="take", proof=uid())
        launch = dict(op="launch", id=self.key, reason=uid(), route="new", channel="self")
        self.reject(**launch)
        self.reject(op="resume", id=self.key, reason=uid(), proof=uid())
        self.post("stopped")
        self.reject(**launch)
        self.collect()
        self.apply(op="resume", id=self.key, reason=uid(), proof=uid())
        self.reject(**dict(launch, route="self"))
        self.reject(**dict(launch, route="continue"))
        self.assertEqual(self.read()["board"]["jobs"][self.key]["attempts"], 1)
        run = self.apply(**launch)
        self.assertEqual(run["worker"], target)
        self.assertNotEqual(run["token"], self.msg["token"])
        self.reject(op="submit", **self.msg, result=uid(), proof=uid(), stopped=uid(), confirmed=True)
        self.apply(op="submit", id=self.key, token=run["token"], worker=target, result=uid(),
                   proof=uid(), stopped=uid(), confirmed=True)
        self.apply(op="accept", id=self.key, reason=uid(), proof=uid())
        job = self.read()["board"]["jobs"][self.key]
        self.assertEqual((job["attempts"], job["previous"]["token"]), (2, self.msg["token"]))

    def test_old_ruling_hidden_after_control_changes(self):
        self.post()
        self.guide()
        target = uid()
        self.apply(op="freeze", target=target, proof=uid())
        self.assertIsNone(self.view()["guidance"])
        self.sid = target
        self.apply(op="take", proof=uid())
        self.assertIsNone(self.view()["guidance"])
        self.post()
        self.assertEqual(self.guide()["epoch"], 1)

    def test_queued_question_cannot_prevent_stop_confirmation(self):
        sent = self.post()
        self.assertEqual(self.view()["pending"], sent["digest"])
        self.apply(op="pause", id=self.key, reason=uid())
        self.reject(op="stopped", **self.msg, confirmed=True, proof=uid(), stopped=uid())
        self.assertFalse(self.collect()["questions"])
        self.assertTrue(self.view()["stopping"])
        with self.assertRaises(ValueError):
            self.post()
        self.post("stopped")
        self.assertEqual(self.collect()["unresolved"], {self.key: "paused"})
        self.assertFalse(self.inspect()["inbox"])

    def test_parent_completion_wins_against_uncollected_new_delegation(self):
        parent = self.plan(delegations=2)
        msg = self.send(parent)
        self.apply(op="ack", **msg, proof=uid())
        sid = uid()
        self.apply(op="link", **msg, thread=sid, proof=uid())
        v = dispatch.process(self.root, self.name, sid, worker=parent)
        event = {k: v[k] for k in ("epoch", "id", "seq", "token")}
        event.update(op="submit", result=uid(), proof=uid(), stopped=uid(), confirmed=True)
        posted = dispatch.process(self.root, self.name, sid, request=event, post=True)
        self.reject(op="plan", id=uid(), goal=uid(), inputs=uid(), limits=uid(),
                    check=uid(), needs=[], writes=[], limit=1, parent=parent)
        self.apply(op="collect", id=parent, digest=posted["digest"])
        self.assertEqual(self.inspect()["unresolved"], {parent: "review"})

    def test_delayed_post_rechecks_new_owner_and_leaves_no_orphan(self):
        original = dispatch.feedback.post
        def delayed(*args):
            target = uid()
            self.apply(op="freeze", target=target, proof=uid())
            self.sid = target
            self.apply(op="take", proof=uid())
            return original(*args)
        with patch.object(dispatch.feedback, "post", side_effect=delayed):
            with self.assertRaisesRegex(ValueError, "refresh controller"):
                self.post()
        self.assertFalse(self.inspect()["inbox"])
        self.post()
        self.assertEqual(self.collect()["questions"], [self.key])

    def test_delayed_post_accepts_unrelated_owner_edit(self):
        original = dispatch.feedback.post
        def delayed(*args):
            self.plan()
            return original(*args)
        with patch.object(dispatch.feedback, "post", side_effect=delayed):
            self.post()
        self.assertEqual(self.collect()["questions"], [self.key])

    def test_previously_queued_stop_blocks_child_launch(self):
        parent = self.plan(delegations=2)
        child = self.plan(parent=parent)
        msg = self.send(parent)
        self.apply(op="ack", **msg, proof=uid())
        sid = uid()
        self.apply(op="link", **msg, thread=sid, proof=uid())
        event = dict(id=parent, token=msg["token"], op="stopped", epoch=0, seq=1,
                     confirmed=True, stopped=uid(), proof=uid())
        dispatch.process(self.root, self.name, sid, request=event, post=True)
        self.reject(op="launch", id=child, channel="native", manager_token=msg["token"], grant=uid())
        self.assertEqual(self.inspect()["board"]["jobs"][child]["attempts"], 0)

    def test_controller_reporting_cannot_bypass_outstanding_question(self):
        submit = dict(op="submit", **self.msg, result=uid(), confirmed=True, proof=uid(), stopped=uid())
        self.post()
        self.reject(**submit)
        self.collect()
        self.reject(**submit)
        q = self.read()["board"]["jobs"][self.key]["query"]["question_id"]
        self.apply(op="guide", id=self.key, question_id=q, reason=uid(), proof=uid())
        self.reject(**submit)
        reply = self.view()["guidance"]["reply_id"]
        self.reject(**submit, reply_to=uid())
        self.apply(**submit, reply_to=reply)

    def test_handoff_reissues_unseen_decision_without_relaunch(self):
        self.post()
        old = self.guide()
        target = uid()
        self.reject(op="freeze", target=self.thread, proof=uid())
        self.apply(op="freeze", target=target, proof=uid())
        self.sid = target
        self.assertEqual(self.apply(op="take", proof=uid())["recheck"], [self.key])
        self.reject(op="reconnect", **self.msg, proof=uid())
        with self.assertRaises(ValueError):
            self.post("submit", result=uid(), reply_to=old["reply_id"])
        self.apply(op="guide", id=self.key, question_id=old["reply_id"], reason=uid(), proof=uid())
        new = self.view()["guidance"]
        self.assertNotEqual(old["reply_id"], new["reply_id"])
        self.post("submit", result=uid(), reply_to=new["reply_id"])
        self.assertEqual(self.collect()["unresolved"], {self.key: "review"})
        self.assertEqual(self.read()["board"]["jobs"][self.key]["attempts"], 1)

    def test_take_is_not_permission_for_a_worker_to_resume(self):
        target = uid()
        self.apply(op="freeze", target=target, proof=uid())
        self.sid = target
        taken = self.apply(op="take", proof=uid())
        self.assertEqual(taken["recheck"], [self.key])
        self.assertTrue(self.view()["paused"])
        with self.assertRaises(ValueError):
            self.post("submit", result=uid())
        self.reject(op="reconnect", **dict(self.msg, token=uid()), proof=uid())
        self.apply(op="reconnect", **self.msg, proof=uid())
        self.reject(op="reconnect", **self.msg, proof=uid())
        self.assertFalse(self.view()["paused"])
        self.post("submit", result=uid())
        self.assertEqual(self.collect()["unresolved"], {self.key: "review"})

    def test_queued_completion_retained_as_evidence_after_take(self):
        self.post()
        old = self.guide()
        self.post("submit", result=uid(), reply_to=old["reply_id"])
        target = uid()
        self.apply(op="freeze", target=target, proof=uid())
        self.sid = target
        self.apply(op="take", proof=uid())
        self.reject(op="guide", id=self.key, question_id=old["reply_id"], reason=uid(), proof=uid())
        self.assertEqual(self.collect()["unresolved"], {self.key: "review"})
        self.assertEqual(self.read()["board"]["jobs"][self.key]["run"]["received_epoch"], 0)

    def test_cli_bridge_uses_real_environment_boundary(self):
        argv = [sys.executable, "-B", "-I", "-S", SCRIPTS / "dispatch.py", self.name]
        def run(*flags, event=None):
            proc = subprocess.run([*argv, *flags], cwd=self.root, capture_output=True,
                                  input=json.dumps(event).encode(), timeout=15,
                                  env=dict(os.environ, CODEX_THREAD_ID=self.thread))
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            return json.loads(proc.stdout)
        view = run("--worker", self.key)
        self.assertNotIn("jobs", view)
        event = {k: view[k] for k in ("epoch", "id", "token", "seq")}
        event.update(op="submit", result=uid(), proof=uid(), stopped=uid(), confirmed=True)
        posted = run("--post", event=event)
        self.assertEqual(posted["digest"], self.inspect()["inbox"][self.key])
        self.collect()
