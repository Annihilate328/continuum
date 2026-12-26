"""Create an offline, disposable console demonstration ledger. Never use a live root."""
import argparse
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import stat
import sys
from unittest.mock import patch
from uuid import NAMESPACE_URL, uuid5

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import agent_models
import jobs
import native_relay
import native_team
import observer
import oversight
import store


def ident(label):
    return str(uuid5(NAMESPACE_URL, 'urn:continuum:synthetic-demo:' + label))


def build(db: Path, root: Path):
    """Build only in an explicitly marked, empty demonstration root."""
    root, db = Path(root).absolute(), Path(db).absolute()
    marker = root / '.desktop-probe'
    expected = root / 'records/live/control.db'
    if (root != root.resolve() or db != expected or db != db.resolve()
            or not marker.is_file() or marker.is_symlink()
            or marker.read_text('utf8') != str(root)
            or os.path.lexists(db) or os.path.lexists(db.with_name('access.json'))
            or os.path.lexists(root / 'access.json')
            or any(p.is_symlink() or getattr(p.lstat(), 'st_file_attributes', 0)
                   & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0)
                   for p in (root, marker, *db.parents) if p.exists())
            or (root / '.git').exists()
            or any((p / '.git').exists() and root.parent != p / 'dist'
                   for p in root.parents)
            or (root / 'records').exists()):
        raise ValueError('需要全新隔离目录、匹配的 .desktop-probe 和不存在的演示库')
    db.parent.mkdir(parents=True, exist_ok=False)
    now = datetime.now(timezone.utc)
    with closing(store._connect(db)) as conn, conn, patch.object(
            native_team, 'actor', side_effect=lambda: (owner, None)):
        conn.execute('BEGIN IMMEDIATE')
        store._schema(conn, initialize=True)
        jobs.install(conn)
        def apply(**command):
            return store.apply_in(conn, command)['entity']

        def event(scope, kind, evidence):
            return store.apply_in(conn, dict(scope, action='event.record', kind=kind,
                                             evidence=evidence), relay=kind.startswith('native.'))['event']

        cases = [
            ('产品文档中心', '整理版本发布说明', 'development', 'running'),
            ('数据质量巡检', '核对重复记录规则', 'research', 'completed'),
            ('桌面客户端', '排查面板加载异常', 'diagnosis', 'paused'),
        ]
        for index, (name, title, profile, status) in enumerate(cases):
            pid, tid = 'DEMO-P-' + str(index + 1), 'DEMO-T-' + str(index + 1)
            folder = root / 'demo-projects' / name
            folder.mkdir(parents=True, exist_ok=True)
            base = dict(project_id=pid, source=native_team.SOURCE)
            apply(**base, action='project.create', name=name, root=str(folder))
            scope = dict(base, task_id=tid)
            apply(**scope, action='task.create', title=title, evidence=title)
            owner = ident(name + ':lead:0')
            event(scope, 'dialogue.native', dict(owner=owner, plan=native_team.decide(
                dict(profile=profile, reason='按任务范围安排独立检查'))))
            apply(**scope, action='task.transition', status='running', expected_version=1,
                  evidence='原对话接手')
            # Real preference format, with no execution or authorization configuration.
            mode = 'auto' if index == 0 else 'ask' if index == 1 else 'notice'
            event(dict(base, source=agent_models.SOURCE), agent_models.CONTEXT,
                  dict(context=dict(mode=mode, warn=75, at=80)))
            def start(role, tag):
                request = dict(action='agent.start', assignment_id=ident(name + ':a:' + tag),
                               thread_id=ident(name + ':worker:' + tag), role=role,
                               title=native_team.ROLES[role])
                return request, native_team.change(conn, scope, owner, request, False)

            def finish(request, row, status='accepted'):
                native_team.change(conn, scope, owner, dict(action='agent.finish',
                    assignment_id=request['assignment_id'], thread_id=request['thread_id'],
                    expected_version=row['version'], status=status, basis='演示版本一',
                    report='已核对对应范围与证据',
                    evidence='主控核对通过' if status == 'accepted' else '缺少边界样例，需要补测'), False)

            def reading_for(used, action, reason, remaining=None):
                result = dict(action=action, owner=owner, mode=mode, permitted=mode == 'auto',
                    reason=reason, threshold=80, window=1000, used=used,
                    observed_at=now.isoformat(), trigger='stage',
                    turn=ident(name + ':sample:' + str(used)))
                if remaining is not None:
                    result['remaining'] = remaining
                return result

            if index == 0:
                for generation, used in enumerate((827, 863)):
                    reading = dict(action='handoff', owner=owner, mode=mode, permitted=True,
                        reason='frozen', remaining=2-generation, threshold=80, window=1000,
                        used=used, observed_at=(now-timedelta(minutes=45-generation*15)).isoformat(),
                        trigger='stage', turn=ident(name + ':turn:' + str(generation)))
                    event(scope, 'dialogue.context', reading)
                    target = ident(name + ':lead:' + str(generation + 1))
                    state = dict(owner=owner, remaining=2-generation, project=pid, task=tid,
                        ticket_hash=ident(name + ':ticket:' + str(generation)),
                        sha256='a' * 64, checkpoint='任务交接记录', version=2,
                        snapshot='b' * 64, pending='完成发布说明独立测试',
                        threshold=80, used=used, window=1000, trigger='stage',
                        observed_at=reading['observed_at'], turn=reading['turn'],
                        desktop=ident(name + ':desktop'), revision=0, hold=0)
                    native_relay.append(conn, scope, 'frozen', state)
                    native_relay.append(conn, scope, 'accepted', dict(state, owner=target,
                        source=owner, accepted_at=reading['observed_at'], recovery={}))
                    owner = target
                req, row = start('work', 'work')
                finish(req, row)
                req, row = start('test', 'first-test')
                finish(req, row, 'rejected')
                req, row = start('test', 'retest')
                event(scope, 'dialogue.context', reading_for(634, 'monitor', 'below'))
            elif index == 1:
                req, row = start('research', 'research')
                finish(req, row)
                req, row = start('review', 'review')
                finish(req, row)
                event(scope, 'dialogue.context', reading_for(712, 'monitor', 'below'))
                native_team.change(conn, scope, owner, dict(action='task.transition',
                    status='completed', expected_version=2, basis='演示版本一',
                    evidence='研究与独立验收均通过'), False)
            else:
                req, row = start('diagnosis', 'diagnosis')
                finish(req, row)
                event(scope, 'dialogue.context', reading_for(781, 'monitor', 'notice'))
                native_team.change(conn, scope, owner, dict(action='task.transition',
                    status='paused', expected_version=2, evidence='样例数据缺失，等待补充'), False)
                event(scope, 'approval.open', dict(agent='独立诊断', reason='等待补充脱敏样例'))

        # Jobs represent synthetic host receipts only. No dispatcher or host is invoked.
        for i, (pid, tid, model, state, counts) in enumerate([
            ('DEMO-P-1', 'DEMO-T-1', 'gpt-6.3-astra', 'running', (18000, 3100, 7200)),
            ('DEMO-P-2', 'DEMO-T-2', 'gpt-6.2-sol', 'completed', (12500, 2400, 4100)),
            ('DEMO-P-3', 'DEMO-T-3', 'gpt-6.2-sol', 'failed', (6400, 800, 1200)),
        ]):
            rid = ident('job:' + str(i))
            at = (now - timedelta(minutes=30-i*8)).isoformat()
            inp, out, cached = counts
            conn.execute('''INSERT INTO jobs(request_id,request_hash,project_id,task_id,
                expected_version,model,status,thread_id,turn_id,progress,result,used,cached,
                input_tokens,output_tokens,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                (rid, 'synthetic', pid, tid, 2, model, state, ident('job-thread:'+str(i)),
                 ident('job-turn:'+str(i)), store._json('样例执行记录'),
                 store._json('规则核对完成') if state == 'completed' else None,
                 inp+out, cached, inp, out, at, at))
            for kind, detail in [('thread', dict(model=model, effort='high', sandbox='readOnly')),
                                 ('started', dict(host_start=at))]:
                conn.execute('INSERT INTO job_receipts VALUES(?,?,?,?)', (rid, kind, at, json.dumps(detail)))
            if state != 'running':
                conn.execute('INSERT INTO job_receipts VALUES(?,?,?,?)', (rid, 'finished', at,
                    json.dumps(dict(outcome=state, duration_ms=82000))))
            conn.execute('INSERT INTO job_context VALUES(?,?,?,?)', (rid, at, 760+i*60, 1000))
        scope = dict(project_id='DEMO-P-2', task_id='DEMO-T-2', source='本机演示')
        owner = ident('数据质量巡检:lead:0')
        event(scope, 'job.review', dict(job=ident('job:1'), verdict='accepted', reason='规则核对通过'))
        owner = ident('桌面客户端:lead:0')
        event(dict(project_id='DEMO-P-3', task_id='DEMO-T-3', source='本机演示'), 'job.finding',
              dict(job=ident('job:2'), status='blocked', reason='样例数据缺失',
                   summary='样例数据缺失，待补充后复验', role='diagnosis'))
        # Give the ledger a coherent synthetic history, preserving event order.
        rows = conn.execute('SELECT id,kind,evidence FROM events ORDER BY id').fetchall()
        times = {}
        for n, row in enumerate(rows):
            at = (now - timedelta(seconds=len(rows) * 10 + 120)
                  + timedelta(seconds=n * 10)).isoformat()
            body = json.loads(row['evidence']) if row['evidence'] else None
            if row['kind'] == 'dialogue.context' and isinstance(body, dict):
                times[body['turn']] = at
            if row['kind'] in ('dialogue.context', 'native.frozen', 'native.accepted') and isinstance(body, dict):
                turn = body.get('turn')
                if turn in times:
                    body['observed_at'] = times[turn]
                    if row['kind'] == 'native.accepted':
                        body['accepted_at'] = at
            conn.execute('UPDATE events SET recorded_at=?,observed_at=?,evidence=? WHERE id=?',
                         (at, at, store._json(body) if body is not None else None, row['id']))
        for table, key in [('projects', 'id'), ('tasks', 'id'), ('assignments', 'id')]:
            for row in conn.execute(f'SELECT * FROM {table}').fetchall():
                if table == 'projects':
                    query, args = 'project_id=?', (row[key],)
                elif table == 'tasks':
                    query, args = 'project_id=? AND task_id=?', (row['project_id'], row[key])
                else:
                    query, args = 'project_id=? AND task_id=? AND assignment_id=?', (
                        row['project_id'], row['task_id'], row[key])
                first, last = conn.execute(
                    f'SELECT MIN(recorded_at),MAX(recorded_at) FROM events WHERE {query}', args).fetchone()
                if first:
                    conn.execute(f'UPDATE {table} SET created_at=?,updated_at=? WHERE {key}=?',
                                 (first, last, row[key]))
        for job in conn.execute('SELECT request_id,project_id,task_id FROM jobs').fetchall():
            running = conn.execute("""SELECT recorded_at FROM events WHERE project_id=? AND task_id=?
                AND kind='task.transition' AND status='running' ORDER BY id LIMIT 1""",
                (job['project_id'], job['task_id'])).fetchone()[0]
            at = (datetime.fromisoformat(running) + timedelta(seconds=15)).isoformat()
            conn.execute('UPDATE jobs SET created_at=?,updated_at=? WHERE request_id=?',
                         (at, at, job['request_id']))
            if job['project_id'] == 'DEMO-P-1':
                latest = conn.execute("""SELECT MAX(recorded_at) FROM events WHERE project_id=?
                    AND task_id=?""", (job['project_id'], job['task_id'])).fetchone()[0]
                conn.execute('UPDATE jobs SET updated_at=? WHERE request_id=?',
                             (latest, job['request_id']))
            conn.execute('UPDATE job_receipts SET observed_at=? WHERE request_id=?', (at, job['request_id']))
            conn.execute('UPDATE job_context SET observed_at=? WHERE request_id=?', (at, job['request_id']))
    return db


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    args = parser.parse_args()
    print(build(args.root / 'records/live/control.db', args.root))
