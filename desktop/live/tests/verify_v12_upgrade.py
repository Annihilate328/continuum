"""Exercise 1.2 backup, candidate upgrade and clean rollback with no installed project data."""

from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[3]
BASE = 'aecb5058b58645f7a1907ccc893bcb37d7cd8844'
LIVE = Path('desktop/live')
SCRIPT = Path('skills/continuum/scripts')
DB = Path('records/live/control.db')


def source(path):
    return path.parent in (LIVE, SCRIPT) and not path.name.startswith('.') and (
        path.suffix == '.py' or path == LIVE / 'LOCAL.md')


def install(old, candidate):
    """Only known program files, never runtime folders or user records."""
    def git(*args):
        return subprocess.check_output(['git', *args], cwd=ROOT, timeout=30)

    assert git('rev-parse', 'v1.2^{commit}').decode().strip() == BASE
    files = [n for n in git('ls-tree', '-rz', '--name-only', BASE, '--', LIVE, SCRIPT)
             .decode().split('\0') if n and source(Path(n))]
    with ZipFile(BytesIO(git('archive', '--format=zip', BASE, '--', *files))) as archive:
        for name in files:
            dest = old / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(archive.read(name))
    for folder in (LIVE, SCRIPT):
        target = candidate / folder
        target.mkdir(parents=True)
        for path in (ROOT / folder).iterdir():
            if source(path.relative_to(ROOT)):
                assert path.resolve() == path and path.is_file()
                shutil.copyfile(path, target / path.name)


def verify(tmp):
    old, candidate, rollback = (tmp / name for name in ('旧版', '候选', '回退'))
    install(old, candidate)
    shutil.copytree(old, rollback)  # Clone the program before the first database exists.
    project = tmp / '测试 项目'
    project.mkdir()
    owner, request, backup_id = (str(uuid4()) for _ in range(3))
    goal = dict(goal=str(uuid4()), profile='development', reason=str(uuid4()))

    def call(*args, data=None, who=owner, refuse=False):
        result = subprocess.run([sys.executable, '-I', '-B', '-X', 'utf8', *args], cwd=project,
                                env=dict(os.environ, CODEX_THREAD_ID=who, CODEX_HOME=str(tmp / 'home')),
                                input=json.dumps(data).encode() if data else b'',
                                timeout=30, capture_output=True)
        assert bool(result.returncode) == refuse, (result.stderr, result.stdout)
        if refuse:
            assert b'Traceback' not in result.stderr, result.stderr
            return
        return json.loads(result.stdout)

    def connect(root, **opts):
        return call(root / SCRIPT / 'workflow.py', 'connect', project, '--request-id',
                    request, data=goal, **opts)

    def maintenance(root, expr, *, refuse=False):
        code = ('import sys,json; sys.path.insert(0,sys.argv[1]); import maintenance as m; '
                'assert m.DB == m.Path(sys.argv[2])\n'
                'try: print(json.dumps(' + expr + '))\n'
                'except m.store.StoreError as error: raise SystemExit(str(error))')
        return call('-c', code, root / LIVE, root / DB, refuse=refuse)

    first = connect(old)
    assert not first['reused'] and first['status'] == 'running' and first['version'] == 2
    original = maintenance(old, f"m.backup('{backup_id}', fresh=True)")
    assert original['counts']['projects'] == original['counts']['tasks'] == 1
    folder = DB.parent / 'backups' / backup_id
    digest = original['sha256']
    old_hash = sha256((old / DB).read_bytes()).digest()
    assert sha256((old / folder / 'control.db').read_bytes()).hexdigest() == digest

    def restore(root):
        shutil.copytree(old / folder, root / folder)
        expr = f"m.recover('{backup_id}', '{digest}', missing=True)['sha256']"
        assert maintenance(root, expr) == digest
        assert sha256((root / DB).read_bytes()).hexdigest() == digest
        maintenance(root, expr, refuse=True)
        assert not (root / DB.parent / 'access.json').exists()
        replay = connect(root)
        assert replay['reused'] and all(replay[k] == first[k] for k in
                                        ('project', 'task', 'version', 'status', 'plan'))

    restore(candidate)
    connect(candidate, who=str(uuid4()), refuse=True)
    cli = [candidate / LIVE / 'dialogue.py', '--record', '--project', project, '--task', first['task']]
    close = dict(action='task.transition', status='completed', expected_version=2,
                 evidence=str(uuid4()), basis=request)
    call(*cli, data=close, refuse=True)
    part = dict(assignment_id=str(uuid4()), thread_id=str(uuid4()))
    check = call(*cli, data=dict(part, action='agent.start', role='test', title=str(uuid4())))
    call(*cli, data=dict(part, action='agent.finish', status='accepted', basis=request,
                        expected_version=check['version'], report=str(uuid4()), evidence=str(uuid4())))
    final = call(*cli, data=close)
    assert final['team']['ready'] and final['status'] == 'completed' and final['version'] == 3
    replay = connect(candidate)
    assert replay['reused'] and replay['task'] == first['task'] and replay['status'] == 'completed'
    assert maintenance(candidate, f"m.backup('{uuid4()}', fresh=True)['counts']['tasks']") == 1

    # Roll back using the preserved 1.2 snapshot. Do not downgrade a mutated 1.3 database.
    restore(rollback)
    assert sha256((old / DB).read_bytes()).digest() == old_hash
    assert sha256((old / folder / 'control.db').read_bytes()).hexdigest() == digest
    assert not list(project.iterdir())
    print('1.2 -> candidate -> 1.2: request preserved, guarded closure, backup and rollback OK')


if __name__ == '__main__':
    if os.name != 'nt' or not __debug__:
        raise SystemExit('Run on Windows with assertions enabled.')
    with TemporaryDirectory(prefix='continuum-upgrade-') as directory:
        verify(Path(directory).resolve())
