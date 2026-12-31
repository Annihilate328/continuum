"""Exercise the combined archive with disposable 1.3/1.4 records, no real service or hook."""
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'tests'))
from compare_14 import baseline, LIVE, ENTRY


def verify(tmp, archive, tag):
    old, media, home, project = (tmp/n for n in ('旧版','新包','固定入口','隔离项目'))
    if tag == 'v1.3':
        baseline(old)
    else:
        baseline(old, tag, '98e65272428bb24c138128b9dbe7930e8e31a7b0')
    project.mkdir()
    with ZipFile(archive) as package:
        names = package.namelist()
        assert len(names)==len(set(names))
        assert all(not Path(n).is_absolute() and '\\' not in n and ':' not in n
                   and all(not p.startswith('.') for p in n.split('/')) for n in names)
        package.extractall(media)
    sys.path.insert(0, str(media/LIVE))
    import installation as setup
    import launch
    assert setup.ws.ROOT == media
    assert set(names)==set(setup.package(media))
    owner, request, backup_id = [str(uuid4()) for _ in range(3)]
    def call(program, args, data=None, *, refuse=False):
        result = subprocess.run([sys.executable,'-I','-B','-X','utf8',program,*args],
                cwd=project, input=json.dumps(data).encode(), capture_output=True,timeout=25,
                env=dict(os.environ,CODEX_HOME=str(tmp/'home'),CODEX_THREAD_ID=owner))
        assert (result.returncode!=0)==refuse, result.stderr.decode('utf8')
        if not refuse:
            return json.loads(result.stdout)

    def connect(root, *, refuse=False):
        return call(root/ENTRY.parent/'scripts/workflow.py',
                    ['connect',project,'--request-id',request],
                    dict(goal=request,profile='sensitive',reason=request),refuse=refuse)
    original = connect(old)
    code = ("import sys,json;sys.path.insert(0,sys.argv[1]);import maintenance;"
            "print(json.dumps(maintenance.backup(sys.argv[2],fresh=True)))")
    snapshot = call('-c',[code,old/LIVE,backup_id])
    folder = old/'records/live/backups'/backup_id
    before = (old/'records/live/control.db').read_bytes()
    # Use an ephemeral lock port solely inside this test process.
    real = socket.socket
    class Isolated(real):
        def bind(self, addr):
            assert addr == ('127.0.0.1',18769)
            return super().bind(('127.0.0.1',0))
    def deploy(*args, **kw):
        with patch.object(setup.socket, 'socket', Isolated):
            return setup.deploy(*args, **kw)
    def blocked(fn):
        try:
            fn()
        except (OSError, ValueError):
            return
        raise AssertionError('should have refused')
    fresh = tmp/'空安装'
    blocked(lambda: deploy(fresh, upgrade=True))
    deploy(fresh)
    blocked(lambda: deploy(fresh))
    blocked(lambda: deploy(fresh/'nested'))
    blocked(lambda: deploy(fresh/'records'/'nested'))
    assert call(fresh/setup.APP/LIVE/'launch.py',['--continuity'])['items']==[]
    # A successful upgrade must leave a slot eligible for rollback.
    extra = fresh/setup.APP/'untracked.txt'
    extra.write_bytes(b'keep')
    blocked(lambda: deploy(fresh, upgrade=True))
    assert extra.read_bytes() == b'keep'
    extra.rename(tmp/'untracked.txt')
    # Neither trial owns a stable installation.
    initial = (fresh/'records/live/control.db').read_bytes()
    for prefix in (b'trial-1.5-r4-', b'trial-1.5-'):
        for slot in (fresh/setup.APP, fresh/'records'):
            (slot/'.binding').write_bytes(prefix + b'a'*32)
        blocked(lambda: deploy(fresh, upgrade=True))
        call(fresh/setup.APP/LIVE/'launch.py',['--continuity'],refuse=True)
    assert (fresh/'records/live/control.db').read_bytes() == initial
    assert launch.PORT == setup.ws.PORT == 18769 and setup.VERSION == '1.5'
    with patch.object(launch.server, 'LocalServer') as listener:
        for port in (18775, 18776):
            blocked(lambda: launch.server.make_server(tmp/'blocked.db',port))
        listener.assert_not_called()
    blocked(lambda: deploy(home,backup=(folder,'0'*64)))
    assert not home.exists()
    backup = (folder,snapshot['sha256'])
    deploy(home,backup=backup)
    blocked(lambda: deploy(home,backup=backup))
    app = home/setup.APP
    ledger = home/'records/live/control.db'
    assert not (app/'records').exists() and not (ledger.parent/'access.json').exists()
    assert sha256(ledger.read_bytes()).hexdigest()==snapshot['sha256']
    def replay():
        current=connect(app)
        assert current['reused'] and all(current[k]==original[k] for k in
                          ('project','task','status','version','plan'))
        report=call(app/LIVE/'launch.py',['--continuity'])
        assert len(report['items'])==1 and report['items'][0]['task_id']==original['task']
    replay()
    safety = '''import sys,json
from pathlib import Path
sys.path.insert(0,sys.argv[1])
import workspaces as ws, creation_files, git_inventory, local_folder
sample = ws.DATA / 'sample'
sample.mkdir()
for check in (lambda: creation_files.directory(str(sample)), lambda: ws.project_root(ws.DATA),
              lambda: ws.external_project(ws.DATA.parent),
              lambda: local_folder.register(ws.DATA/'live/control.db',dict(action='add',root=str(ws.DATA),name=''))):
    try:
        check()
    except ValueError:
        continue
    raise AssertionError('managed data accepted as project')
assert not (ws.ROOT/'desktop/live/git_commit.py').exists()
assert git_inventory.safe_name('desktop/live/server.py')
assert not git_inventory.safe_name('../records/live/control.db')
print(json.dumps(True))'''
    assert call('-c',[safety,app/LIVE])
    # Distinguish releases by the quick guide, with its matching manifest.
    guide=media/'快速开始.txt'
    guide.write_bytes(guide.read_bytes()+b'\r\n')
    blocked(lambda: deploy(home, upgrade=True))
    index=media/setup.INDEX
    obj=json.loads(index.read_bytes())
    obj['files'][guide.name]=sha256(guide.read_bytes()).hexdigest()
    index.write_text(json.dumps(obj),'utf8')
    rename=Path.rename
    injected=[]
    def fail(path,target):
        if path.name.startswith('stage-') and target==app:
            injected.append(path)
            raise OSError('injected interrupted switch')
        return rename(path,target)
    prior=ledger.read_bytes()
    with patch.object(Path,'rename',fail):
        blocked(lambda: deploy(home, upgrade=True))
    assert injected and (app/guide.name).read_bytes()!=guide.read_bytes()
    replay()
    saved=deploy(home,upgrade=True)['rollback']
    connect(home/saved,refuse=True)
    assert (app/guide.name).read_bytes()==guide.read_bytes()
    replay()
    blocked(lambda: deploy(home, previous='../other'))
    blocked(lambda: deploy(fresh, previous=saved))
    # Never activate an unlisted file. A damaged current slot can still be moved aside.
    extra = home/saved/'unexpected.txt'
    extra.write_bytes(b'unknown')
    blocked(lambda: deploy(home,previous=saved))
    extra.rename(tmp/'preserved.txt')
    (app/guide.name).write_bytes(b'damaged')
    next_slot=deploy(home,previous=saved)['rollback']
    replay()
    assert (app/guide.name).read_bytes()!=guide.read_bytes() and ledger.read_bytes()==prior
    # Power cut between slot renames.
    interrupted='saved-'+uuid4().hex
    app.rename(home/interrupted)
    deploy(home,previous=interrupted)
    replay()
    assert (home/next_slot/guide.name).read_bytes()==b'damaged'
    assert before==(old/'records/live/control.db').read_bytes() and connect(old)['reused']
    assert len(setup.diagnose('free',old/ENTRY,home)['issues'])==2
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(self.server.info).encode())
    with HTTPServer(('127.0.0.1',0),Handler) as http:
        thread=Thread(target=http.serve_forever,daemon=True)
        thread.start()
        try:
            for field, value in [('workspace','other'),('version','1.4')]:
                http.info=dict(launch.maintenance.identity(),**{field:value})
                assert launch.inspect_endpoint(http.server_port)==('occupied',field)
        finally:
            http.shutdown()
            thread.join()
    print(tag, 'Fresh stable, trial bindings refused, migration, hash mismatch, original request, slot failure, rollback, interruption, service conflicts OK')


if __name__ == '__main__':
    if not __debug__ or os.name!='nt':
        raise SystemExit('Run with Windows and assertions enabled')
    if len(sys.argv)==2:
        for tag in ('v1.3','v1.4'):
            subprocess.run([sys.executable,'-I','-B','-X','utf8',__file__,sys.argv[1],tag],check=True)
    else:
        with TemporaryDirectory() as tmp:
            verify(Path(tmp).resolve(),Path(sys.argv[1]).resolve(),sys.argv[2])
