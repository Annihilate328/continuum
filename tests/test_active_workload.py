"""Temporary records only. Simulated membership, time and approval are not host evidence."""
from pathlib import Path
import json
import os
import sys
import unittest
from unittest.mock import patch
from uuid import uuid4

if __package__:
    from . import test_desktop as fixture
else:
    import test_desktop as fixture

with patch.object(sys,"path",[str(Path(__file__).resolve().parent),*sys.path]),patch.dict(sys.modules):
    import desktop_active_workload as app
    import desktop_chain_workload as chain


class ActiveTest(unittest.TestCase):
    def setUp(self):
        c = self.c = fixture.DesktopTests()
        c.setUp()
        self.addCleanup(c.doCleanups)
        app.handoff.update(c.root,fixture.A,c.ticket,"close",confirmed_stopped=True)
        for p in (patch.object(app,"SIZES",(75,)*4),patch.object(chain,"SIZES",(75,)*4),
                  patch.dict(sys.modules,dispatch=app.dispatch)):
            p.start()
            self.addCleanup(p.stop)
        self.job = "AC-00000001"

    def actors(self, mode="trial"):
        app.setup(self.c.root,self.job,mode,fixture.PROJECT,102)
        lead, worker = (app.Case(self.c.root,self.job,str(uuid4())) for _ in range(2))
        self.assertEqual(lead.start()["action"],"dispatch_once")
        worker.hello()
        with self.assertRaises(ValueError):
            lead.attach(str(uuid4()))
        lead.attach(worker.sid)
        return lead,worker

    def advance(self, source, epoch):
        c = self.c
        source.review(epoch)
        sid = source.sid
        successor = app.Case(c.root,self.job,str(uuid4()))
        c.path = c.path.with_name(f"rollout-2025-02-01T12-00-00-{sid}.jsonl")
        c.sample(82)
        h = app.handoff
        code = h.record_hook(c.root,sid,80,h.check(sid,80,str(c.path),turn="turn"),turn="turn")
        ticket = h.reserve(c.root,sid,source.name,3,{"threshold":80},code)["ticket"]
        with patch.dict(os.environ,CODEX_THREAD_ID=sid):
            body = c.invoke("request","--ticket",ticket,"--limit","3")
        c.sample(85)
        event = dict(c.event, session_id=sid, transcript_path=str(c.path), tool_input=body,
                     tool_use_id=str(uuid4()))
        for name,hook in (("precheck","PreToolUse"),("review","PermissionRequest")):
            result = c.invoke(name,"--strict-review","--limit","3","--audit",
                              data=json.dumps(dict(event,hook_event_name=hook)).encode())
            self.assertEqual(result, None if name=="precheck" else app.desktop.DECISION)
        h.update(c.root,sid,ticket,"bind",successor.sid)
        h.update(c.root,successor.sid,ticket,"accept")
        if epoch == 1:
            with patch.object(os,"_exit",side_effect=SystemExit(73)),self.assertRaises(SystemExit):
                successor.take(ticket,False)
            self.assertTrue(successor.take(ticket,True)["recovered"])
        else:
            successor.take(ticket,False)
        with self.assertRaises(ValueError):
            source.lead(0)
        return successor

    def test_original_worker_survives_three_handoffs(self):
        lead, worker = self.actors()
        for i in range(4):
            if i:
                self.assertEqual(lead.lead(0)["action"],"guided")
            view = worker.listen(0)
            self.assertEqual((view["epoch"],view["owner"]),(i,lead.sid))
            with self.assertRaises(ValueError):
                worker.answer("stale")
            worker.answer(view["reply_id"])
            with self.assertRaises(ValueError):
                worker.answer(view["reply_id"])
            output = lead.lead(0)
            if i<3:
                self.assertEqual(output["action"],"review")
                lead = self.advance(lead,i)
        self.assertEqual(output["action"],"delivered")
        self.assertEqual(output["worker"],worker.sid)
        self.assertEqual(output["seq"],4)
        self.assertEqual(output,lead.lead(0))
        path = self.c.root/(self.job+"-reply-1.json")
        path.write_bytes(b"{}")
        with self.assertRaises((KeyError,ValueError)):
            lead.lead(0)

    def waiting_pair(self):
        lead, worker = self.actors("soak")
        worker.answer("initial")
        lead.lead(0)
        lead = self.advance(lead,0)
        lead.lead(0)
        worker.answer(worker.listen(0)["reply_id"])
        self.assertEqual(lead.lead(0)["next"],"lead")
        self.assertEqual(worker.listen(0)["next"],"listen")
        return lead,worker

    def test_wait_does_not_issue_or_skip_a_challenge(self):
        lead, worker = self.waiting_pair()
        with self.assertRaises(ValueError):
            lead.review(1)

    def test_wait_returns_read_only_and_fresh_call_required(self):
        lead,worker = self.waiting_pair()
        state = lead.read()
        start = app.datetime.fromisoformat(state["board"]["jobs"]["live"]["decisions"][-1]["at"]).timestamp()
        for actor,action in [(lead,"lead"),(worker,"listen")]:
            with self.subTest(action=action),patch.object(app,"time") as clock:
                now = [start+1]
                clock.time.side_effect = clock.monotonic.side_effect = lambda: now[0]
                clock.sleep.side_effect = lambda seconds: now.__setitem__(0,now[0]+seconds)
                outcome = getattr(actor,action)()
                self.assertEqual(outcome["next"],action)
                self.assertEqual(outcome["action"],"waiting")
                self.assertNotIn("sleep_seconds",outcome)
                self.assertEqual(now[0],start+3600)
                self.assertEqual(lead.read()["sha256"],state["sha256"])
                self.assertEqual(lead.delay(state["board"]["jobs"]["live"],1),0)

    def test_expired_guide_stops_all_roles_and_preserves_record(self):
        lead,worker = self.waiting_pair()
        state = lead.read()
        start = app.datetime.fromisoformat(state["board"]["jobs"]["live"]["decisions"][-1]["at"]).timestamp()
        with patch.object(app,"time") as clock:
            clock.time.return_value = start+3900
            self.assertEqual(lead.delay(state["board"]["jobs"]["live"],1),0)
            clock.time.return_value = start+3900.1
            for action in (lead.lead,worker.listen,lead.status,worker.worker_view):
                with self.assertRaises(app.WindowExpired):
                    action()
            clock.sleep.assert_not_called()
        self.assertEqual(lead.read()["sha256"],state["sha256"])

    def test_late_wakeup_cannot_extend_window(self):
        lead,worker = self.waiting_pair()
        state = lead.read()
        start = app.datetime.fromisoformat(state["board"]["jobs"]["live"]["decisions"][-1]["at"]).timestamp()
        with patch.object(app,"time") as clock:
            clock.time.return_value = start+3400
            clock.sleep.side_effect = lambda seconds: setattr(clock.time,"return_value",start+4000)
            clock.monotonic.return_value = 0
            with self.assertRaises(app.WindowExpired):
                lead.lead()
        self.assertEqual(lead.read()["sha256"],state["sha256"])

    def test_delayed_checks_cannot_be_backfilled(self):
        app.validate_gaps([0,3600,7201])
        for stamps in ([0,0,7200], [0,57600,57600], [0,3901], [0,3599]):
            with self.assertRaisesRegex(ValueError, "interrupted"):
                app.validate_gaps(stamps)

    def test_operator_stop_preserves_pending_check_and_blocks_all_roles(self):
        lead,worker = self.waiting_pair()
        state = lead.read()
        path = self.c.root / (self.job+"-stop.json")
        stop = dict(job=self.job, project=lead.spec["project"], request=lead.spec["request"], action="stop")
        path.write_bytes(app.encoded(stop))
        for fn in (lead.lead,worker.listen,lead.status,worker.worker_view,
                   lambda:lead.review(1,0),lambda:lead.save(state,"collect")):
            with self.assertRaises(app.RunStopped):
                fn()
        self.assertEqual(app.digest((self.c.root/lead.name).read_bytes()), state["sha256"])
        self.assertFalse((self.c.root/(self.job+"-delivery.json")).exists())
        path.write_bytes(app.encoded(dict(stop,request=str(uuid4()))))
        with self.assertRaisesRegex(ValueError,"check workspace"):
            lead.read()

    def test_stop_during_wait_prevents_listen_result(self):
        lead,worker = self.waiting_pair()
        pin = lead.read()["sha256"]
        def cancel(seconds):
            app.write_new(self.c.root/(self.job+"-stop.json"),app.encoded(dict(
                job=self.job,project=lead.spec["project"],request=lead.spec["request"],action="stop")))
        with patch.object(app.time,"sleep",side_effect=cancel),self.assertRaises(app.RunStopped):
            worker.listen()
        self.assertEqual(app.digest((self.c.root/lead.name).read_bytes()),pin)

    def test_stop_while_loading_batch_prevents_emission(self):
        lead,worker = self.actors()
        worker.answer("initial")
        self.assertEqual(lead.lead(0)["action"],"review")
        load_rows = app.data
        def cancel(root,spec,i):
            rows = load_rows(root,spec,i)
            app.write_new(root/(self.job+"-stop.json"),app.encoded(dict(
                job=self.job,project=spec["project"],request=spec["request"],action="stop")))
            return rows
        with patch.object(app,"data",side_effect=cancel),patch("builtins.print") as output:
            with self.assertRaises(app.RunStopped):
                lead.review(0,0)
            output.assert_not_called()

    def test_manipulated_receipts_abort_delivery(self):
        lead, worker = self.actors()
        worker.answer("initial")
        lead.lead(0)
        for i in range(3):
            lead = self.advance(lead, i)
            lead.lead(0)
            worker.answer(worker.listen(0)["reply_id"])
            if i != 2:
                lead.lead(0)
        path = self.c.root/(self.job+"-reply-2.json")
        valid = path.read_bytes()
        altered = json.loads(valid)
        del altered["guide"]["proof"]
        path.write_bytes(app.encoded(altered))
        with self.assertRaises(ValueError):
            lead.lead(0)
        self.assertFalse((self.c.root/(self.job+"-delivery.json")).exists())
        bad = json.loads(valid)
        bad["result"]["unverified"] = True
        path.write_bytes(app.encoded(bad))
        with self.assertRaises(ValueError):
            lead.lead(0)
        path.write_bytes(valid)
        self.assertEqual(lead.lead(0)["action"],"delivered")
