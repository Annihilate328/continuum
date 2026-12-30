"""Offline exercise of the health study with simulated time. Never a live soak pass."""
from contextlib import redirect_stdout
from io import BytesIO, StringIO
from datetime import datetime
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, call, patch
from uuid import uuid4

if __package__:
    from . import test_active_workload as legacy
else:
    import test_active_workload as legacy

sys.path.insert(0,str(Path(__file__).resolve().parent))
import console_soak as health
app = legacy.app


class HealthTest(unittest.TestCase):
    def setUp(self):
        self.original = legacy.ActiveTest()
        self.original.setUp()
        self.addCleanup(self.original.doCleanups)
        self.c = self.original.c
        self.job = self.original.job
        self.root = self.c.root
        self.clock = 1800000000.0
        self.n = 0
        self.prior = None
        health.prepare(self.root,self.job,legacy.fixture.PROJECT,app.handoff,app.write_new,app.encoded)
        self.lead,self.worker = (app.Case(self.root,self.job,str(uuid4())) for _ in range(2))
        for module in (health, app):
            timer=patch.object(module,'time',wraps=module.time)
            fake=timer.start()
            fake.time.side_effect=lambda: self.clock
            self.addCleanup(timer.stop)
        clock=patch.object(app.dispatch,'datetime',wraps=datetime)
        clock.start().now.side_effect=lambda tz: datetime.fromtimestamp(self.clock,tz)
        self.addCleanup(clock.stop)

    def tick(self, minutes):
        for _ in range(minutes):
            self.clock+=60
            issue = self.n==1234
            row=dict(health.EXPECTED, n=self.n, pid=123, request=self.lead.spec['request'],
                     previous=self.prior, ok=not issue, bytes=4321, latency_us=1354,
                     wall=self.clock, mono=self.clock-1200000000, issues=['request'] if issue else [])
            raw=health.packed(row)
            with health.file_of(self.root,self.job,self.n).open('ab') as f:
                f.write(raw+b'\n')
            self.prior=health.sha(raw)
            self.n+=1

    def first(self):
        self.tick(1)
        self.lead.start()
        self.worker.hello()
        self.lead.attach(self.worker.sid)
        self.worker.answer('initial')
        self.assertEqual(self.lead.lead(0)['action'],'review')

    def record(self,lead,i):
        with redirect_stdout(StringIO()):
            lead.review(i,0)
        return health.note(lead,i,dict(finding='临时数据核验',evidence='样本与区间核对',next='复核异常恢复'))

    def test_prepared_is_dormant(self):
        self.assertFalse((self.root/(self.job+'.md')).exists())
        with self.assertRaises(ValueError):
            self.lead.start()
        with self.assertRaises(ValueError):
            health.prepare(self.root,self.job,legacy.fixture.PROJECT,app.handoff,app.write_new,app.encoded)
        self.assertFalse(list(self.root.glob(self.job+'-samples-*')))

    def test_observer_stops_before_second_sample(self):
        # Real loopback in an empty temporary test directory. Stop at the first sleep.
        stop=self.root/(self.job+'-stop.json')
        with patch.object(health.time,'sleep',side_effect=lambda seconds: stop.touch()):
            health.observe(self.root,self.lead.spec)
        rows,_=health.samples(self.root,self.lead.spec)
        self.assertEqual(len(rows),1)
        self.assertTrue(rows[0]['ok'],rows)
        with self.assertRaises(ValueError):
            health.observe(self.root,self.lead.spec)

    def test_archived_scope_is_a_complete_set(self):
        def validate(flags):
            scopes = [[dict(file=p) for p in health.targets(i, archived=old)]
                      for i, old in enumerate(flags)]
            health.validate_spec(dict(self.lead.spec, scopes=scopes,
                                      hashes=[health.sha(health.packed(group)) for group in scopes]))
        validate([True]*3)
        validate([False]*3)
        with self.assertRaises(ValueError):
            validate([True, False, False])

    def test_scoped_system_request(self):
        request=Mock(return_value=0x80000000)
        with self.assertRaisesRegex(RuntimeError,"ended"):
            with health.keep_awake(request) as awake:
                self.assertTrue(awake)
                raise RuntimeError("ended")
        self.assertEqual(request.call_args_list,[call(0x80000001),call(0x80000000)])
        with self.assertRaises(ValueError):
            with health.keep_awake(Mock(return_value=0)):
                self.fail("failed request entered study")

    def test_setup_failure_stops_only_this_study(self):
        with patch.object(health,'keep_awake',side_effect=RuntimeError("setup")):
            with self.assertRaisesRegex(RuntimeError,"setup"):
                health.observe(self.root,self.lead.spec)
        self.assertFalse(list(self.root.glob(self.job+'-samples-*')))
        with self.assertRaises(app.RunStopped):
            self.lead.start()

    def test_probe_open_failure_releases_request(self):
        request=Mock(return_value=0x80000000)
        original=health.keep_awake
        with patch.object(health,'keep_awake',side_effect=lambda:original(request)), \
             patch('console_soak_probe.probe',side_effect=RuntimeError("probe")):
            with self.assertRaisesRegex(RuntimeError,"probe"):
                health.observe(self.root,self.lead.spec)
        self.assertEqual(request.call_args_list,[call(0x80000001),call(0x80000000)])
        self.assertTrue((self.root/(self.job+'-stop.json')).exists())

    def test_pause_cannot_create_catch_up_samples(self):
        mono=[0.0]
        def resume(_):
            mono[0]+=185.52
            self.clock+=185.52
        sample=Mock(return_value=dict(health.EXPECTED,ok=True,bytes=42,latency_us=400,issues=[]))
        with patch.object(health.time,'monotonic',side_effect=lambda:mono[0]), \
             patch.object(health.time,'sleep',side_effect=resume), \
             patch('console_soak_probe.probe') as probe:
            probe.return_value.__enter__.return_value=sample
            with self.assertRaisesRegex(ValueError,"discontinuity"):
                health.observe(self.root,self.lead.spec)
        rows,_=health.samples(self.root,self.lead.spec)
        self.assertEqual((len(rows),sample.call_count),(1,1))
        with self.assertRaises(app.RunStopped):
            self.lead.start()
        health.interrupt_study(self.root,self.lead.spec)
        self.assertFalse(health.continuous((20,20),80,91))
        self.assertFalse(health.continuous((20,20),20.02,20.02))
        self.assertTrue(health.continuous((20,20),80,80))

    def test_pause_during_request_is_not_published(self):
        def sample():
            self.clock+=185
            return dict(health.EXPECTED,ok=True,bytes=42,latency_us=400,issues=[])
        with patch('console_soak_probe.probe') as probe:
            probe.return_value.__enter__.return_value=sample
            with self.assertRaisesRegex(ValueError,"interrupted probe"):
                health.observe(self.root,self.lead.spec)
        self.assertFalse(list(self.root.glob(self.job+'-samples-*')))
        self.assertTrue((self.root/(self.job+'-stop.json')).exists())

    def test_concurrent_stop_identity_and_delivery(self):
        path=self.root/(self.job+'-stop.json')
        path.write_bytes(b'{}')
        with self.assertRaises(ValueError):
            health.interrupt_study(self.root,self.lead.spec)
        self.assertEqual(path.read_bytes(),b'{}')
        path.unlink()
        (self.root/(self.job+'-delivery.json')).touch()
        health.interrupt_study(self.root,self.lead.spec)
        self.assertFalse(path.exists())

    def test_review_order_and_owner(self):
        self.first()
        with self.assertRaises(ValueError):
            self.lead.review(0,1)
        counts=self.record(self.lead,0)['coverage']
        self.assertEqual(counts['reviewed'],1)
        self.assertGreater(counts['remaining'],0)
        with self.assertRaises(ValueError):
            health.incomplete(self.lead,0)
        with self.assertRaises(ValueError):
            self.lead.review(0,1)
        with self.assertRaises(ValueError):
            health.coverage(self.lead,0,self.worker.sid)
        self.assertFalse((self.root/(self.job+'-stop.json')).exists())

    def test_no_signal_cooperative_exit(self):
        self.first()
        item=next(health.batches(self.lead.spec,0))
        with patch.object(health,'batches',return_value=[item]):
            self.record(self.lead,0)
            decision=health.incomplete(self.lead,0)
        self.assertFalse(decision['delivered'])
        with self.assertRaises(app.RunStopped):
            self.worker.listen(0)
        with self.assertRaises(app.RunStopped):
            self.lead.status()
        self.assertFalse((self.root/(self.job+'-delivery.json')).exists())

    def test_corruption_rejected(self):
        self.tick(2)
        path=health.file_of(self.root,self.job,0)
        path.write_bytes(path.read_bytes().replace(b'"agents":6',b'"agents":8',1))
        with self.assertRaises(ValueError):
            health.samples(self.root,self.lead.spec)

    def test_accumulated_drift_rejected_on_replay(self):
        self.tick(1)
        for _ in range(3):
            self.clock += 10
            self.tick(1)
        self.assertEqual(len(health.samples(self.root,self.lead.spec,end=3)[0]), 3)
        with self.assertRaisesRegex(ValueError, 'missed observation slot'):
            health.samples(self.root,self.lead.spec)

    def test_monitor_gap_and_old_sample(self):
        self.tick(1)
        self.clock+=181
        with self.assertRaises(ValueError):
            health.fresh(self.lead)
        self.tick(1)
        with self.assertRaises(ValueError):
            health.samples(self.root,self.lead.spec)

    def test_note_points_to_driver_and_freeze_is_read_back(self):
        self.first()
        with redirect_stdout(StringIO()):
            self.lead.review(0,0)
        payload=health.packed(dict(finding='阶段核查无误',evidence='原件报告核对',next='检查下次交接'))
        def invoke(action):
            with patch.object(app.Path,'cwd',return_value=self.root), \
                 patch.object(app,'valid_project',return_value=True), \
                 patch.dict(app.os.environ,CODEX_THREAD_ID=self.lead.sid), \
                 patch.object(sys,'stdin',Mock(buffer=BytesIO(payload))), \
                 patch.object(sys,'argv',[str(app.HERE),action,self.job]+([] if action=='status' else ['0'])):
                return app.main()
        note=invoke('note')
        self.assertIn(str(app.HERE),note['if_signalled'])
        self.assertTrue(note['if_signalled'].endswith('freeze '+self.job+' 0'))
        self.assertFalse(self.lead.read()['frozen'])
        receipt=invoke('freeze')
        self.assertEqual(receipt['snapshot'],self.job+'-frozen-0.md')
        self.assertEqual(receipt['readback'],app.command('status',self.job))
        status=invoke('status')
        self.assertTrue(status['frozen'])
        for key in ('snapshot','sha256','question','worker','epoch','seq'):
            self.assertEqual(receipt[key],status[key])
        with self.assertRaises(ValueError):
            invoke('freeze')
        path=self.root/receipt['snapshot']
        self.assertEqual(health.sha(path.read_bytes()),receipt['sha256'])
        path.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError,'snapshot mismatch'):
            invoke('status')

    def test_direct_dispatch_freeze_cannot_be_used_or_backfilled(self):
        self.first()
        self.record(self.lead,0)
        successor=self.original.advance(self.lead,0)
        for k in range(17):
            if k:
                self.tick(60)
            self.assertEqual(successor.lead(0)['action'],'guided')
            self.worker.answer(self.worker.listen(0)['reply_id'])
            successor.lead(0)
        note=self.record(successor,1)
        frozen=successor.save(successor.read(),'freeze',target='ticket',proof=note['sha256'])
        path=self.root/(self.job+'-frozen-1.md')
        self.assertFalse(path.exists())
        with self.assertRaisesRegex(ValueError,'missing workload freeze snapshot'):
            successor.status()
        with self.assertRaises(ValueError):
            successor.review(1)
        with patch.object(successor,'review',return_value=frozen), \
             self.assertRaisesRegex(ValueError,'missing workload freeze snapshot'):
            self.original.advance(successor,1)
        self.assertEqual(successor.read()['sha256'],frozen['sha256'])
        self.assertFalse(path.exists())

    def test_three_handoffs_and_one_report(self):
        self.first()
        lead=self.lead
        predecessors=[]
        for epoch in range(3):
            predecessors.append(lead)
            with self.assertRaises(FileNotFoundError):
                lead.review(epoch)
            self.record(lead,epoch)
            lead=self.original.advance(lead,epoch)
            for k in range(17):
                if k:
                    self.tick(60)
                decision=lead.lead(0)
                self.assertEqual(decision['action'],'guided')
                view=self.worker.listen(0)
                self.assertEqual(view['owner'],lead.sid)
                result=self.worker.answer(view['reply_id'])['result']
                self.assertEqual(result['source'],self.prior)
                state=lead.lead(0)
                if k < 16:
                    self.assertEqual(state['action'],'waiting')
        self.assertEqual(state['action'],'delivered')
        self.assertEqual(state['worker'],self.worker.sid)
        self.assertEqual(state['count'],1)
        self.assertEqual(state['rows'],2881)
        self.assertEqual(state['seq'],52)
        for reader in [*predecessors,lead]:
            self.assertEqual(reader.status(),state)
        html=self.root/state['report']
        self.assertIn('完整覆盖，存在失败',html.read_text('utf8'))
        html.write_bytes(b'changed')
        with self.assertRaises(ValueError):
            lead.status()


if __name__ == '__main__':
    unittest.main()
