"""Check a real, explicitly selected project against a disposable local database."""
from argparse import ArgumentParser
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from verify_live import TESTS
import agent_models
import creation
import git_workspace
import local_folder
import observer
import project_links
import store


def rejected(function, *args):
    try:
        function(*args)
    except store.StoreError:
        return
    raise AssertionError('Unexpected acceptance: ' + function.__name__)


def check_rework(rows, jobs, runtime):
    saved = {e['task_id'] for e in rows['events'] if e['kind'] == 'creation.saved'}
    for task in rows['tasks']:
        if task['status'] != 'completed' or task['id'] not in saved:
            continue
        cmd = dict(project_id=task['project_id'], task_id=task['id'], version=task['version'])
        _, _, _, steps = creation._context(rows, cmd)
        group = steps.get('start', {})
        if not (steps.get('saved') and group.get('feedback', {}).get('candidate')):
            continue
        cmd['uid'] = group['uid']
        creation._verified(rows, jobs, cmd, runtime=runtime)
        assert task['version'] != group['version']
        rejected(creation._verified, rows, jobs, dict(cmd, version=group['version']))
        rejected(creation._previous, rows, jobs, group)
        # An advanced task version must not make changed execution receipts valid.
        before = 'create-' + group['feedback']['uid'] + '-'
        changed = [dict(j, expected_version=task['version']) if j['request_id'].startswith(before)
                   else j for j in jobs]
        rejected(lambda: creation._verified(rows, changed, cmd, runtime=runtime))


def verify(runtime, root):
    add = dict(action='link', root=str(root), runtime=str(runtime), name='')
    with TemporaryDirectory(prefix='continuum-link-') as folder:
        db = Path(folder) / 'control.db'
        pid = project_links.change(db, add)['project']
        assert project_links.change(db, add) == dict(project=pid, existing=True)
        view = observer.read(db, pid)
        link, = view['projects']
        assert link['linked'] and link['id'] == pid and not view.get('linkError')
        assert not store.snapshot(db)['projects'] and not observer.snapshot(db)[1]
        assert git_workspace.describe(db, pid, viewer=True)['project'] == pid
        identity = dict(project_id=pid, created_at=link['created_at'])
        rejected(agent_models.update, db, dict(identity, **view['preference']))
        rejected(agent_models.update, db, dict(identity, **view['policy']))
        rejected(project_links.change, db, dict(add, root=str(TESTS)))
        rejected(project_links.change, db, dict(identity, action='unlink', created_at=''))
        with project_links.source(db, str(root), str(runtime), link) as (origin, project):
            assert origin.execute('PRAGMA query_only').fetchone()[0]
            assert project['id'] == link['origin']
            rows, jobs = project_links.records(origin, project)
            assert all(j['project_id'] == project['id'] for j in jobs)
            assert sum(t['jobs'] for t in view['tasks']) == len(jobs)
            assert all(t['project_id'] == project['id'] for t in rows['tasks'])
            assert all(e['project_id'] == project['id'] for e in rows['events'])
            check_rework(*project_links.records(origin, project, results=True), runtime)
        seen = 0
        for row in view['tasks']:
            d = observer.read(db, pid, row['id'])['detail']
            assert d['id'] == row['id']
            if not d.get('files'):
                continue
            edition = d['edition']
            cmd = dict(identity, action='view', receipt=d['receipt'], index=0)
            for index, filename in enumerate(d['files']):
                item = local_folder.destination(db, dict(cmd, index=index))
                assert item['name'] == filename
                path = (root if edition == 1 else root / f'v{edition}') / filename
                assert sha256(path.read_bytes()).digest() == sha256(item['text'].encode('utf8')).digest()
                seen += 1
            for bad in (dict(cmd, index=-1), dict(cmd, receipt=0), dict(cmd, root=str(root)),
                        dict(cmd, created_at=''), dict(cmd, index=len(d['files']))):
                rejected(local_folder.destination, db, bad)
        project_links.change(db, dict(identity, action='rename-link', previous=link['name'], name=project['name']))
        with closing(store._connect(db)) as local:
            for field in ('since', 'origin'):
                local.execute(f"UPDATE project_links SET {field}=''")
                stale = observer.read(db, pid)
                assert stale.get('linkError') and not stale['tasks'] and stale['detail'] is None
                if seen:
                    rejected(local_folder.destination, db, cmd)
                local.execute(f'UPDATE project_links SET {field}=?', (link[field],))
        project_links.change(db, dict(identity, action='unlink'))
        assert not observer.read(db)['projects']
        assert not store.snapshot(db)['events']
        print(len(view['tasks']), 'tasks,', len(jobs), 'turns,', seen, 'verified files. Link isolation passed.')


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('runtime', type=Path)
    parser.add_argument('project', type=Path)
    options = parser.parse_args()
    verify(options.runtime, options.project)
