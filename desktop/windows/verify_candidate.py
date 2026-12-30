"""Joint readback of the two final archives on a disposable, isolated workspace."""
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.request import Request, urlopen
from uuid import uuid4
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT/'desktop/live/tests'), str(ROOT/'tools')]
from verify_portable import service
import portable
from package import read_inputs


def unpack(program, skill, output):
    if not __debug__:
        raise RuntimeError('验收必须启用断言，请关闭 Python 优化模式。')
    manifest = portable.payloads()
    with ZipFile(program) as package:
        fingerprints = json.loads(package.read('WINDOWS-SHA256.json'))
        extra = {'Continuum.exe', 'Microsoft.Web.WebView2.Core.dll', 'Microsoft.Web.WebView2.WinForms.dll',
                 'WebView2Loader.dll', 'WebView2-LICENSE.txt', 'WebView2-NOTICE.txt'}
        expected = set(manifest) | extra
        assert set(fingerprints) == expected and set(package.namelist()) == expected | {'WINDOWS-SHA256.json'}
        assert len(expected)+1==len(package.namelist())
        for name in expected:
            raw = package.read(name)
            assert sha256(raw).hexdigest()==fingerprints[name], name
            if name in manifest:
                assert raw==manifest[name], name
        assert 'CONTINUUM_TEST_PORT'.encode('utf-16-le') not in package.read('Continuum.exe')
        package.extractall(output)
    source = read_inputs()
    with ZipFile(skill) as package:
        assert package.namelist() == list(source)
        for name in package.namelist():
            parts = Path(name).parts
            assert parts[0]=='continuum' and not any(part.startswith('.') or ':' in part for part in parts)
            assert package.read(name) == source[name], name
        package.extractall(output/'skills')


