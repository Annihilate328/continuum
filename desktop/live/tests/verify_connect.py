"""Offline cross-project checks against a disposable copy of the two program components."""
from concurrent.futures import ThreadPoolExecutor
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

from verify_live import ROOT
import observer
import portable
import store


def verify(tmp):
    install = tmp / '安装 目录'
    project = tmp / 'a' / '同名'
    other = tmp / 'b' / project.name
    project.mkdir(parents=True)
    other.mkdir(parents=True)
    script = Path('skills/continuum/scripts/workflow.py')
    tool = install / script
    tool.parent.mkdir(parents=True)
    shutil.copyfile(ROOT / script, tool)
    program = install / 'desktop/live/dialogue.py'
    db = install / 'records/live/control.db'
    owner, rid = str(uuid4()), str(uuid4())
    goal = (ROOT / 'README.md').read_text(encoding='utf8').splitlines()[0]
    payload = dict(goal=goal)

    def call(args, data=None, *, who=owner, fail=False):
        run = subprocess.run([sys.executable, '-I', '-B', '-X', 'utf8', *args], cwd=project,
                             env=dict(os.environ, CODEX_THREAD_ID=who, PYTHONPATH=str(project)),
                             input=json.dumps(data, ensure_ascii=False).encode() if data else b'',
                             capture_output=True, timeout=25)
        assert bool(run.returncode) == fail, (run.stderr.decode('utf8'), run.stdout)
        if fail:
            assert b'Traceback' not in run.stderr, run.stderr
        else:
            return json.loads(run.stdout)

    lookup = [tool, 'connect', project]
    start = lookup + ['--request-id', rid]
    (project / 'dialogue.py').write_text('raise AssertionError', encoding='utf8')
    (project / 'store.py').write_text('raise AssertionError', encoding='utf8')
    assert call(lookup) == dict(available=False)
    call(start, payload, fail=True)
    with ZipFile(BytesIO(portable.build())) as archive:
        archive.extractall(install)
    first = call(lookup)
    assert first['available'] and first['status'] == 'unregistered' and not first['tasks']
    assert Path(first['program']) == program and first['repair']['turns'] and not first['paused']
    call(start, payload, who='', fail=True)
    call([program, '--connect', '--project', project, '--save'], fail=True)
    for invalid in (' ', None, 'x'*1201):
        call(start, dict(goal=invalid), fail=True)
    assert not db.exists()
    db.parent.mkdir(parents=True, exist_ok=True)
    db.touch()
    assert call(lookup)['status'] == 'unregistered' and not db.stat().st_size
    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(lambda _: call(start, payload), range(2)))
    row, replay = sorted(responses, key=lambda r:r['reused'])
    assert not row['reused'] and replay['next'] != row['next']
    assert replay == dict(row, reused=True, next=replay['next'])
    assert row['status'] == 'running' and row['version'] == 2
    call(start, dict(goal=goal+'?'), fail=True)
    assert len(store.snapshot(db)['tasks']) == 1
    assert call(lookup)['tasks'][0]['task'] == row['task'] and not call(lookup, who=str(uuid4()))['tasks']
    record = [program, '--record', '--project', project, '--task', row['task']]
    part = dict(assignment_id=str(uuid4()), thread_id=str(uuid4()))
    create = dict(part, action='agent.start', role='review', title=goal)
    call(record, create, who=str(uuid4()), fail=True)
    assigned = call(record+['--brief'], create)
    assert assigned['team']['brief'] and assigned['team']['agents'][0]['id']==part['assignment_id']
    assert assigned['team']['pending'] and not {'plans','required','kinds','profile'} & assigned['team'].keys()
    assert assigned['status'] == 'active'
    close = dict(action='task.transition', status='completed', expected_version=2, evidence=goal)
    call(record, close, fail=True)
    assigned = call(record, dict(part, action='agent.finish', status='accepted', basis=rid,
                                 expected_version=assigned['version'], report=goal, evidence=goal))
    call(record, close, fail=True)
    result = call(record, dict(close, basis=rid))
    assert result['version'] == 3 and result['status'] == 'completed'
    final = call(start, payload)
    assert final['next'] != replay['next'] and final == dict(replay, version=3, status='completed', next=final['next'])
    after = db.read_bytes()
    assert result['team']['ready'] and result['team']['basis'] == rid
    assert call(lookup)['tasks'] == [dict(task=row['task'], mode='native', version=3, status='completed', team=result['team'])]
    detail = observer.read(db, row['project'], row['task'])['detail']
    assert detail['native'] == owner and not detail['jobs'] and detail['assignments'][0]['status'] == 'accepted'
    assert db.read_bytes() == after
    second = call([tool, 'connect', other, '--request-id', rid], payload)
    assert second['project'] != row['project'] and len(store.snapshot(db)['projects']) == 2
    store.apply(db, dict(action='project.transition', project_id=row['project'], source=goal,
                         expected_version=1, status='paused', evidence=goal))
    assert call(lookup)['paused']
    call(lookup + ['--request-id', str(uuid4())], payload, fail=True)
    assert len(store.snapshot(db)['tasks']) == 2 and not list(other.iterdir())
    assert {p.name for p in project.iterdir()} == {'dialogue.py', 'store.py'}

    # Dynamic roles, origin attribution and compact replies from the installed script.
    origin = str(uuid4())
    dynamic = dict(goal=goal, origin=origin, reason='offline',
                   required=[dict(role='撰写', kind='work'), '校订'])
    begin = [tool, 'connect', other, '--request-id', str(uuid4())]
    task = call(begin, dynamic)
    assert task['origin'] == origin and task['plan']['required'] == ['撰写', '校订']
    assert call(begin, dynamic)['reused']
    call(begin, dict(dynamic, origin=str(uuid4())), fail=True)
    command = [program, '--record', '--project', other, '--task', task['task'], '--brief']
    for index, name in enumerate(('撰写', '校订')):
        part = dict(assignment_id=str(index), thread_id=str(uuid4()))
        depends = ['0'] if index else []
        receipt = call(command, dict(action='agent.start', role=name, title=name, depends=depends, **part))
        member, = receipt['team']['agents']
        assert member['owner'] == owner and member['parent'] is None and member['depends'] == depends
        assert member['kind'] == ('check' if index else 'work')
        assert not {'version','status','label'} & member.keys()
        done = call(command, dict(action='agent.finish', expected_version=receipt['version'], **part,
                                  status='accepted', report=goal, evidence=goal, basis=rid))
        assert done['task_version'] == receipt['task_version'] == task['version'] != done['version']
        assert len(done['team']['agents']) == 1 and done['team']['origin'] == origin
    assert done['team']['ready'] and call(command, dict(close, basis=rid))['status'] == 'completed'


if __name__ == '__main__':
    if os.name == 'nt':
        with TemporaryDirectory() as directory:
            verify(Path(directory).resolve())
        print('Offline cross-project registration, isolation, replay, assignments and readback passed.')
    else:
        print('Windows companion checks skipped.')
