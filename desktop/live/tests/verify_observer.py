"""Read actual tasks in an isolated database backup. Never start a Codex turn or open a page."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.client import HTTPConnection
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlencode

from verify_live import ADDRESS, LIVE_PORT, backup, isolated_service, origin, read_only
import agent_models
import jobs
import observer
import orchestrator
import store


def verify():
    with backup() as db, isolated_service(db) as port:
        assert port != LIVE_PORT

        def request(route, *, body=None, token=None):
            with closing(HTTPConnection(ADDRESS, port, timeout=12)) as conn:
                headers = {'Origin':origin(port), 'Content-Type':'application/json'}
                if token:
                    headers['X-Continuum'] = token
                raw = json.dumps(body).encode() if body is not None else None
                conn.request('POST' if raw is not None else 'GET', '/api/'+route, raw, headers)
                reply = conn.getresponse()
                return reply.status, json.load(reply)

        original = store.snapshot(db)
        with jobs._transaction(db) as connection:
            flows = orchestrator.read(connection)
            runs = jobs.read(connection, include_results=False)
        status, view = request('observe')
        assert status == 200 and view['roles'] == agent_models.ROLES
        key = view['nonce']
        local = [p for p in view['projects'] if not p.get('linked')]
        assert len(local) + len(view['trash']) == len(original['projects'])
        assert not {'events','jobs','flows','usage','execution'}.intersection(view)
        p = next(project for project in view['projects'] if project['id'] == view['project'])
        pid = p['id']
        selected = [j for j in runs if j['project_id'] == pid]
        assert sum(t['jobs'] for t in view['tasks']) == len(selected)
        assert all(t['active'] <= t['jobs'] for t in view['tasks'])
        local_flows = [f for f in flows if f['project_id'] == pid]
        if local_flows:
            flow = max(local_flows, key=lambda f: sum(len(n['depends']) for n in f['nodes'].values()))
            query = urlencode(dict(project=pid, task=flow['task_id']))
            code, page = request('observe?'+query)
            assert code == 200 and page['detail']['id'] == flow['task_id']
            nodes = page['detail']['graph']['nodes']
            for name, node in flow['nodes'].items():
                assert nodes[name]['depends'] == node['depends'] and nodes[name]['title'] == node['title']
                if node['jobs']:
                    job = next(j for j in selected if j['request_id'] == node['jobs'][-1])
                    report = nodes[name]['latest']
                    assert report['actual'] == job['receipts'].get('thread',{}).get('model')
                    assert report['requested'] == job['model']
                    assert report['cached'] == job['cached'] and report['used'] == job['used']
                    assert not {'result','receipts','thread_id','turn_id'}.intersection(report)
        assert request('observe?task=a&task=b')[0] != 200
        for path in ('run', 'command', 'creation', 'control', 'setup', 'plan', 'dispatch', 'goal', 'flow',
                     'idea', 'permission', 'delivery', 'git/commit', 'git/publish', 'reconcile', 'measure'):
            assert request(path, body={}, token=key)[0] == 404
        assert request('local', body={'action':'recover'}, token=key)[0] == 403
        assert store.snapshot(db) == original
        prefs = view['preference']
        new = {k:next(m for m in view['channels'] if m != v) for k,v in prefs['models'].items()}
        cmd = dict(project_id=pid, created_at=p['created_at'], revision=prefs['revision'], models=new)
        for token in (None, key + '.'):
            code, rejected = request('agent-models', body=cmd, token=token)
            assert code == 403 and rejected['error']
        for bad in (dict(cmd, models={}), dict(cmd, models=dict(new,review='')), dict(cmd,task_id=''),
                    dict(cmd, created_at=''), dict(cmd, revision=True)):
            assert request('agent-models', body=bad, token=key)[0] in (400,409)
        assert store.snapshot(db) == original
        with ThreadPoolExecutor(max_workers=2) as pool:
            answers = list(pool.map(lambda _: request('agent-models',body=cmd,token=key), range(2)))
        assert sorted(r[0] for r in answers) == [200,409]
        updated = observer.read(db, pid)['preference']
        assert updated['models'] == new and updated['revision'] > prefs['revision']
        assert agent_models.selection(store.snapshot(db)['events'],pid) == updated
        assert request('agent-models', body=dict(cmd, **updated), token=key) == (200,updated)
        assert request('agent-models', body=dict(cmd, revision=updated['revision'],models=prefs['models']),
                       token=key)[0] == 200
        assert observer.read(db, pid)['preference']['models'] == prefs['models']
        after = store.snapshot(db)
        assert after['events'][:-2] == original['events'] and all(
            after[k] == original[k] for k in ('tasks','projects'))
        with read_only(db) as conn:
            assert not conn.execute('PRAGMA foreign_key_check').fetchall()
        with jobs._transaction(db) as conn:
            assert jobs.read(conn, include_results=False) == runs
        with TemporaryDirectory(prefix='continuum-project-') as temp:
            root = Path(temp).resolve()
            add = dict(action='add', root=str(root), name='')
            code, result = request('project-records', body=add, token=key)
            assert code == 200 and request('project-records', body=add, token=key) == (
                200, dict(result, existing=True))
            query = 'observe?' + urlencode(result)
            code, fresh = request(query)
            project = next(x for x in fresh['projects'] if x['id'] == result['project'])
            assert code == 200 and fresh['project'] == project['id'] and not fresh['tasks']
            config = dict(project_id=project['id'], created_at=project['created_at'],
                          revision=fresh['policy']['revision'], context=dict(fresh['policy']['context'], mode='ask'))
            code, change = request('agent-models', body=config, token=key)
            assert code == 200 and change['context'] == config['context']
            assert request(query)[1]['policy'] == change and request('observe')[1]['policy'] == view['policy']
            strategy = fresh['repair']
            repair = dict(project_id=project['id'], created_at=project['created_at'], scope='project',
                          revision=strategy['revision'], repair=dict(strategy['repair'], checks=7))
            assert request('agent-models', body=repair)[0] == 403
            code, saved = request('agent-models', body=repair, token=key)
            assert code == 200 and not saved['inherited'] and saved['repair']['checks'] == 7
            assert request('agent-models', body=repair, token=key)[0] == 409
            assert request(query)[1]['repair'] == saved
            restore = dict(repair, revision=saved['revision'], repair=None)
            assert request('agent-models', body=restore, token=key)[1]['inherited']
            data, current = observer.snapshot(db)
            assert current == runs and data['tasks'] == after['tasks'] and not list(root.iterdir())
        print('Primary tasks',len(view['tasks']),'runs',len(selected),'historical workflows', len(local_flows))
        print('Historical graph, receipts, old write routes, stale revision, concurrent and no-op preference checks passed.')


if __name__ == '__main__':
    verify()