def verify(program, skill, tmp):
    app, root, home = tmp/'程序集成', tmp/'验收项目', tmp/'home'
    root.mkdir()
    unpack(program, skill, app)
    entry = app/'skills/continuum/scripts'
    cli = app/'desktop/live/dialogue.py'
    owner, target, key, turn, desktop = (str(uuid4()) for _ in range(5))

    def call(who, program, args, obj=None, *, fail=False):
        run = subprocess.run([sys.executable,'-I','-B','-X','utf8',program,*args],cwd=root,timeout=30,
                             env=dict(os.environ, CODEX_HOME=str(home), CODEX_THREAD_ID=who),
                             input=json.dumps(obj).encode('utf8'),capture_output=True)
        assert bool(run.returncode)==fail and b'Traceback' not in run.stderr, run.stderr.decode('utf8')
        if not fail:
            return json.loads(run.stdout)

    payload = dict(goal=key,profile='development',reason=turn)
    def register(who):
        return call(who,entry/'workflow.py',['connect',root,'--request-id',key],payload)

    row = register(owner)
    assert Path(row['program'])==cli
    pid, tid = row['project'], row['task']
    options = ['--project',root,'--task',tid,'--record']
    def test(who, basis, status):
        part = dict(assignment_id=str(uuid4()),thread_id=str(uuid4()))
        work = call(who,cli,options,dict(part,action='agent.start',role='test',title=turn))
        return call(who,cli,options,dict(part,action='agent.finish',status=status,basis=basis,
                                         expected_version=work['version'],report=turn,evidence=turn))

    test(owner,'v1','rejected')
    with service(app) as (port, state):
        url = 'http://127.0.0.1:'+str(port)
        def view():
            with urlopen(url+'/api/observe?project='+pid+'&task='+tid,timeout=5) as r:
                return json.load(r)
        def operation():
            with urlopen(url+'/api/observe?operations=1', timeout=5) as r:
                page = json.load(r)
            assert not page['demo'] and len(page['projects']) == 1
            assert len(page['projects'][0]['ops']) == 1
            return page['projects'][0]['ops'][0]
        base = view()
        assert base['detail']['team']['rejections']==1
        cmd = dict(project_id=pid,created_at=base['projects'][0]['created_at'],revision=0,
                   context=dict(mode='auto',at=80,warn=75))
        with urlopen(Request(url+'/api/agent-models',data=json.dumps(cmd).encode(),headers={
                'Origin':url,'X-Continuum':base['nonce'],'Content-Type':'application/json'}),timeout=5) as reply:
            assert reply.status==200
        now = datetime.now(timezone.utc)
        path = home / now.strftime('sessions/%Y/%m/%d/rollout-%Y-%m-%dT%H-%M-%S-' + owner + '.jsonl')
        path.parent.mkdir(parents=True)
        info = dict(last_token_usage=dict(total_tokens=80),total_token_usage=dict(total_tokens=120),
                    model_context_window=100)
        path.write_text(''.join(json.dumps(dict(type='event_msg',timestamp=now.isoformat(),payload=e))+'\n'
                                for e in [dict(type='task_started',turn_id=turn),dict(type='token_count',info=info)]))
        hook = call(owner,entry/'context_hook.py',['--project',root,'--at','80'],
                    dict(hook_event_name='PostToolUse',session_id=owner,turn_id=turn,cwd=str(root),
                         transcript_path=str(path)))
        code = re.search(r'--from-hook ([a-f0-9]{32})',hook['hookSpecificOutput']['additionalContext'])[1]
        path.unlink()
        projects = [dict(projectId=desktop,hostId='local',projectKind='local',path=str(root),rootPaths=[str(root)])]
        note = root/'progress.md'
        note.write_text(key)
        grant = call(owner,cli,options+['--handoff-once'],dict(action='task.checkpoint',expected_version=2,
            checkpoint=note.name,sha256=sha256(note.read_bytes()).hexdigest(),pending=turn,
            stopped=True,can_finish=False,hook=dict(turn=turn,code=code),projects=projects))
        assert grant['action']=='create_once' and grant['remaining']==0 and str(entry.parent/'SKILL.md') in grant['request']['prompt']
        assert view()['tasks'][0]['status']=='handoff'
        pending = operation()
        assert pending['status']=='handoff' and pending['owner'] is None
        assert pending['transfers'][-1]['stage']=='frozen'
        assert pending['transfers'][-1]['percent']==80
        assert any(a['kind']=='transfer' for a in pending['alerts'])
        args = ['--root',root,'--ticket',grant['ticket']]
        call(owner,entry/'handoff.py',['bind',*args,'--target',target])
        assert call(target,entry/'handoff.py',['accept',*args])['action']=='accepted'
        accept = call(target,cli,options,dict(action='relay.accept',ticket=grant['ticket'],projects=projects))
        assert accept['task']==tid and accept['team']['missing']==['test']
        assert register(target)['reused']
        close = dict(action='task.transition',status='completed',basis='v2',evidence=key,expected_version=2)
        call(owner,cli,options,close,fail=True)
        call(target,cli,options,close,fail=True)
        test(target,'v2','accepted')
        call(target,cli,options,close)
        call(target,cli,options,close,fail=True)
        result = view()
        assert len(result['tasks'])==1 and result['tasks'][0]['status']=='completed'
        assert result['detail']['team']['basis']=='v2' and result['detail']['team']['rejections']==1
        assert result['detail']['monitoring']['transfer']['owner']==target
        assert grant['ticket'] not in json.dumps(result) and code not in json.dumps(result)
        finished = operation()
        assert finished['status']=='completed' and finished['owner']==target
        assert [t['stage'] for t in finished['transfers']]==['frozen','accepted']
        assert not any(a['kind']=='transfer' for a in finished['alerts'])
        assert finished['transfers'][-1]['source']==owner
        assert 'usage' not in finished and len(finished['agents'])==2
        assert all(secret not in json.dumps([pending,finished]) for secret in (code,grant['ticket']))
        data=state()
        assert not data['jobs'] and sum(e['status']=='completed' for e in data['events'])==1
        print('Combined archives: threshold, frozen, one transfer, rejected v1, retested v2, one closure OK')


if __name__ == '__main__':
    with TemporaryDirectory() as folder:
        verify(Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve(),Path(folder).resolve())
