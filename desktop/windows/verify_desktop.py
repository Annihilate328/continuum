"""Exercise a WebView2 window on an isolated loopback service without any host execution."""
from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from urllib.request import Request, urlopen
from uuid import uuid4

from build import assemble
import store


def free_port():
    with closing(socket.socket()) as sock:
        sock.bind(('127.0.0.1',0))
        port = sock.getsockname()[1]
        assert port not in (18769, 18775, 18776)
        return port


def wait_for(file, proc, timeout=55):
    deadline = time.monotonic()+timeout
    while time.monotonic() < deadline:
        if file.is_file() and file.stat().st_size:
            return file.read_text(encoding='utf-8-sig')
        if proc.poll() is not None:
            break
        time.sleep(.1)
    failure = file.parent / 'failed.txt'
    raise RuntimeError(failure.read_text('utf-8-sig') if failure.exists() else '未取得窗口回执')


def main(tmp, sdk):
    if not __debug__:
        raise RuntimeError('验收必须启用断言，请关闭 Python 优化模式。')
    root = tmp / '独立窗口 核查'
    assemble(sdk, root, probe=True)
    (root / '.desktop-probe').write_text(str(root), encoding='utf8')
    (root / '.continuum-demo').write_text(str(root), encoding='utf8')
    port = free_port()
    url = f'http://127.0.0.1:{port}/'
    project = tmp / '测试项目'
    project.mkdir()
    db = root / 'records/live/control.db'
    cli = root / 'desktop/live/dialogue.py'
    env = dict(os.environ, CODEX_HOME=str(tmp / 'empty'), CODEX_THREAD_ID=str(uuid4()),
               CONTINUUM_TEST_PORT=str(port))
    def record(args, obj):
        return json.loads(subprocess.check_output([sys.executable,'-I','-B','-X','utf8',cli,'--project',project,*args],
                    input=json.dumps(obj).encode(),env=env,cwd=project,timeout=30))
    item = record(['--connect','--request-id',str(uuid4())],dict(goal='中文验收', profile='simple', reason='核对'))
    tid = item['task']
    env['CONTINUUM_TEST_ROUTE'] = '#task?p=' + item['project'] + '&t=' + tid
    def rejected_demo(*args):
        failed = root / 'failed.txt'
        assert subprocess.run([root/'Continuum.exe', '--demo', *args], env=env, cwd=root,
                              timeout=12).returncode == 1
        assert failed.is_file()
        failed.unlink()

    for invalid in ('1024', '18769', '18775', '18776', '65536', 'abc'):
        rejected_demo(invalid)
    marker = root / '.continuum-demo'
    marker.write_text(str(root) + '\n', encoding='utf8')
    rejected_demo(str(port))
    marker.write_text(str(root), encoding='utf8')
    access = db.with_name('access.json')
    access.write_text('{}', encoding='utf8')
    rejected_demo(str(port))
    access.unlink()
    api = url+'api/observe?project='+item['project']+'&task='+tid
    def run(folder=root):
        args = ['--demo', str(port)] if folder == root else []
        return subprocess.Popen([folder/'Continuum.exe', *args],env=env,cwd=folder)
    def stop():
        try:
            with urlopen(api, timeout=3) as reply:
                state = json.load(reply)
            if state.get('project') != item['project'] or state.get('detail',{}).get('id') != tid:
                return
            req = Request(url+'api/local',data=b'{"action":"stop","confirm":"idle-only"}',
                          headers={'Origin':url[:-1],'Content-Type':'application/json','X-Continuum':state['nonce']})
            with urlopen(req, timeout=6) as reply:
                assert json.load(reply)['stopping']
        except OSError as exc:
            print('Test service shutdown failed', exc)
            raise

    cold, warm, restarted = [], [], []
    missing = tmp / '缺件'
    missing.mkdir()
    shutil.copyfile(root/'Continuum.exe', missing/'Continuum.exe')
    assert run(missing).wait(12)==1 and '缺少' in (missing/'failed.txt').read_text('utf-8-sig')
    busy = tmp / '同端口'
    busy.mkdir()
    (busy / '.desktop-probe').write_text(str(busy), encoding='utf8')
    for name in ('Continuum.exe','Microsoft.Web.WebView2.Core.dll','Microsoft.Web.WebView2.WinForms.dll','WebView2Loader.dll'):
        shutil.copyfile(root/name,busy/name)
    shutil.copytree(root/'desktop', busy/'desktop')
    # The second portable copy needs its manifest to resolve the embedded Skill helpers.
    shutil.copyfile(root/'CONTINUUM-MANIFEST.json', busy/'CONTINUUM-MANIFEST.json')
    ready, restored, done = [root/name for name in ('ready.txt','restored.txt','exit.txt')]
    try:
        for metrics in (cold, warm, restarted):
            start = time.monotonic()
            proc = run()
            try:
                handle, state, memory = wait_for(ready,proc).split('|')
                metrics.extend([round(time.monotonic()-start,2),round(int(memory)/1048576,1)])
                assert state == ('started' if metrics is cold else 'reused')
                assert run().wait(12)==0
                assert wait_for(restored,proc,6)==handle
                if metrics is cold:
                    assert (root/'records/window/Trial-1.5-R4').is_dir()
                    assert run(busy).wait(15)==1
                    assert '其他工作区' in (busy/'failed.txt').read_text('utf-8-sig')
                    assert not (busy/'records').exists()
                if metrics is warm:
                    proc.kill()
                    proc.wait(6)
                else:
                    done.touch()
                    assert proc.wait(12)==0
                with urlopen(api,timeout=5) as response:
                    view = json.load(response)
                assert view['detail']['id']==tid and view['detail']['goal']=='中文验收'
                assert view['tasks'][0]['status']=='running' and not view['detail']['jobs']
                for flag in (ready, restored, done):
                    flag.unlink(missing_ok=True)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(6)
        # Restart the service after removing the demo marker. The server reads
        # the marker at startup, so reusing the demo service would mask this path.
        stop()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            try:
                with urlopen(url + 'api/identity', timeout=1):
                    pass
            except OSError:
                break
            time.sleep(.1)
        else:
            raise RuntimeError('演示服务未退出')
        (root / '.continuum-demo').unlink()
        proc = subprocess.Popen([root/'Continuum.exe'], env=env, cwd=root)
        try:
            handle, state, memory = wait_for(ready, proc).split('|')
            assert state == 'started'
            with urlopen(url + 'api/observe?operations=1', timeout=5) as response:
                assert not json.load(response)['demo']
            done.touch()
            assert proc.wait(12) == 0
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(6)
        assert len(store.snapshot(db)['tasks'])==1
        record(['--record','--task',tid],dict(action='task.transition',status='completed',
                                             expected_version=2,evidence='已核实'))
        print('WebView2 x64 / seconds to tested render and window working set MiB',
              dict(cold=cold,warm=warm,after_crash=restarted))
        print('演示总览、普通窗口任务深链与中文详情、100/125/150% 缩放、导航限制、窗口激活、服务复用、端口冲突、缺件和任务连续性通过')
    finally:
        stop()
        time.sleep(2)


if __name__ == '__main__':
    with TemporaryDirectory() as folder:
        main(Path(folder).resolve(),Path(sys.argv[1]).resolve())
