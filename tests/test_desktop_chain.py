"""Independent desktop turns, fresh records and strict decisions per hop."""
from contextlib import closing
import json
import os
import sqlite3
import unittest
import uuid
from unittest.mock import patch

if __package__:
    from . import test_desktop as fixture
else:
    import test_desktop as fixture

desktop = fixture.desktop
h = desktop.handoff
project = fixture.PROJECT


class ChainTests(unittest.TestCase):
    def setUp(self):
        self.c = c = fixture.DesktopTests()
        c.setUp()
        self.addCleanup(c.doCleanups)
        h.update(c.root, fixture.A, c.ticket, "close", confirmed_stopped=True)
        self.parents = []

    def issue(self, sid, quota=3):
        c = self.c
        c.path = c.path.with_name(f'rollout-2025-02-01T12-00-00-{sid}.jsonl')
        c.sample(81)
        code = h.record_hook(c.root, sid, 80, h.check(sid, 80, str(c.path), turn="turn"), turn="turn")
        if not code:
            return None
        return h.reserve(c.root, sid, "CHAIN.md", quota, {"threshold": 80}, code)

    def advance(self, sid, hop, quota=3):
        c = self.c
        target = str(uuid.uuid4())
        (c.root / "CHAIN.md").write_text(str(hop))
        grant = self.issue(sid, quota)
        ticket = grant["ticket"]
        self.assertEqual(grant["remaining"], quota-hop)
        with patch.dict(os.environ, CODEX_THREAD_ID=sid):
            self.assertEqual(c.invoke('request', '--ticket', ticket, code=2)['action'], 'blocked')
            body = c.invoke('request', '--ticket', ticket, '--limit', str(quota))
            self.assertEqual(c.invoke('request', '--ticket', ticket, '--limit', str(quota),
                                      code=2)['reason'], 'request already issued')
        self.assertEqual("当前链尚余" in body["prompt"], hop < quota)
        c.sample(84)
        event = dict(c.event, session_id=sid, transcript_path=str(c.path), tool_input=body)
        before = dict(event, hook_event_name="PreToolUse", tool_use_id=str(uuid.uuid4()))
        def invoke(mode, e, n=quota):
            return c.invoke(mode, '--strict-review', '--limit', str(n), '--audit', data=json.dumps(e).encode())
        self.assertEqual(invoke('review', event), desktop.REFUSAL)
        self.assertEqual(invoke('precheck', before, 1), desktop.DENIED)
        self.assertEqual(invoke('precheck', dict(before, agent_id=target)), desktop.DENIED)
        self.assertIsNone(invoke('precheck', before))
        self.assertEqual(invoke('review', dict(event, tool_input=dict(body, title='invalid'))), desktop.REFUSAL)
        self.assertEqual(invoke('review', dict(event, tool_use_id='other-call')), desktop.REFUSAL)
        real = dict(event, tool_use_id=before['tool_use_id']) if hop == 1 else event
        self.assertEqual(invoke('review', real), desktop.DECISION)
        self.assertEqual(invoke('review', event), desktop.REFUSAL)
        h.update(c.root, sid, ticket, 'bind', target)
        h.update(c.root, target, ticket, 'accept')
        self.assertEqual(h.update(c.root, target, ticket, 'status')['action'], 'accepted')
        self.parents.append(ticket)
        return target

    def test_three_distinct_turns_approve_once_each_and_deny_fourth(self):
        sid = str(uuid.uuid4())
        for hop in (1, 2, 3):
            sid = self.advance(sid, hop)
        self.assertIsNone(self.issue(sid))
        for ticket in self.parents:
            record = desktop.receipt(self.c.root, project, ticket)
            self.assertTrue(record["matches_template"] and record["precheck"]["matches_template"])
        with closing(sqlite3.connect(self.c.db)) as db:
            self.assertEqual(db.execute('select count(*) from desktop_decision').fetchone()[0], 3)

    def test_ancestor_approval_must_still_match(self):
        sid = self.advance(str(uuid.uuid4()), 1, 2)
        grant = self.issue(sid, 2)
        with closing(sqlite3.connect(self.c.db)) as db:
            db.execute("UPDATE desktop_decision SET project=?", (str(uuid.uuid4()),))
            db.commit()
        with self.assertRaisesRegex(ValueError, 'unverified parent'):
            desktop.request(self.c.root, project, sid, 80, grant['ticket'], 2)

    def test_review_does_not_expand_defaults(self):
        c = self.c
        p = dict(hostId="local", projectKind="local", path=str(c.root),
                 projectId=project, rootPaths=[str(c.root)])
        data = json.dumps(dict(projects=[p])).encode()
        for opts in ([], ['--guard-create'], ['--strict-review']):
            self.assertEqual(c.invoke('prepare','--review-create','--limit','3',*opts,
                                      data=data, code=2)['action'], 'blocked')
        args = ['prepare', '--review-create', '--guard-create', '--strict-review']
        for n in ('0', '4', '-1'):
            self.assertEqual(c.invoke(*args, '--limit', n, data=data, code=2)['action'], 'blocked')
        conf = c.invoke(*args, '--limit', '3', data=data)
        self.assertIn('--limit 3', conf['instructions'])
        self.assertNotIn('task.checkpoint', conf['instructions'])
        self.assertIn('独立文件任务', conf['instructions'])
        for mode in ('PermissionRequest', 'PreToolUse'):
            self.assertIn('--limit 3', conf['hooks'][mode][0]['hooks'][0]['command'])
