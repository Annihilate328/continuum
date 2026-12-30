"""Throwaway native ledgers, synthetic spawn edges, no live Codex or conversations."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify_native_team
import native_recovery as rec
import native_usage as meter
import native_watch as watch
import server
import store


def uid():
    return str(uuid4())


class Recovery(unittest.TestCase):
    def setUp(self):
        t = self.t = verify_native_team.Team('test_retry')
        self.addCleanup(t.doCleanups)
        t.setUp()
        self.host = t.project/'state.sqlite'
        self.env = self.enterContext(server.make_server(t.db))
        self.sql('''CREATE TABLE threads(id text primary key, cwd,project_id,agent_path,
                  archived,created_at_ms,updated_at_ms,preview)''')
        self.sql('CREATE TABLE thread_spawn_edges(parent_thread_id,child_thread_id,status)')
        record = t.create('development')
        t.tid = record['task']
        self.now = watch.millis()
        self.add(None, None, t.owner)
        self.first = self.add(t.owner, '/root/work')
        self.last = self.add(self.first, '/root/work/sub')
        agent = t.start('work', '/root/work')
        child = t.start('research', '/root/work/sub', parent=agent['assignment_id'])
        t.finish(child)
        t.finish(agent)
        t.finish(t.start('test','/root/check'))
        t.close()
        self.info = dict(project=record['project'], task=t.tid, assignment=agent['assignment_id'])
        self.sent, self.turns = [], {self.first: uid(), self.last: uid()}
        self.status = 'completed'
        self.enterContext(patch.object(watch, 'state_file', return_value=self.host))
        self.enterContext(patch.object(rec.local_service, 'installed_codex', return_value=self.host))
        self.enterContext(patch.object(rec, '_supported', return_value=True))
        self.enterContext(patch.object(rec.bridge, 'Channel', return_value=Mock(rpc=self.rpc)))
        self.timer = self.enterContext(patch.object(rec.threading, 'Timer'))

    def sql(self, statement, *values):
        with closing(sqlite3.connect(self.host)) as db, db:
            return db.execute(statement, values).fetchall()

    def add(self, parent, name, tid=None):
        tid = tid or uid()
        self.sql("INSERT INTO threads VALUES (?,?,?,?,0,?,?,'SECRET')",
                 tid, str(self.t.project), 'local', name, self.now, self.now)
        if parent:
            self.sql("INSERT INTO thread_spawn_edges VALUES (?,?,'open')", parent, tid)
        return tid

    def rpc(self, method, **kwargs):
        if method == 'initialize':
            return {}
        tid = kwargs['threadId']
        if method == 'thread/turns/list':
            self.assertEqual(kwargs['itemsView'], 'notLoaded')
            return dict(data=[dict(id=self.turns[tid], status=self.status, itemsView='notLoaded',
                                   items=[], startedAt=self.now//1000, completedAt=self.now//1000)])
        self.sent.append((method, tid))
        if method == 'thread/archive':
            self.assertEqual(tid, self.first)
            self.sql('UPDATE threads SET archived=1 WHERE id IN (?,?)', self.first, self.last)
            return {}
        self.assertEqual(method, 'thread/unarchive')
        self.sql('UPDATE threads SET archived=0 WHERE id=?', tid)
        return dict(thread=dict(id=tid, turns=[], preview='SECRET'))

    def run_op(self, action='inspect', view=None, **fields):
        if view:
            fields.update(confirm=True, revision=view['revision'])
        result = rec.command(self.env, dict(self.info, action=action, **fields))
        self.assertNotIn('SECRET', str(result))
        return result

    def test_measured_parent_must_match_registration(self):
        t, pid = self.t, self.info['project']
        self.add(t.owner, '/root/check')
        def sample(client, host, tid):
            return dict(thread=tid, turns=[dict(turn=uid(), start=self.now, end=self.now)])
        # A UUID alone does not establish that the child is a direct worker.
        original = meter.native_team.read
        for parent in (None, 'unknown', self.info['assignment']):
            def ledger(*args, **kwargs):
                team = original(*args, **kwargs)
                child = team['agents'][1]
                child.update(thread=self.last, parent=parent)
                return team
            with patch.object(meter.native_team, 'read', ledger), patch.object(meter, 'measure', sample):
                result = meter.collect(t.db, pid, t.tid)
            self.assertEqual(result['complete'], parent == self.info['assignment'])
            self.assertEqual(self.last in {r['thread'] for r in result['records']}, result['complete'])

    def test_roundtrip_with_non_cascading_restore(self):
        before = store.snapshot(self.t.db)['projects']
        v = self.run_op()
        self.assertEqual(v['state'], 'available', v)
        self.assertEqual((v['count'], v['thread']), (2, self.first))
        self.assertEqual(self.run_op('archive', v)['state'], 'archived')
        self.assertEqual(self.run_op('archive', v)['state'], 'blocked')
        restored = self.run_op('restore', self.run_op())
        self.assertEqual(restored['state'], 'available')
        self.assertEqual(self.sent, [('thread/archive', self.first), ('thread/unarchive', self.first),
                                     ('thread/unarchive', self.last)])
        self.assertEqual(store.snapshot(self.t.db)['projects'], before)
        self.assertNotIn('SECRET', str(store.snapshot(self.t.db)))
        self.assertEqual([e['state'] for e in restored['history']],
                         ['available', 'requested', 'archived', 'requested'])

    def test_identity_and_scope(self):
        def resolve(thread):
            with closing(watch.state_reader(self.host)) as conn:
                return rec.resolve(conn, self.t.owner, thread, self.t.project)
        self.assertEqual(resolve(self.t.owner), self.t.owner)
        self.assertEqual(resolve('/root/work/sub'), self.last)
        self.assertEqual(resolve(self.last), self.last)
        self.sql("UPDATE threads SET project_id='other' WHERE id=?", self.first)
        self.assertIsNone(resolve(self.last))
        self.sql("UPDATE threads SET project_id='local' WHERE id=?", self.first)
        self.add(self.t.owner, '/root/work')
        self.assertIsNone(resolve('/root/work'))
        self.assertIsNone(resolve(self.last))
        self.assertEqual(self.run_op()['state'], 'blocked')

    def test_missing_project_requires_matching_source_metadata(self):
        self.sql('ALTER TABLE threads ADD COLUMN source TEXT')
        self.sql('UPDATE threads SET project_id=? WHERE id=?', uid(), self.t.owner)
        self.sql('UPDATE threads SET project_id=NULL WHERE id<>?', self.t.owner)
        self.assertEqual(self.run_op()['state'], 'blocked')
        def source(tid, parent, path, depth):
            payload = dict(subagent=dict(thread_spawn=dict(parent_thread_id=parent,agent_path=path,depth=depth)))
            self.sql('UPDATE threads SET source=? WHERE id=?', json.dumps(payload), tid)
        source(self.first,self.t.owner,'/root/work',1)
        source(self.last,self.first,'/root/work/sub',2)
        view = self.run_op()
        self.assertEqual(view['state'], 'available', view)
        for p, name, n in [(uid(),'/root/work/sub',2), (self.first,'/root/other/sub',2),
                           (self.first,'/root/work/sub',1), (self.first,'/root/work/sub',2.0)]:
            source(self.last,p,name,n)
            self.assertEqual(self.run_op('archive', view)['state'], 'blocked')
        source(self.last,self.first,'/root/work/sub',2)
        self.sql('UPDATE threads SET project_id=? WHERE id=?', uid(), self.last)
        self.assertEqual(self.run_op('archive',view)['state'], 'blocked')
        self.assertFalse(self.sent)

    def test_old_edition_and_unknown_attached_children(self):
        self.sql('ALTER TABLE threads ADD COLUMN attached_thread_parent_id TEXT')
        self.sql('UPDATE threads SET attached_thread_parent_id=? WHERE id=?', self.last, self.first)
        self.assertIn('附属', self.run_op()['reason'])
        self.sql('UPDATE threads SET attached_thread_parent_id=NULL')
        with closing(store._connect(self.t.db)) as db, db:
            db.execute("""UPDATE events SET evidence=json_set(evidence,'$.server_project',?)
                       WHERE kind='dialogue.native'""", (uid(),))
            self.assertIn('身份', self.run_op()['reason'])
            db.execute("""UPDATE events SET evidence=json_remove(evidence,'$.edition','$.server_project')
                       WHERE kind='dialogue.native'""")
        self.assertIn('本版', self.run_op()['reason'])

    def test_unregistered_descendant_cross_project_missing_cycle_or_truncation(self):
        v = self.run_op()
        for change in ("UPDATE threads SET cwd='foreign' WHERE id=?",
                       "UPDATE threads SET project_id=NULL WHERE id=?",
                       "UPDATE threads SET created_at_ms=1 WHERE id=?",
                       "UPDATE threads SET archived=1 WHERE id=?"):
            self.sql(change, self.last)
            self.assertEqual(self.run_op('archive', v)['state'], 'blocked')
            self.sql("UPDATE threads SET cwd=?,project_id='local',created_at_ms=?,archived=0 WHERE id=?",
                     str(self.t.project), self.now, self.last)
        with patch.object(watch, 'MAX_AGENTS', 1):
            self.assertEqual(self.run_op()['state'], 'blocked')
        other = self.add(self.last, '/root/work/sub/extra')
        self.assertEqual(self.run_op('archive', v)['state'], 'blocked')
        self.sql('DELETE FROM threads WHERE id=?', other)
        self.assertEqual(self.run_op('archive', v)['state'], 'blocked')
        self.sql('UPDATE thread_spawn_edges SET child_thread_id=? WHERE child_thread_id=?', self.first, other)
        self.assertEqual(self.run_op('archive', v)['state'], 'blocked')
        self.assertFalse(self.sent)

    def test_confirm_stale_turn_unavailable_active(self):
        v = self.run_op()
        self.assertRaises(store.StoreError, self.run_op, 'archive', revision=v['revision'])
        self.assertRaises(store.StoreError, self.run_op, 'delete', v)
        self.assertRaises(store.StoreError, self.run_op, 'archive', v, thread=self.t.owner)
        self.turns[self.last] = uid()
        self.assertEqual(self.run_op('archive', v)['state'], 'blocked')
        self.status = 'inProgress'
        self.assertEqual(self.run_op()['state'], 'blocked')
        with patch.object(rec, '_supported', return_value=False):
            self.assertIn('同时支持', self.run_op()['reason'])
        self.assertFalse(self.sent)

    def test_related_task(self):
        v = self.run_op()
        self.t.tid = self.t.create('development')['task']
        self.t.start('work', self.last)
        self.assertEqual(self.run_op('archive', v)['state'], 'blocked')
        self.assertFalse(self.sent)

    def test_handoff_protection(self):
        with closing(store._connect(self.t.db)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            store.apply_in(db, dict(action='event.record', project_id=self.info['project'],
                task_id=self.t.tid, source=rec.native_team.SOURCE, kind='native.frozen',
                evidence=dict(owner=self.t.owner)), relay=True)
        self.assertEqual(self.run_op()['state'], 'blocked')
        self.assertFalse(self.sent)

    def test_rejected_action_replay_after_lost_receipt(self):
        v = self.run_op()
        def failed(method, **kwargs):
            if method == 'thread/archive':
                self.sent.append(method)
                raise rec.bridge.Blocked()
            return self.rpc(method, **kwargs)
        with patch.object(rec.bridge, 'Channel', return_value=Mock(rpc=failed)):
            self.assertEqual(self.run_op('archive', v)['state'], 'unknown')
            self.assertEqual(self.run_op('archive', v)['state'], 'blocked')
        self.assertEqual(self.sent, ['thread/archive'])

    def test_origin_or_successor_protected(self):
        store.apply(self.t.db, dict(action='event.record', project_id=self.info['project'],
                    source='test', kind='dialogue.context', evidence=dict(origin=self.last)))
        self.assertEqual(self.run_op()['state'], 'blocked')

    def test_timer_cancel_stale_recheck_and_shutdown(self):
        v = self.run_op()
        for minutes in (True, 0, 1441):
            self.assertEqual(self.run_op('schedule', v, minutes=minutes)['state'], 'blocked')
        a = self.run_op('schedule', v, minutes=1)
        self.assertEqual(self.run_op()['state'], 'scheduled')
        self.assertEqual(self.run_op('cancel', a)['state'], 'cancelled')
        self.assertEqual(self.run_op('schedule', v, minutes=1)['state'], 'blocked')
        b = self.run_op('schedule', self.run_op(), minutes=1)
        rec._fire(self.env, tuple(self.info.values()), a['revision'])
        self.assertEqual(self.run_op()['revision'], b['revision'])
        self.turns[self.last] = uid()
        rec._fire(self.env, tuple(self.info.values()), b['revision'])
        self.assertEqual(self.run_op()['history'][0]['state'], 'blocked')
        c = self.run_op('schedule', self.run_op(), minutes=1)
        self.env.life.stopping = True
        rec._fire(self.env, tuple(self.info.values()), c['revision'])
        self.assertFalse(self.sent)

    def test_auto_once(self):
        self.run_op('schedule', self.run_op(), minutes=1)
        seconds, callback, args = self.timer.call_args.args
        self.assertEqual(seconds, 60)
        callback(*args)
        callback(*args)
        self.assertEqual(self.run_op()['state'], 'archived')
        self.assertEqual(self.sent, [('thread/archive', self.first)])

    def test_lost_reply(self):
        def lost(method, **kwargs):
            result = self.rpc(method, **kwargs)
            if method == 'thread/archive':
                raise rec.bridge.Blocked('SECRET')
            return result
        with patch.object(rec.bridge, 'Channel', return_value=Mock(rpc=lost)):
            self.assertEqual(self.run_op('archive', self.run_op())['state'], 'unknown')
        self.assertEqual(self.run_op()['state'], 'archived')
        self.assertEqual(len(self.sent), 1)
