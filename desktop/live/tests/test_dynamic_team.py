"""Offline dynamic native duties, explicit relationships and independent decisions."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from uuid import uuid4


sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify_native_team
import dialogue
import native_team
import store


def uid():
    return str(uuid4())


class DynamicTeam(unittest.TestCase):
    def setUp(self):
        t = self.t = verify_native_team.Team('test_retry')
        self.addCleanup(t.doCleanups)
        t.setUp()
        self.origin = uid()

    def create(self, required, *, rid=None, **kwargs):
        request = dict(action='task.create', goal=self.t.owner, required=required, reason='offline', **kwargs)
        row = dialogue.record_native(str(self.t.project), None, request, request_id=rid or uid())
        self.t.tid = row['task']
        return row

    def team(self):
        return next(task['team'] for task in dialogue.connection(str(self.t.project))['tasks']
                    if task['task'] == self.t.tid)

    def blocked(self, call, *args, **kwargs):
        # Bad requests must not commit partial records.
        before = store.snapshot(self.t.db)
        self.assertRaises(ValueError, call, *args, **kwargs)
        self.assertEqual(store.snapshot(self.t.db), before)

    def test_explicit_overrides_and_legacy_fallback(self):
        for name in native_team.PROFILES:
            plan = self.create([], profile=name)['plan']
            self.assertEqual(plan['required'], [])
            self.assertEqual(plan['suggestion'], name)
            self.assertEqual(self.t.close()['status'], 'completed')
        self.assertEqual(self.t.create('sensitive')['plan']['required'], ['test', 'security'])
        self.assertEqual(self.create(['质量核验'])['plan']['profile'], 'custom')

    def test_authorship_and_idempotent_source(self):
        rid = uid()
        row = self.create(['校对'], rid=rid, origin=self.origin)
        same = self.create(['校对'], rid=rid, origin=self.origin)
        self.assertEqual((same['task'], same['reused'], same['origin']), (row['task'], True, self.origin))
        self.assertEqual(self.team()['owner'], self.t.owner)
        self.assertEqual(self.team()['origin'], self.origin)
        self.blocked(self.create, ['校对'], rid=rid)
        self.blocked(self.create, ['校对'], rid=rid, origin=uid())
        self.blocked(self.create, [dict(role='校对', kind='work'), 'test'], rid=rid, origin=self.origin)
        for value in (self.t.owner, 'bad', '00000000-0000-0000-0000-000000000000'):
            self.blocked(self.create, [], origin=value)
        self.blocked(self.t.start, '校对', self.origin)
        with patch.dict('os.environ', CODEX_THREAD_ID=self.origin):
            self.blocked(self.t.start, '校对')
            self.assertFalse(dialogue.connection(str(self.t.project))['tasks'])

    def test_dynamic_roles_keep_check_versions_and_separation(self):
        self.create([dict(role='组稿', kind='work'), '校对', dict(role='验证', kind='check')])
        early = self.t.start('校对')
        member = self.t.start('组稿', write_paths=['part'])
        self.t.finish(member)
        self.assertEqual(self.t.finish(early)['missing'], ['校对', '验证'])
        self.blocked(self.t.start, '校对', member['thread_id'])
        self.blocked(self.t.start, '验证', write_paths=['other'])
        self.blocked(self.t.start, '验证', kind='work')
        checked = self.t.start('验证', depends=[member['assignment_id']])
        self.t.finish(checked, 'v1')
        self.t.finish(self.t.start('校对'), 'v2')
        self.blocked(self.t.close, 'v2')
        self.assertTrue(self.t.finish(self.t.start('验证'), 'v2')['ready'])
        self.blocked(self.t.close, 'v1')
        self.assertEqual(self.t.close('v2')['status'], 'completed')

    def test_optional_roles_and_rejection(self):
        self.create(['验收'])
        self.blocked(self.t.start, '增补')
        self.t.finish(self.t.start('增补', kind='check'))
        self.blocked(self.t.start, '增补', kind='work')
        self.blocked(self.t.start, '增补', write_paths=['a'])
        self.t.finish(self.t.start('验收'))
        writer = self.t.start('修订', kind='work', write_paths=['a'])
        self.assertEqual(self.t.finish(writer, status='rejected')['missing'], ['验收'])
        retry = self.t.start('修订', retry_of=writer['assignment_id'], write_paths=['a'])
        self.assertEqual(self.team()['agents'][-1]['retry_of'], writer['assignment_id'])
        self.t.finish(retry)
        self.blocked(self.t.close)
        self.t.finish(self.t.start('验收'))
        self.assertEqual(self.t.close()['status'], 'completed')

    def test_no_delegated_write_capability(self):
        self.create(['test'])
        for role in ('test', 'work'):
            parent = self.t.start(role)
            link = dict(parent=parent['assignment_id'])
            self.blocked(self.t.start, 'work', write_paths=['docs'], **link)
            self.blocked(self.t.start, '组稿', kind='work', write_paths=['docs'], **link)
            self.t.finish(self.t.start('work', **link))
            self.t.finish(parent)
        for paths in ([], ['docs']):
            self.blocked(self.t.emit, 'assignment.create', assignment_id=uid(), thread_id='/root/a/b',
                         title='nested', model=None, reasoning=None, write_paths=paths)
        self.blocked(self.t.start, 'work', '/root/a/b')
        self.blocked(self.t.start, 'work', '/root/a/b', write_paths=['docs'])
        self.blocked(self.t.start, 'work', '/root/a', write_paths=['docs'])
        self.create(['test'])
        self.t.finish(self.t.start('work', '/root/a', write_paths=['docs']))

    def test_single_lead_who_delegates_must_add_check(self):
        self.create([])
        result = self.t.finish(self.t.start('work'))
        self.assertTrue(result['needs_check'])
        self.assertFalse(result['ready'])
        self.blocked(self.t.close)
        self.t.emit('task.extend', expected_version=2, required=['复验'], reason='added')
        self.blocked(self.t.close)
        self.t.finish(self.t.start('复验'))
        self.assertEqual(self.t.close()['status'], 'completed')

    def test_outstanding_failed_worker_needs_its_own_repair(self):
        self.create([])
        rejected = self.t.start('work')
        result = self.t.finish(rejected, status='rejected')
        self.assertEqual(result['unresolved'], [rejected['assignment_id']])
        self.blocked(self.t.close)
        self.t.emit('task.extend', expected_version=2, required=['test'], reason='added')
        self.t.finish(self.t.start('work'))
        self.t.finish(self.t.start('test'))
        self.blocked(self.t.close)
        try_again = self.t.start('work', retry_of=rejected['assignment_id'])
        self.t.finish(try_again, status='rejected')
        repaired = self.t.finish(self.t.start('work', retry_of=try_again['assignment_id']))
        self.assertEqual(repaired['unresolved'], [])
        self.blocked(self.t.close)
        self.t.finish(self.t.start('test'))
        self.assertEqual(self.t.close()['status'], 'completed')

    def test_path_belongs_to_dispatching_owner_uuid_keeps_identity(self):
        from contextlib import closing
        row = self.create(['test'])
        self.t.finish(self.t.start('work', '/root/child'))
        previous = self.t.start('work')
        self.t.finish(previous)
        successor = uid()
        with closing(store._connect(self.t.db)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            store.apply_in(db, dict(action='event.record', source=native_team.SOURCE,
                                   project_id=row['project'], task_id=row['task'], kind='native.accepted',
                                   evidence=dict(owner=successor, source=self.t.owner, remaining=1)), relay=True)
        with patch.dict('os.environ', CODEX_THREAD_ID=successor):
            self.blocked(self.t.start, 'test', previous['thread_id'])
            team = self.t.finish(self.t.start('test', '/root/child'))
            self.assertEqual(team['owner'], successor)
            self.assertEqual(team['agents'][0]['owner'], self.t.owner)
            self.assertEqual(team['agents'][-1]['owner'], successor)
            self.assertTrue(team['ready'])
            self.assertEqual(self.t.close()['status'], 'completed')

            import observer
            detail = observer.read(self.t.db, row['project'], row['task'])['detail']
            self.assertEqual([a['registrations'] for a in detail['team']['agents']], [1, 1, 1])

    def test_legacy_nested_pending_write_cannot_activate(self):
        from contextlib import closing
        row = self.create(['test'])
        part = dict(assignment_id=uid(), thread_id='/root/a/b')
        with closing(store._connect(self.t.db)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            store.apply_in(db, dict(action='assignment.create', source=native_team.SOURCE, **part,
                                   project_id=row['project'], task_id=row['task'], title='prior',
                                   model=None, reasoning=None, write_paths=['docs']))
        self.blocked(self.t.emit, 'assignment.transition', **part, status='active', expected_version=1,
                     evidence='prior')

    def test_invalid_roles(self):
        for value in ('turn', 'execution', '主控', '任务主控', '来源对话', *native_team.ROLES.values(), ' ', 'a\nb', 'Test', '__proto__'):
            self.blocked(self.create, [value])
        for required in ('role', [{}], ['test', 'test'], [dict(role='test', kind='work')],
                         ['analysis'], [dict(role='x', kind='check', extra=1)]):
            self.blocked(self.create, required)
        self.create(['review'])
        self.blocked(self.t.start, 'analysis', write_paths=['part'])
        self.blocked(self.t.start, 'review', kind='work')

    def test_extend_only_adds_and_retains_kinds(self):
        self.create(['审核'])
        self.t.finish(self.t.start('审核'))
        self.blocked(self.t.emit, 'task.extend', expected_version=2, required=['审核'], reason='same')
        self.blocked(self.t.emit, 'task.extend', expected_version=2, reason='change',
                     required=[dict(role='审核', kind='work'), 'test'])
        team = self.t.emit('task.extend', expected_version=2, reason='more',
                           required=[dict(role='执行乙', kind='work')])['team']
        self.assertEqual(team['required'], ['审核', '执行乙'])
        self.assertEqual(team['missing'], ['审核', '执行乙'])
        self.t.finish(self.t.start('执行乙'))
        self.t.finish(self.t.start('审核'))
        self.assertTrue(self.team()['ready'])

    def test_nested_parent_waits_for_each_child_and_legacy_transition(self):
        self.create(['test'])
        parent = self.t.start('work', '/root/one')
        child = self.t.start('work', '/root/one/two', parent=parent['assignment_id'])
        leaf = self.t.start('work', '/root/one/two/three', parent=child['assignment_id'])
        agents = self.team()['agents']
        self.assertEqual([a['parent'] for a in agents], [None, parent['assignment_id'], child['assignment_id']])
        self.assertTrue(all(a['owner'] == self.t.owner for a in agents))
        self.blocked(self.t.finish, child)
        self.blocked(self.t.emit, 'assignment.transition', **child, status='returned', evidence='early')
        self.blocked(self.t.finish, parent, status='rejected')
        self.t.finish(leaf)
        self.t.finish(child)
        self.t.finish(parent)
        self.t.finish(self.t.start('test', '/root/test', depends=[parent['assignment_id']]))
        self.assertEqual(self.t.close()['status'], 'completed')

    def test_links_must_be_real_same_task_prior_records(self):
        self.create(['review'])
        unrelated = self.t.start('work')['assignment_id']
        self.create(['review'])
        parent = self.t.start('work', '/root/one')
        aid = parent['assignment_id']
        for fields in (dict(parent=unrelated), dict(parent='bad'), dict(parent=[]),
                       dict(depends=[aid]), dict(depends=aid), dict(retry_of=aid)):
            self.blocked(self.t.start, 'work', **fields)
        self.blocked(self.t.start, 'work', '/root/one/child')
        self.blocked(self.t.start, 'work', '/root/unrelated/child', parent=aid)
        self.t.finish(parent)
        self.blocked(self.t.start, 'work', parent=aid)
        self.blocked(self.t.start, 'work', retry_of=aid)
        self.blocked(self.t.start, 'work', depends=[aid, aid])
        t = self.t.start('review', '/root/review', depends=[aid])
        self.assertEqual(self.t.finish(t)['agents'][-1]['depends'], [aid])

    def test_reversed_thread_cycle_between_rounds(self):
        self.create(['review'])
        first = self.t.start('work')
        second = self.t.start('work', parent=first['assignment_id'])
        self.t.finish(second)
        self.t.finish(first)
        again = self.t.start('work', second['thread_id'])
        self.blocked(self.t.start, 'work', first['thread_id'], parent=again['assignment_id'])

    def test_old_evidence_has_no_new_parent_or_dispatcher(self):
        self.create(['test'])
        self.t.start('work')
        from contextlib import closing
        with closing(store._connect(self.t.db)) as db:
            db.execute("UPDATE events SET evidence=? WHERE kind='assignment.create'",
                       (json.dumps(dict(role='work')),))
        old = self.team()['agents'][0]
        self.assertEqual(old['role'], 'work')
        self.assertTrue({'parent', 'owner', 'depends', 'retry_of'}.isdisjoint(old))


if __name__ == '__main__':
    unittest.main()
