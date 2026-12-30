"""Unpack the real runtime, start an isolated loopback service and migrate one genuine project."""
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import urlopen, Request
from zipfile import ZipFile
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import uuid

from verify_live import LIVE as LIVE  # Set up the local module search path.
import portable


def unpack(raw,path):
    assert path.parent.resolve().parent == Path(tempfile.gettempdir()).resolve()
    assert path.parent.name.startswith('continuum-portable-')
    path.mkdir()
    with ZipFile(io.BytesIO(raw)) as archive:
        files=archive.namelist()
        assert len(set(v.casefold() for v in files))==len(files)
        assert set(files)==set(portable.payloads())
        for name in files:
            assert not any(v.startswith('.') or ':' in v for v in name.split('/'))
            assert not name.startswith('/') and '\\' not in name
            assert name in ('start.cmd','desktop/icons.js','README.md',portable.MANIFEST) or (
                   name.startswith('desktop/live/') and name.count('/')==2 and name.endswith(('.py','.js','.html','.cmd','.css')))
            out=path/name
            assert out.resolve().is_relative_to(path.resolve())
            out.parent.mkdir(exist_ok=True,parents=True)
            out.write_bytes(archive.read(name))
        manifest=json.loads((path/portable.MANIFEST).read_text('utf8'))
        assert set(manifest['files'])==set(files)-{portable.MANIFEST}
        assert all(hashlib.sha256((path/k).read_bytes()).hexdigest()==v for k,v in manifest['files'].items())
    assert not (path/'records').exists()
    assert (path/'desktop/live/native_team.py').is_file()
    assert not any((path/'desktop/live'/n).exists() for n in
                   ('index.html','app.js','decision_view.js','delivery.py','local_release.py','operator_prompt.py',
                    'autonomy.py','git_commit.py','push_refs.py','push_outcome.py'))


def python(code):
    return [sys.executable,'-E','-s','-B','-X','utf8','-c',
            "import sys;sys.path.insert(0,'desktop/live');"+code]


def local(path,code,*args,ok=True):
    result=subprocess.run(python(code)+list(args),cwd=path,capture_output=True,
                          encoding='utf-8',timeout=25)
    if ok and result.returncode:
        raise RuntimeError(result.stderr[-650:])
    if not ok:
        assert result.returncode
    return result.stdout.strip()


@contextmanager
def service(path):
    code="""import _thread,threading,server
def terminate(url):
    def close():
        sys.stdin.readline()
        _thread.interrupt_main()
    threading.Thread(target=close,daemon=True).start()
try:
    server.run_local(isolated=True,on_ready=terminate)
except KeyboardInterrupt:
    pass
"""
    with subprocess.Popen(python(code),cwd=path,stdout=subprocess.PIPE,stdin=subprocess.PIPE,
                          text=True,encoding='utf-8',creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)) as proc:
        try:
            url=proc.stdout.readline().strip()
            port=urlsplit(url).port
            assert 1024<port<65536 and port not in (18769,18775,18776) and url=='http://127.0.0.1:'+str(port)+'/'
            def state():
                with urlopen(url+'api/state',timeout=6) as r:
                    return json.load(r)
            current=state()
            assert current['delivery_ready'] is None
            assert not current['execution'] and not current['jobs'] and not current['metering']
            with urlopen(Request(url+'api/local',headers={'X-Continuum':current['nonce']}),timeout=8) as r:
                result=json.load(r)
                assert not any(i['required'] and i['status']!='ok' for i in result['items'])
                assert not result['profile'] and any(i['id']=='host' and i['status']=='unknown' for i in result['items'])
            yield port,state
        finally:
            if proc.poll() is None:
                proc.stdin.write('\n')
                proc.stdin.flush()
                assert proc.wait(timeout=10)==0


