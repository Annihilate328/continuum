"""Offline HTTP checks using disposable ledgers and loopback only."""
from contextlib import contextmanager
from http.client import HTTPConnection
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import threading
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import maintenance
import project_links
import run_control
import server
import store


@contextmanager
def service(path, *, review=False):
    with server.make_server(path, port=0) as http:
        http.review_only = review
        thread = threading.Thread(target=http.serve_forever, kwargs={'poll_interval': .05})
        thread.start()
        try:
            yield http
        finally:
            http.shutdown()
            thread.join(5)
            assert not thread.is_alive()


def request(http, route, body=None, headers=None):
    conn = HTTPConnection('127.0.0.1', http.server_port, timeout=5)
    try:
        conn.request('GET' if body is None else 'POST', route,
                     body=None if body is None else json.dumps(body).encode('utf8'),
                     headers=headers or {})
        response = conn.getresponse()
        return response.status, json.loads(response.read())
    finally:
        conn.close()


def auth(http):
    return {'Origin': 'http://127.0.0.1:' + str(http.server_port),
            'X-Continuum': http.nonce, 'X-Continuum-Workspace': maintenance.identity()['workspace'],
            'Content-Type': 'application/json'}


class Operations(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.db = self.tmp / 'records/live/control.db'
        self.db.parent.mkdir(parents=True)

    def create(self, pid):
        root = self.tmp / pid
        root.mkdir()
        store.apply(self.db, dict(action='project.create', project_id=pid, name=pid,
                                  root=str(root), source='test'))
        store.apply(self.db, dict(action='task.create', project_id=pid, task_id='task',
                                  title=pid, source='test'))

    def test_empty_and_query_validation(self):
        with service(self.db) as http:
            status, view = request(http, '/api/observe?operations=1')
            self.assertEqual(status, 200)
            self.assertEqual(view['projects'], [])
            self.assertTrue(view['channels'])
            self.assertEqual(view['channels'], request(http, '/api/observe?home=1')[1]['channels'])
            self.assertFalse(self.db.exists())
            for query in ('operations=0', 'operations=', 'operations=1&project=x',
                          'agents=1', 'agents=1&project=', 'agents=0&project=x', 'agents=1&task=x',
                          'operations=1&operations=1', 'home=1&operations=1',
                          'operations=1&task=x', 'operations', 'unknown=1'):
                with self.subTest(query=query):
                    self.assertEqual(request(http, '/api/observe?' + query)[0], 400)

    def test_project_agents_only(self):
        self.create('one')
        self.create('two')
        with service(self.db) as http:
            for selected in ('two','one','absent'):
                status, view = request(http, '/api/observe?project='+selected+'&agents=1')
                self.assertEqual(status, 200)
                scoped = {p['id']:p['ops'] for p in view['projects'] if 'ops' in p}
                if selected == 'absent':
                    self.assertEqual(scoped, {})
                    self.assertNotIn('project', view)
                    continue
                self.assertEqual(view['project'], selected)
                self.assertIsNone(view['detail'])
                self.assertEqual(list(scoped), [selected])
                self.assertEqual(scoped[selected][0]['title'], selected)
                self.assertEqual(view['tasks'][0]['title'], selected)

    def test_projects_and_stale_link(self):
        self.create('one')
        self.create('two')
        foreign_root = self.tmp / 'foreign'
        foreign_root.mkdir()
        runtime = self.tmp / 'runtime'
        foreign_db = runtime / 'records/live/control.db'
        foreign_db.parent.mkdir(parents=True)
        store.apply(foreign_db, dict(action='project.create', project_id='foreign',
                    name='foreign', root=str(foreign_root), source='test'))
        link = project_links.change(self.db, dict(action='link', root=str(foreign_root),
                                                  runtime=str(runtime), name='linked'))['project']
        with service(self.db) as http:
            status, view = request(http, '/api/observe?operations=1')
            self.assertEqual(status, 200)
            projects = {p['id']:p for p in view['projects']}
            self.assertEqual(set(projects), {'one', 'two', link})
            self.assertEqual(projects['one']['ops'][0]['title'], 'one')
            self.assertEqual(projects['two']['ops'][0]['title'], 'two')
            self.assertEqual(projects[link]['ops'], [])
            def scoped_link():
                status, detail = request(http, '/api/observe?project='+link+'&agents=1')
                self.assertEqual(status, 200)
                self.assertEqual(detail['project'], link)
                self.assertFalse(any('ops' in p for p in detail['projects'] if p['id'] != link))
                return detail
            self.assertNotIn('linkError', scoped_link())
            linked_view=next(p for p in scoped_link()['projects'] if p['id']==link)
            self.assertNotIn('dispatch',linked_view)
            cmd=dict(action='pause',project_id=link,revision=1,global_revision=0,
                     created_at=linked_view['created_at'],reason='read only')
            self.assertEqual(request(http,'/api/project-control',cmd,auth(http))[0],409)
            # Global holds can be recorded under a project not present in this viewer.
            other = self.tmp / 'other'
            other.mkdir()
            store.apply(foreign_db, dict(action='project.create', project_id='other',
                        name='other', root=str(other), source='test'))
            revision = 0
            for pid, action in [('other','pause'), ('foreign','resume'),
                                ('foreign','pause'), ('other','resume')]:
                result = run_control.change(foreign_db, dict(action=action, project_id=pid,
                    revision=revision, reason='foreign hold reason'))
                revision = result['revision']
                status, view = request(http, '/api/observe?operations=1')
                self.assertEqual(status, 200)
                entry = next(p for p in view['projects'] if p['id'] == link)
                self.assertEqual(entry['sourcePaused'], action == 'pause')
                selected=scoped_link()
                self.assertEqual(next(p for p in selected['projects'] if p['id']==link)['sourcePaused'],action=='pause')
                self.assertNotIn('foreign hold reason',json.dumps(selected))
                self.assertFalse(view['control']['paused'])
                self.assertNotIn('foreign hold reason', json.dumps(view))
            foreign_root.rename(self.tmp / 'moved')
            self.assertNotIn('linkError',request(http, '/api/observe?project=two&agents=1')[1])
            self.assertTrue(scoped_link()['linkError'])
            status, view = request(http, '/api/observe?operations=1')
            self.assertEqual(status, 200)
            linked = next(p for p in view['projects'] if p['id'] == link)
            self.assertTrue(linked['unavailable'])
            self.assertEqual(linked['ops'], [])
            cmd = dict(action='pause', project_id=link, revision=0, reason='test')
            self.assertNotEqual(request(http, '/api/run-control', cmd, auth(http))[0], 200)

    def test_project_controls_and_identity(self):
        self.create('one')
        self.create('two')
        route='/api/project-control'
        with service(self.db) as http:
            headers=auth(http)
            def panel(pid):
                status, result = request(http, '/api/observe?panel=1&project='+pid)
                self.assertEqual(status,200)
                self.assertEqual([p['id'] for p in result['projects'] if 'dispatch' in p],[pid])
                return next(p for p in result['projects'] if p['id']==pid)
            p=panel('one')
            cmd=dict(action='pause',project_id='one',revision=p['dispatch']['revision'],
                     global_revision=p['dispatch']['globalRevision'],created_at=p['created_at'],reason='project pause')
            for missing in ('Origin','X-Continuum','X-Continuum-Workspace'):
                self.assertEqual(request(http,route,cmd,{k:v for k,v in headers.items() if k!=missing})[0],403)
            self.assertEqual(request(http,route,cmd,dict(headers,**{'X-Continuum-Workspace':'old'}))[0],403)
            self.assertNotEqual(request(http,'/api/run-control',cmd,headers)[0],200)
            self.assertEqual(request(http,route,cmd,headers)[0],200)
            self.assertEqual(request(http,route,cmd,headers)[0],409)
            self.assertEqual(panel('one')['dispatch']['history'][0]['reason'],'project pause')
            self.assertFalse(panel('two')['dispatch']['paused'])
            self.assertFalse(panel('two')['dispatch']['globalPaused'])
            self.assertFalse(panel('two')['dispatch']['history'])
        with service(self.db,review=True) as http:
            self.assertEqual(request(http,route,dict(cmd,action='resume',revision=2),auth(http))[0],403)

    def test_control_headers_conflict_and_review(self):
        self.create('one')
        cmd = dict(action='pause', project_id='one', revision=0, reason='test')
        with service(self.db) as http:
            headers = auth(http)
            for key in ('Origin', 'X-Continuum', 'X-Continuum-Workspace'):
                bad = dict(headers)
                del bad[key]
                self.assertEqual(request(http, '/api/run-control', cmd, bad)[0], 403)
            self.assertEqual(request(http, '/api/run-control', cmd,
                dict(headers, **{'X-Continuum-Workspace':'wrong'}))[0], 403)
            self.assertEqual(request(http, '/api/run-control', cmd,
                dict(headers, **{'Content-Type':'text/plain'}))[0], 415)
            status, paused = request(http, '/api/run-control', cmd, headers)
            self.assertEqual(status, 200)
            self.assertTrue(paused['paused'])
            self.assertEqual(request(http, '/api/run-control', cmd, headers)[0], 409)
            status, view = request(http, '/api/observe?operations=1')
            self.assertEqual(status, 200)
            self.assertEqual(view['control']['revision'], paused['revision'])
            resume = dict(cmd, action='resume', revision=paused['revision'])
            self.assertEqual(request(http, '/api/run-control', resume, headers)[0], 200)
        with service(self.db, review=True) as http:
            _, view = request(http, '/api/observe?operations=1')
            self.assertTrue(view['readonly'])
            self.assertFalse(view['canControl'])
            self.assertEqual(request(http, '/api/run-control', cmd, auth(http))[0], 403)

    def test_demo_only_control(self):
        self.create('one')
        (self.tmp / '.continuum-demo').write_bytes(str(self.tmp).encode('utf8'))
        with service(self.db) as http:
            _, view = request(http, '/api/observe?operations=1')
            self.assertTrue(view['demo'])
            self.assertTrue(view['readonly'])
            self.assertTrue(view['canControl'])
            headers = auth(http)
            self.assertEqual(request(http, '/api/project-records',
                dict(action='add', name='new', root=str(self.tmp)), headers)[0], 403)
            self.assertEqual(request(http, '/api/agent-models', {}, headers)[0], 403)
            cmd = dict(action='pause', project_id='one', revision=0, reason='demo')
            status, paused = request(http, '/api/run-control', cmd, headers)
            self.assertEqual(status, 200)
            status, resumed = request(http, '/api/run-control',
                dict(cmd, action='resume', revision=paused['revision']), headers)
            self.assertEqual(status, 200)
            self.assertFalse(resumed['paused'])
            self.assertEqual(len(store.snapshot(self.db)['projects']), 1)


if __name__ == '__main__':
    unittest.main()
