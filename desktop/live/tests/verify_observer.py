"""Read actual tasks in an isolated database backup. Never start a Codex turn or open a page."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.client import HTTPConnection
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlencode
from unittest.mock import patch

from verify_live import ADDRESS, LIVE_PORT, backup, isolated_service, origin, read_only
import agent_models
import jobs
import observer
import orchestrator
import store


def check_usage():
    job = dict(project_id='p', task_id='t', request_id='r', thread_id='child', turn_id='turn',
               model='model', result=None, progress='', created_at='a', updated_at='b',
               used=20, input_tokens=12, output_tokens=8, cached=5, receipts={})
    for status, receipts in [('unknown', {}), ('failed', {'finished': {'reconciled': True}})]:
        row = observer.compact(dict(job, status=status, receipts=receipts), [], 'test')
        assert row['used'] is None and row['cached'] is None
        assert row['partial'] == {'used': 20, 'cached': 5}
        assert not {'result', 'receipts', 'thread_id', 'turn_id'}.intersection(row)
    for status in ('completed', 'failed', 'running'):
        row = observer.compact(dict(job, status=status), [], 'test')
        assert row['used'] == 20 and row['cached'] == 5 and not row.get('partial')
    absent = observer.compact(dict(job, status='failed', turn_id=None), [], 'test')
    assert absent['used'] is None and absent['cached'] is None and not absent.get('partial')


def check_activity(data, runs, pid):
    # Change only the isolated read model. Queued or uncertain jobs must never
    # contribute to the running count or label a role as working.
    example = next((r for r in runs if r['project_id']==pid), None)
    if not example:
        return
    for phase in ('starting','queued','unknown','running'):
        row = dict(example, status=phase)
        tasks = observer.project_view(data, [row], {}, pid, None, summary=True)['tasks']
        target, = [t for t in tasks if t['jobs']]
        assert target['active']==1 and target['running']==int(phase=='running')
        if target['status']!='approval':
            assert target['status']==('executing' if phase=='running' else phase)
        assert phase=='running' or not target['working']


def check_remote(request, key, pid):
    import subprocess
    route = 'git/branches'
    query = 'git?' + urlencode(dict(project=pid, details=1))
    targets = {'up':'github.com/test/one','mirror':'github.com/test/two'}
    cmd = dict(project=pid, remotes=targets)
    with TemporaryDirectory() as tmp, patch('git_workspace.project_root', return_value=Path(tmp)), \
            patch('git_targets.contact') as contact:
        def git(*args):
            return subprocess.check_output(['git','-C',tmp,*args])
        git('init','-q')
        for name, address in targets.items():
            git('remote','add',name,'https://'+address+'.git')
        git('remote','set-url','--push','up','https://github.com/test/other')
        config = (Path(tmp)/'.git/config').read_bytes()
        def snapshots():
            code, data = request(query,token=key)
            assert code==200 and data['state']=='repository', data
            return {r['name']:r.get('snapshot') for r in data['remotes']}
        assert not any(snapshots().values())
        assert request(route,body=cmd)[0]==403
        for bad in (dict(cmd,project='LINK-x'),dict(cmd,remotes={'up':'github.com/test/other'}),
                    dict(cmd,auth=True),dict(cmd,remotes={'bogus':targets['up']})):
            assert request(route,body=bad,token=key)[0] in (400,409)
        contact.assert_not_called()
        contact.return_value=('a'*40+'\trefs/heads/更新\n').encode()
        assert request(route,body=cmd,token=key)[0]==200
        first = snapshots()
        assert first['up']['branches']==[dict(name='更新',id='a'*40)]
        assert contact.call_count==2
        for args, kwargs in contact.call_args_list:
            assert args[4]==['ls-remote','--refs','--heads','--',args[2]] and kwargs['isolated']
            assert args[2] in ['https://'+v for v in targets.values()]
        contact.side_effect=lambda *a,**kw: b'' if a[2].endswith('/one') else b'bad'
        assert request(route,body=cmd,token=key)[0]==200
        after = snapshots()
        assert after['up']['branches']==[] and after['mirror']==dict(first['mirror'],failed=True)
        assert (Path(tmp)/'.git/config').read_bytes()==config and not git('for-each-ref')
        git('remote','set-url','up','https://github.com/test/changed')
        assert snapshots()['up'] is None
        assert request(route,body=cmd,token=key)[0]==409 and contact.call_count==4


def verify():
    check_usage()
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
        status, home = request('observe?home=1')
        assert status==200 and not home.get('project') and not home.get('detail')
        assert request('observe?home=1&project=x')[0]==400
        card = next(p for p in home['projects'] if p['id']==view['project'])
        assert card['total']==sum(not t.get('history_of') for t in view['tasks'])
        assert not any(p['status']=='trashed' for p in home['projects'])
        local = [p for p in view['projects'] if not p.get('linked')]
        assert len(local) + len(view['trash']) == len(original['projects'])
        assert not {'events','jobs','flows','usage','execution'}.intersection(view)
        p = next(project for project in view['projects'] if project['id'] == view['project'])
        pid = p['id']
        check_activity(observer.snapshot(db)[0],runs,pid)
        check_remote(request, key, pid)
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
                    if job['status'] == 'unknown' or job['receipts'].get('finished', {}).get('reconciled'):
                        assert report['used'] is None and report['cached'] is None
                        assert report['partial'] == {k:job[k] for k in ('used','cached')}
                    elif job['status'] == 'failed' and not job['turn_id']:
                        assert report['used'] is None and report['cached'] is None
                    else:
                        assert report['cached'] == job['cached'] and report['used'] == job['used']
                    assert not {'result','receipts','thread_id','turn_id'}.intersection(report)
        assert request('observe?task=a&task=b')[0] != 200
        for path in ('run', 'command', 'creation', 'control', 'setup', 'plan', 'dispatch', 'goal', 'flow',
                     'idea', 'permission', 'delivery', 'git/commit', 'git/publish', 'reconcile', 'measure'):
            assert request(path, body={}, token=key)[0] == 404
        for action in ('recover','protect','preview','release.check','release.create','delivery.publish'):
            assert request('local', body={'action':action}, token=key)[0] == 403
        with patch('node_runtime._run') as run:
            assert request('local?node')[0] == 403
            assert request('local?node', token=key)[0] == 200
            assert request('local', body={'action':'check-node'})[0] == 403
            assert request('local', body={'action':'check-node','path':'node'}, token=key)[0] == 403
            run.assert_not_called()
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
            initial = dict(models=new,context=dict(mode='notice', warn=62, at=80),
                           repair=dict(home['initial']['repair']['shared'], checks=5))
            for invalid in (dict(initial,repair={}),dict(initial,models={}),dict(initial,context=None)):
                assert request('project-records',body=dict(add,initial=invalid),token=key)[0] in (400,409)
                assert store.snapshot(db)==after
            code, result = request('project-records', body=dict(add,initial=initial), token=key)
            assert code == 200 and request('project-records', body=add, token=key) == (
                200, dict(result, existing=True))
            query = 'observe?' + urlencode(result)
            code, fresh = request(query)
            assert fresh['policy']['context']==initial['context'] and fresh['preference']['models']==new
            assert fresh['repair']['repair']==initial['repair'] and not fresh['repair']['inherited']
            other = dict(initial,context=dict(initial['context'],mode='off'))
            assert request('project-records',body=dict(add,initial=other),token=key)[1]['existing']
            assert request(query)[1]['policy']==fresh['policy']
            project = next(x for x in fresh['projects'] if x['id'] == result['project'])
            assert code == 200 and fresh['project'] == project['id'] and not fresh['tasks']
            git = 'git?' + urlencode(result)
            assert request(git)[0] == 403
            for bad in ('&details=0','&details=1&brief=1','&ref=HEAD','&details=1&file=abc',
                        '&details=1&offset=-1','&details=1&commit=HEAD','&details=1&details=1'):
                assert request(git + bad, token=key)[0] == 400
            assert request(git + '&details=1', token=key)[1]['state'] == 'directory'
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
