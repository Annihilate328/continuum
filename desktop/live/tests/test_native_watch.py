"""Synthetic state and throwaway loopback server. No desktop records or host connection."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch, Mock
from uuid import uuid4

sys.path.insert(0,str(Path(__file__).resolve().parent))
import verify_operations_api as api
import native_watch as nw
import server
import store


def uid():
    return str(uuid4())


class NativeWatch(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.root = self.tmp/'workspace'
        self.root.mkdir()
        self.db = self.tmp/'records/live/control.db'
        self.db.parent.mkdir(parents=True)
        self.path = self.tmp/'state_5.sqlite'
        self.owner = uid()
        self.since = nw.millis()-10000
        self.pp = str(self.root)
        self.key = nw.root_key(self.pp)
        for pid in ('one','two'):
            root = self.root if pid=='one' else self.tmp
            store.apply(self.db,dict(action='project.create', project_id=pid, name=pid,
                                     root=str(root),source='test'))
        with closing(sqlite3.connect(self.path)) as db:
            db.executescript('''CREATE TABLE threads(id text primary key,cwd,project_id,agent_path,archived,
                                  created_at_ms,updated_at_ms,preview,first_user_message);
                              CREATE TABLE thread_spawn_edges(parent_thread_id,child_thread_id text primary key,status);''')
        self.add(None,None,tid=self.owner)
        self.enterContext(patch.object(nw,'state_file',return_value=self.path))
        self.enterContext(patch.object(nw.local_service,'installed_codex',return_value=None))

    def add(self, parent, path, tid=None, age=100, root=None, pid='sample', edge='open', archived=0):
        tid = tid or uid()
        stamp = self.since+age
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO threads VALUES (?,?,?,?,?,?,?,'SECRET-TEXT','SECRET-TEXT')",
                       (tid,root or self.pp,pid,path,archived,stamp,stamp))
            if parent:
                db.execute('INSERT INTO thread_spawn_edges VALUES (?,?,?)',(parent,tid,edge))
        return tid

    def read(self):
        return nw.branches(self.path,self.owner,self.key,self.since,nw.millis())

    def test_three_levels_and_scope(self):
        parent = self.add(self.owner,'/root/main')
        sub = self.add(parent,'/root/main/sub')
        old = self.add(self.owner,'/root/old',age=-10)
        self.add(old,'/root/old/sub')
        self.add(self.owner,'/root/foreign',pid='other')
        self.add(self.owner,'/root/other',root=str(self.tmp))
        self.add(parent,'/root/wrong/sub')
        self.add(self.owner,'/root/../../x')
        self.add(parent,'/root/main/premature',age=50)
        self.add(self.owner,'/root/future',age=60000)
        self.add(uid(),'/root/sibling')
        self.add(self.owner,'/root/bad',tid='invalid')
        self.add(self.owner,'/root/x',edge='other')
        before = self.path.read_bytes()
        rows,flag = self.read()
        self.assertFalse(flag)
        self.assertEqual([r[0] for r in rows],[parent,sub])
        graph = nw.Graph(self.owner,self.since,1)
        first = graph.sample(rows,{},nw.millis())
        self.assertEqual(first['relations']['nodes'][2]['parents'],[dict(id=parent,kind='delegate')])
        self.assertEqual(first,graph.sample(rows,{},nw.millis()))
        self.assertEqual(len(first['relations']['events']),2)
        self.assertNotIn('SECRET-TEXT',json.dumps(first))
        self.assertEqual(before,self.path.read_bytes())
        self.assertNotIn(sub,json.dumps(graph.sample([],{},nw.millis())))

    def test_caps_and_closed(self):
        self.add(self.owner,'/root/archived',archived=1,age=5)
        self.add(self.owner,'/root/done',edge='closed',age=6)
        self.add(self.owner,'/root/delayed')
        with patch.object(nw,'MAX_AGENTS',2),patch.object(nw,'MAX_EVENTS',2):
            rows,flag=self.read()
            self.assertTrue(flag)
            graph=nw.Graph(self.owner,self.since,1)
            data=graph.sample(rows,{},nw.millis())
            self.assertTrue(data['truncated'])
            self.assertEqual(len(data['relations']['events']),2)
            self.assertEqual([n['status'] for n in data['relations']['nodes']],['observed','closed','closed'])

    def test_child_project_omission_requires_a_proven_host_edge(self):
        tid = self.add(self.owner, '/root/a', pid=None)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE threads SET project_id=? WHERE id=?', (uid(), self.owner))
        self.assertEqual(self.read()[0], [])
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('ALTER TABLE threads ADD COLUMN source TEXT')
            proof = dict(parent_thread_id=self.owner, depth=1, agent_path='/root/a')
            db.execute('UPDATE threads SET source=? WHERE id=?',
                       (json.dumps(dict(subagent=dict(thread_spawn=proof))), tid))
        self.assertEqual([r[0] for r in self.read()[0]], [tid])
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE threads SET project_id=? WHERE id=?', (uid(),tid))
        self.assertEqual(self.read()[0], [])

    def test_root_and_schema_fail_closed(self):
        for root in (str(self.tmp), None):
            self.assertRaises(ValueError,nw.branches,self.path,self.owner,root,self.since,nw.millis())
        with closing(sqlite3.connect(self.path)) as db,db:
            db.execute('INSERT INTO thread_spawn_edges VALUES (?,?,?)',(uid(),self.owner,'open'))
        self.assertRaises(ValueError,self.read)
        with closing(sqlite3.connect(self.path)) as db,db:
            db.execute('DROP TABLE threads')
        self.assertRaises(sqlite3.Error,self.read)
        self.assertRaises(OSError,nw.state_reader,self.tmp/'absent')
        self.assertFalse((self.tmp/'absent').exists())

    def test_turns_no_content_missing_end_or_unsupported_state(self):
        c=Mock()
        s=self.since//1000
        tid=uid()
        event=dict(id=uid(),startedAt=s,completedAt=None,itemsView='notLoaded',items=[],status='interrupted')
        c.rpc.return_value=dict(data=[event])
        def sample():
            return nw.turn(c,tid,self.since,nw.millis())
        self.assertEqual(sample()[2],'observed')
        c.rpc.assert_called_once_with('thread/turns/list',threadId=tid,itemsView='notLoaded',
                                      sortDirection='desc',limit=1,_timeout=3)
        event.update(status='completed')
        self.assertIsNone(sample())
        event.update(status='inProgress')
        self.assertEqual(sample()[2],'executing')
        for mode,status in nw.ENDINGS.items():
            event.update(status=mode,completedAt=s+1)
            self.assertEqual(sample()[2],status)
        event.update(completedAt=s-1)
        self.assertIsNone(sample())
        event.update(items=['SECRET-TEXT'])
        self.assertRaises(ValueError,sample)

    def test_repeated_turns_and_distinct_workers(self):
        tid=self.add(self.owner,'/root/child')
        rows,_=self.read()
        g=nw.Graph(self.owner,self.since,1)
        now=nw.millis()
        receipt=(uid(),self.since+100,'finished',now-100)
        d=g.sample(rows,{tid:receipt},now)
        self.assertEqual(d,g.sample(rows,{tid:receipt},now))
        self.assertEqual(d['relations']['nodes'][1]['status'],'finished')
        d=g.sample(rows,{tid:(uid(),now,'executing',now)},now)
        self.assertEqual(len(d['relations']['nodes']),2)
        self.assertEqual(len(d['relations']['events']),4)
        self.assertNotIn('accepted',json.dumps(d))

    def test_pause_expiry_and_late_reply(self):
        w=nw.Watch(self.db,'one',self.owner,1,nw.project(self.db,'one'))
        m=nw.Monitor()
        m.watches['one',self.owner]=w
        self.assertTrue(w.active())
        w.until=time.monotonic()-1
        self.assertFalse(w.active())
        w.until=time.monotonic()+10
        with closing(sqlite3.connect(self.db)) as db,db:
            db.execute("UPDATE projects SET status='paused' WHERE id='one'")
        self.assertRaises(ValueError,w.valid)
        w.stop.set()
        v={'project':'one','projects':[]}
        m.attach(v,'one')
        self.assertNotIn('nativeLive',str(v))

    def test_stop_during_rpc_cannot_publish_and_clears_live_snapshot(self):
        from threading import Event
        entered,release=Event(),Event()
        w=nw.Watch(self.db,'one',self.owner,1,nw.project(self.db,'one'))
        m=nw.Monitor()
        m.watches['one',self.owner]=w
        def blocked(rows,active):
            entered.set()
            release.wait(4)
            return {},'late'
        with patch.object(nw.Turns,'poll',side_effect=blocked):
            w.worker.start()
            try:
                self.assertTrue(entered.wait(3))
                m.close()
            finally:
                release.set()
                w.worker.join(4)
        self.assertFalse(w.worker.is_alive())
        self.assertIsNone(w.value)
        self.assertFalse(w.graph.history)

    def test_scoped_service_proof_stop_and_isolation(self):
        before = self.db.read_bytes()
        self.enterContext(patch.object(server,'DB',self.db))
        self.enterContext(patch.object(nw.ws,'directory',side_effect=lambda path:path))
        with api.service(self.db) as http:
            command = '/api/native-live'
            def post(data,headers=None):
                return api.request(http,command,data,headers if headers is not None else api.auth(http))
            token='a'*48
            action=dict(action='start',proof=token)
            self.assertEqual(post(action)[0],403)
            http.native_monitor = m = nw.Monitor()
            bad=api.auth(http)
            del bad['X-Continuum-Workspace']
            self.assertEqual(post(action,bad)[0],403)
            http.demo=True
            self.assertEqual(post(action)[0],403)
            http.demo=False
            http.review_only=True
            self.assertEqual(post(action)[0],403)
            http.review_only=False
            self.assertNotEqual(post(dict(action='start',proof='../x'))[0],200)
            proof=self.db.parent/('native-'+token+'.json')
            params=dict(nonce=http.nonce,at=nw.millis(),owner=self.owner,project='one',root=self.key,minutes=1)
            for wrong in [dict(nonce='previous'),dict(at=0),dict(minutes=True),dict(root='unrelated')]:
                proof.write_text(json.dumps(params|wrong))
                self.assertNotEqual(post(action)[0],200)
            token='b'*48
            action=dict(action='start',proof=token)
            proof=self.db.parent/('native-'+token+'.json')
            proof.write_text(json.dumps(params))
            self.assertEqual(post(action)[0],200)
            try:
                self.assertNotEqual(post(action)[0],200)
                start=nw.millis()
                leaf=self.add(self.owner,'/root/new',age=start-self.since)
                def view(q):
                    status,data=api.request(http,'/api/observe?'+q)
                    self.assertEqual(status,200)
                    return data
                for q in ['project=one&panel=1','operations=1','home=1','project=two&agents=1','project=one']:
                    self.assertNotIn('nativeLive',json.dumps(view(q)))
                deadline=time.monotonic()+4
                while True:
                    data=view('project=one&agents=1')
                    live=data['projects'][0]['nativeLive']
                    if len(live['relations']['nodes'])>1 or time.monotonic()>deadline:
                        break
                    time.sleep(.08)
                self.assertEqual(live['relations']['nodes'][1]['thread'],leaf)
                self.assertNotIn('SECRET-TEXT',json.dumps(data))
                self.assertEqual(data['projects'][0]['ops'],[])
                self.assertEqual(live['relations']['nodes'][1]['status'],'observed')
                stop=dict(action='stop',owner=self.owner,session=live['session'],project='one')
                self.assertNotEqual(post(dict(stop,session='old'))[0],200)
                self.assertEqual(post(stop)[0],200)
                self.assertNotIn('nativeLive',str(view('project=one&agents=1')))
            finally:
                m.close().join(3)
            self.assertEqual(before,self.db.read_bytes())


if __name__=='__main__':
    unittest.main()
