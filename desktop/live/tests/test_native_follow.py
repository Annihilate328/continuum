"""Durable follow behavior in a disposable workspace, without a running host."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
import time
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
import test_native_watch as fixture
from test_native_watch import nw, uid


class Follow(unittest.TestCase):
    def setUp(self):
        f = self.f = fixture.NativeWatch()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.enterContext(patch.object(nw.ws,'directory',side_effect=lambda path:path))
        self.db,self.owner = f.db,f.owner
        self.m = nw.Monitor()
        self.addCleanup(lambda: self.m.close().join(5))

    def start(self, owner=None, pid='one', mode='follow'):
        token = uid().replace('-','')+'1'*16
        path = self.db.parent/('native-'+token+'.json')
        path.write_text(json.dumps(dict(nonce='scope',owner=owner or self.owner,at=nw.millis(),
                                  root=nw.project(self.db,pid)[0],project=pid,mode=mode,minutes=0)))
        return self.m.command(self.db,'scope',dict(action='start',proof=token))

    def restart(self):
        self.m.close().join(5)
        self.m = nw.Monitor()
        self.m.restore(self.db)

    def project(self,pid='one'):
        root,created,version,rev = nw.project(self.db,pid)
        p = dict(id=pid,status='active',root=root,created_at=created,version=version,
                 dispatch=dict(globalRevision=rev))
        self.m.attach(dict(project=pid,projects=[p]),pid)
        return p

    def wait_for(self,predicate):
        until = time.monotonic()+6
        while not predicate() and time.monotonic()<until:
            time.sleep(.03)
        self.assertTrue(predicate())

    def test_restart_preserves_nodes_while_stop_requires_explicit_restart(self):
        before = self.db.read_bytes()
        self.assertIsNone(self.start()['expires'])
        w = self.m.watches['one',self.owner]
        session = self.project()['nativeLive']['session']
        self.f.add(self.owner,'/root/new',age=nw.millis()-self.f.since)
        self.start()
        self.assertEqual(self.project()['nativeLive']['session'],session)
        self.wait_for(lambda: len(self.project()['nativeLive']['relations']['events'])==1)
        w.until = time.monotonic()+10
        self.assertTrue(w.active())
        self.restart()
        active = self.project()['nativeLive']
        self.assertNotEqual(active['session'],session)
        self.assertEqual(len(active['relations']['nodes']),2)
        self.assertEqual(len(active['relations']['events']),1)
        stop = dict(action='stop',project='one',owner=self.owner,session=active['session'])
        self.assertRaises(ValueError,self.m.command,self.db,'scope',dict(stop,session=session))
        self.m.command(self.db,'scope',stop)
        self.restart()
        self.assertFalse(self.start()['active'])
        self.assertNotIn('nativeLive',self.project())
        self.assertEqual(self.project()['nativeSessions'][0]['state'],'stopped')
        raw = self.m.history.path('one',self.owner).read_bytes()
        for excluded in (b'SECRET-TEXT',b'"context"',b'preview',b'rollout_path'):
            self.assertNotIn(excluded,raw)
        self.assertTrue(self.start(mode='start')['active'])
        self.assertEqual(len(self.project()['nativeLive']['relations']['nodes']),1)
        self.assertEqual(before,self.db.read_bytes())

    def test_multiple_leads_same_and_different_projects(self):
        other = self.f.add(None,None)
        separate = self.f.add(None,None,root=str(self.f.tmp))
        self.start()
        self.start(other)
        self.start(separate,'two')
        self.restart()
        self.assertEqual(len(self.m.watches),3)
        self.assertEqual({s['owner'] for s in self.project()['nativeSessions']},{self.owner,other})
        self.assertEqual([s['owner'] for s in self.project('two')['nativeSessions']],[separate])
        self.assertNotIn(separate,str(self.project()))
        self.assertNotIn(self.owner,str(self.project('two')))

    def test_tampered_history_ignored_not_reenabled(self):
        self.start()
        self.m.close().join(5)
        p = self.m.history.path('one',self.owner)
        p.write_bytes(p.read_bytes().replace(b'active',b'stopped'))
        self.restart()
        self.assertFalse(self.m.watches)
        self.assertFalse(self.start()['active'])

    def test_stop_while_turn_pending_prevents_late_context_sample(self):
        from threading import Event
        entered,release = Event(),Event()
        def poll(rows,active):
            entered.set()
            release.wait(5)
            return {},''
        with patch.object(nw.Turns,'poll',side_effect=poll), patch.object(
                nw.native_context,'sample',return_value={'action':'off'}) as read:
            self.start()
            w = self.m.watches['one',self.owner]
            try:
                self.assertTrue(entered.wait(3))
                self.m.command(self.db,'scope',dict(action='stop',project='one',
                               owner=self.owner,session=w.graph.session))
            finally:
                release.set()
                w.worker.join(5)
            self.assertFalse(w.worker.is_alive())
            self.assertEqual(read.call_count,1)

    def test_archived_lead_stops(self):
        self.start()
        with closing(sqlite3.connect(self.f.path)) as db,db:
            db.execute('UPDATE threads SET archived=1 WHERE id=?',(self.owner,))
        self.m.watches['one',self.owner].wake.set()
        self.wait_for(lambda: not self.m.watches)
        self.restart()
        self.assertEqual(self.project()['nativeSessions'][0]['state'],'archived')
        self.assertFalse(self.start()['active'])

    def test_handoff_requires_verified_target_in_project(self):
        wrong = self.f.add(None,None,root=str(self.f.tmp))
        foreign = self.f.add(None,None,pid="foreign")
        target = self.f.add(None,None)
        self.start()
        w = self.m.watches['one',self.owner]
        with patch.object(nw.native_lineage,'predecessor',return_value=None):
            self.assertFalse(self.m.transfer(w,target))
        with patch.object(nw.native_lineage,'predecessor',return_value=self.owner):
            self.assertFalse(self.m.transfer(w,wrong))
            self.assertFalse(self.m.transfer(w,foreign))
            w.graph.expires = nw.millis()+60000
            self.assertFalse(self.m.transfer(w,target))
            w.graph.expires = None
            self.assertTrue(self.m.transfer(w,target))
        new = next(v for v in self.project()['nativeSessions'] if v['owner']==target)
        lead = next(n for n in new['relations']['nodes'] if n['id']==target)
        self.assertEqual(lead['parents'],[dict(id=self.owner,kind='handoff')])
        self.assertNotIn(wrong,str(self.project()))

    def test_idle_view_gets_edge_before_slow_turn_without_extra_sampling(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        entered,release = Event(),Event()
        def poll(rows,active):
            if rows:
                entered.set()
                release.wait(5)
            return {},''
        api = fixture.api
        before = self.db.read_bytes()
        with patch.object(nw,'cadence',return_value=30), patch.object(nw.Turns,'poll',side_effect=poll), \
                patch.object(nw.native_context,'sample',return_value={'action':'off'}) as read, \
                api.service(self.db) as http, ThreadPoolExecutor(1) as pool:
            http.native_monitor = self.m
            self.start()
            self.wait_for(lambda: self.project()['nativeLive']['interval']==30)
            w = self.m.watches['one',self.owner]
            cursor = w.cursor
            headers = {**api.auth(http),'X-Continuum-View':'a'*64,'X-Continuum-Live':cursor}
            url = '/api/observe?project=one&agents=1'
            samples = read.call_count
            try:
                with patch.object(w.wake,'set',wraps=w.wake.set) as wake:
                    self.m.wait_for_change('two',cursor)
                    self.m.wait_for_change('one','old')
                    self.assertNotIn('nativeLive',str(api.request(http,url.replace('agents','panel'),headers=headers)))
                    wake.assert_not_called()
                    waiting = pool.submit(api.request,http,url,headers=headers)
                    self.wait_for(lambda: wake.call_count>=2)
                    self.assertFalse(waiting.done())
                    at = time.monotonic()
                    leaf = self.f.add(self.owner,'/root/fast',age=nw.millis()-self.f.since)
                    self.assertTrue(entered.wait(2))
                    status, result = waiting.result(timeout=2)
                    self.assertLess(time.monotonic()-at,2)
                    self.assertEqual(status,200)
                    live = result['projects'][0]['nativeLive']
                    self.assertNotEqual(live['cursor'],cursor)
                    self.assertEqual(live['interval'],1)
                    node = live['relations']['nodes'][-1]
                    self.assertEqual((node['id'],node['status']),(leaf,'observed'))
                    self.assertEqual(read.call_count,samples)
                    self.assertEqual(self.db.read_bytes(),before)
            finally:
                release.set()

    def test_idle_stop_unblocks_wait_and_does_not_restart(self):
        from concurrent.futures import ThreadPoolExecutor
        with patch.object(nw,'cadence',return_value=10), ThreadPoolExecutor(1) as pool:
            self.start()
            self.wait_for(lambda: self.project()['nativeLive']['interval']==10)
            w = self.m.watches['one',self.owner]
            with patch.object(w.wake,'set',wraps=w.wake.set) as wake:
                future = pool.submit(self.m.wait_for_change,'one',w.cursor)
                self.wait_for(lambda: wake.called)
                self.m.command(self.db,'scope',dict(action='stop',project='one',
                               owner=self.owner,session=w.graph.session))
                future.result(timeout=1)
            self.assertNotIn('nativeLive',self.project())
            self.assertFalse(self.start()['active'])

    def test_adaptive_rates(self):
        rows = [('agent',None,None,0,0,False)]
        self.assertEqual(nw.cadence([],{},0),3)
        self.assertEqual(nw.cadence(rows,{},0),1)
        self.assertEqual(nw.cadence(rows,{'agent':('ref',1,'finished')},20),10)
        self.assertEqual(nw.cadence(rows,{},301),30)


if __name__=='__main__':
    unittest.main()