def verify():
    raw=portable.build()
    assert portable.build()==raw
    if len(sys.argv)>1:
        assert Path(sys.argv[1]).read_bytes()==raw
    with tempfile.TemporaryDirectory(prefix='continuum-portable-') as folder:
        target=Path(folder).resolve()
        initial=target/'解压 便携工作区'
        restored=target/'恢复 副本'
        unpack(raw,initial)
        unpack(raw,restored)
        # Record this actual verification via the local ledger, without issuing
        # any chat, creating a pretend host response or loading a console page.
        goal = 'Verify the unpacked runtime against ' + hashlib.sha256(raw).hexdigest()
        source = target / '验收输入'
        source.mkdir()
        local(initial,'import launch;launch.check()')
        diagnostics = local(initial, "import launch; launch.main()", '--check')
        assert '原对话' in diagnostics and '本机维护中' not in diagnostics
        assert 'JavaScript 预设检查' in diagnostics
        # Unpacked recipients must be able to reproduce this file, too.
        rebuilt=local(initial,'import portable,hashlib;print(hashlib.sha256(portable.build()).hexdigest())')
        assert rebuilt==hashlib.sha256(raw).hexdigest(), 'unpacked program failed to reproduce the source build'
        local(initial,"import git_inventory;assert 'desktop/live/server.py' in git_inventory.payload_names()")
        with service(initial) as (port,state):
            start=state()
            assert all(not start[k] for k in ('projects','tasks','events','jobs','templates','approvals'))
            import urllib.error
            url = f'http://127.0.0.1:{port}/api/'
            with urlopen(url + 'observe', timeout=5) as response:
                view = json.load(response)
                assert not view['projects'] and not view['tasks'] and view['detail'] is None
            headers = {'Origin':url[:-5], 'X-Continuum':view['nonce'], 'Content-Type':'application/json'}
            with urlopen(Request(url+'local', data=b'{"action":"check-node"}', headers=headers), timeout=12) as r:
                node=json.load(r)
                assert node['text'] in diagnostics and node['available']==('语法检查可用' in diagnostics)
            for old_path in ('command','creation','dispatch','run','control','git/commit','git/publish'):
                try:
                    urlopen(Request(url+old_path,data=b'{}',headers=headers),timeout=5)
                except urllib.error.HTTPError as exc:
                    assert exc.code == 404, (old_path,exc.code)
                else:
                    raise AssertionError(old_path)
            assert not state()['events']
            if os.environ.get('CODEX_THREAD_ID'):
                code = """import dialogue, json
r=dialogue.record_native(sys.argv[1],None,dict(action='task.create',goal=sys.argv[2]))
print(json.dumps(r))"""
                native=json.loads(local(initial, code, str(source), goal))
                assert native['status']=='running' and native['version']==2
            else:
                code = """import store,server
base=dict(project_id=sys.argv[2][-12:],source='verify_portable')
store.apply(server.DB,dict(base,action='project.create',name=sys.argv[2][-12:],root=sys.argv[1]))
store.apply(server.DB,dict(base,action='task.create',task_id=sys.argv[2][-12:],title=sys.argv[2],evidence=sys.argv[2]))
store.apply(server.DB,dict(base,action='task.transition',task_id=sys.argv[2][-12:],expected_version=1,status='running'))"""
                local(initial,code,str(source),goal)
            end=state()
            assert len(end['projects'])==len(end['tasks'])==1 and not end['execution']
            assert end['tasks'][0]['status']=='running' and end['events'][1]['evidence']==goal
            assert not any(end[k] for k in ('jobs','queue','flows','templates','approvals'))
            with urlopen(url+'observe',timeout=5) as response:
                view=json.load(response)
                assert view['tasks'][0]['id']==end['tasks'][0]['id'] and not view['detail']['jobs']
            if os.environ.get('CODEX_THREAD_ID'):
                assert view['detail']['native']==os.environ['CODEX_THREAD_ID']
            assert not list(source.iterdir())
        ident=str(uuid.uuid4())
        item=json.loads(local(initial,"import maintenance,json;print(json.dumps(maintenance.backup(sys.argv[1])))",ident))
        assert item['counts']==dict(projects=1,tasks=1,events=len(end["events"]),workflows=0,jobs=0)
        key=Path('records/live/backups')/ident
        (restored/key).mkdir(parents=True)
        for name in ('manifest.json','control.db'):
            shutil.copyfile(initial/key/name,restored/key/name)
        code="import maintenance;print(maintenance.recover(sys.argv[1],sys.argv[2],missing=True)['sha256'])"
        assert local(restored,code,ident,item['sha256'])==item['sha256']
        local(restored,code,ident,item['sha256'],ok=False)
        assert not (restored/'records/live/access.json').exists()
        with service(restored) as (port,state):
            post=state()
            assert all(post[k]==end[k] for k in ('projects','tasks','events'))
            assert not any(post[k] for k in ('jobs','execution','templates','flows','queue','approvals','host_actions','metering'))
        print('Reproducible program-only package',len(portable.payloads()),hashlib.sha256(raw).hexdigest(),
              'first launch + viewer-only + one local task + missing-database restore + overwrite refused + zero execution')


if __name__=='__main__':
    verify()
