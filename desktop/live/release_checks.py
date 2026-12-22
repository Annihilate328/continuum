"""Local host attestations for a whole build. HTTP clients can only inspect them.

The existing workflow receipt seals the branch-level files. A project release needs
a distinct plan, a version captured *before* testing, independent review, exit codes
and a final readback in the supervisor's closing transaction.
"""
import hashlib
import json
import re

import adaptive
import build_identity
import check_matrix
import development
import jobs
import orchestrator
import quality
import store
import workspaces as ws
from oversight import require

SOURCE = '本机质量核对 · 整版功能'
MANDATORY = {'source', 'functional', 'testAgent', 'integration'}
FIRST_USE = ('portable', 'intake', 'entry', 'incremental', 'results', 'journey')
PACKAGE_TESTS = ('source', 'portable', 'intake', 'journey')


def require_first_use(names):
    # Read old attestations against their original rules. Only new build cycles
    # and releases must cover both first launch and an existing project.
    require(set(FIRST_USE) <= set(names), '整版必测需包含解压重开、首次建项、已有项目、重连、找回成果和实际任务。')


def program_digest():
    import portable
    return hashlib.sha256(portable.build()).hexdigest()


def _cycle(db, f, task):
    proof = _evidence(db, f, task)
    require_first_use(proof['required'])
    return dict(**proof, program_sha256=program_digest())


def _package_result(name, text, digest):
    if name == 'source':
        try:
            report = json.loads(text)
        except ValueError:
            return False
        return isinstance(report, dict) and report.get('program_sha256') == digest
    return digest in text.split()


def identify():
    files = {'desktop/live/' + name: raw for name, raw in quality._files(quality.HERE).items()}
    files['desktop/icons.js'] = ws.read(ws.directory(quality.HERE.parent) / 'icons.js')
    return build_identity.identify(files)


def _events(db, project, task, kind):
    return [store._event(r) for r in db.execute(
        'SELECT * FROM events WHERE project_id=? AND task_id=? AND kind=? ORDER BY id',
        (project, task, kind))]


def _record(db, f, task, step, **details):
    kind = 'quality.' + step
    return store.apply_in(db, dict(project_id=f['project_id'], task_id=task, source=SOURCE,
        action='event.record', kind=kind,
        evidence=dict(type=kind + '.v1', workflow=f['id'], **details)))['event']['id']


def _evidence(db, f, task):
    pid = f['project_id']
    require(ws.root_of(f) == ws.ROOT and f['phase'] == 'accepted', '先核对本机集成。')
    a, d = f['autonomy'], f['development']
    require(a['state'] == 'delivered' and d['integration']['verified'], '分支未完成集成。')
    records = _events(db, pid, task, 'quality.plan')
    require(len(records) == 1 and records[0]['source'] == task + ' · 主控核实',
            '缺少唯一的整版必测清单，需主控确认后再测。')
    plan = records[0]
    v = plan['evidence']
    require(v.get('type') == 'quality.plan.v1' and v['workflow'] == f['id']
            and any(e['id'] < plan['id'] and e['evidence'].get('workflow') == f['id']
                    and e['evidence'].get('task') == f['task_id'] for e in _events(db, pid, task, 'roadmap.link')),
            '整版检查计划与执行任务不一致。')
    names = v['required']
    require(isinstance(names, list) and all(isinstance(n,str) and re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,63}', n)
            for n in names) and len(names) == len(set(names)) <= 64 and MANDATORY <= set(names),
            '缺少整版功能、独立测试、源码或集成核验。')
    rows = {row['key']: row for row in f['team']['rows']}
    tester = next((k for k,r in rows.items() if r['files'] == [v['test_file']]), None)
    require(tester and v['test_file'].startswith('desktop/live/tests/') and len(rows) > 1
            and set(rows[tester]['depends']) == set(rows) - {tester}, '未核对完整上游或独立测试。')
    ids = {rid for node in f['nodes'].values() for rid in node['jobs']}
    runs = {j['request_id']: j for j in jobs.read(db) if j['request_id'] in ids}
    require(set(runs) == ids and all(j['project_id'] == pid for j in runs.values()), '回合来源不完整。')
    review = runs[development.latest(f, 'review')]
    test = runs[development.latest(f, tester)]
    require(len(runs) == len({j['thread_id'] for j in runs.values()}) and all(j['thread_id'] and
            j['status'] == 'completed' for j in runs.values()), '独立验收或测试回合不完整。')
    adaptive.verify_handoffs(db, f)
    verdict = development.review_artifacts(db, f, review)
    require(verdict == f['review'] and all(verdict[k]['verdict'] == 'pass' for k in rows),
            '独立验收尚未通过。')
    require(development.writer_result(test, f, tester) == f['reports'][tester],
            '测试 Agent 的实际报告未核实。')
    return dict(plan=plan['id'], required=names, receipt=a['delivery'], branch=d['integration']['sha256'],
                reviewer=review['request_id'], reviewer_model=review['model'],
                tester=test['request_id'], tester_model=test['model'])


def _readback(f):
    identity = identify()
    require(all(identity['files'].get(v['path']) == v['after']
                for v in f['development']['integration']['files']), '已封存分支文件发生变化，请核对。')
    return identity


def _latest(db, f, task, kind):
    records = _events(db, f['project_id'], task, 'quality.' + kind)
    if not records:
        return None
    record = records[-1]
    require(record['source'] == SOURCE and record['evidence'].get('workflow') == f['id']
            and record['evidence'].get('type') == 'quality.' + kind + '.v1', '整版核验记录来源不一致。')
    return record


def begin(dbpath, task, workflow):
    """The trusted local integrator calls this before running predeclared tests."""
    with jobs._transaction(dbpath, write=True) as db:
        f = orchestrator.current(db, workflow)
        require(store._require(db, 'tasks', project_id=f['project_id'], id=task)['status'] == 'running',
                '已封存交付，不能覆盖原版检查。')
        proof = _cycle(db, f, task)
        version = _readback(f)
        key = _record(db, f, task, 'testing', **proof, sha256=version['sha256'], count=version['count'])
        return dict(event=key, sha256=version['sha256'], count=version['count'],
                    required=proof['required'], program_sha256=proof['program_sha256'])


def _reports(folder, start, outcomes):
    """Use the testing event for identity. No check names or external paths in filenames."""
    from project_tests import failures
    require(type(start) is int and start > 0, '缺少验收起点。')
    reports = {}
    for name, row in outcomes.items():
        text = row['text']
        record = reports[name] = dict(at=row['at'], sha256=ws.digest(text.encode()))
        parts = []
        if row['exit'] != 0 and text:
            parts.append(('txt', failures(text).encode()))
        if 'png' in row:
            png = row['png']
            require(type(png) is bytes and png.startswith(b'\x89PNG\r\n\x1a\n')
                    and png.endswith(b'IEND\xaeB`\x82') and len(png)<=ws.MAX_BYTES,
                    '验收截图应为 1 MiB 内的 PNG。')
            parts.append(('png', png))
        for ext, raw in parts:
            digest = ws.digest(raw)
            path = folder/'evidence'/str(start)/(digest+'.'+ext)
            ws.publish_bytes(path,raw)
            record.setdefault('files',[]).append(dict(path=path.relative_to(folder).as_posix(),
                                                      type=ext, sha256=digest, size=len(raw)))
    return reports


def finish(dbpath, task, workflow, start, outcomes):
    """Bind observed exit statuses and output digests. No command, path or result from the browser."""
    with jobs._transaction(dbpath, write=True) as db:
        f = orchestrator.current(db, workflow)
        session = _latest(db, f, task, 'testing')
        prior = _latest(db, f, task, 'checked')
        require(session and session['id'] == start and (not prior or prior['id'] < start),
                '核验轮次已变化或已封存。')
        proof = _cycle(db, f, task)
        version = _readback(f)
        digest = session['evidence']['sha256']
        require(all(session['evidence'].get(k) == v for k,v in proof.items()), '计划或验收已变化。')
        require(type(outcomes) is dict and set(outcomes) <= set(proof['required']), '结果不在检查清单内。')
        results = []
        for name, row in outcomes.items():
            require(type(row) is dict and 'exit' in row and isinstance(row.get('text'),str)
                    and isinstance(row.get('at'),str), '缺少真实退出状态或完成记录。')
            if row['exit'] == 0 and name in PACKAGE_TESTS:
                require(_package_result(name, row['text'], proof['program_sha256']),
                        '核验脚本未回报同一份程序包指纹，请复验。')
            results.append(dict(name=name, sha256=digest, exit=row['exit']))
        check = check_matrix.evaluate(proof['required'], results, version['sha256'])
        logs = _reports(quality._directory(dbpath), start, outcomes)
        key = _record(db, f, task, 'checked', **proof, start=start, sha256=digest,
                      observed=version['sha256'], results=results, reports=logs, **check)
        return dict(event=key, reports=logs, **check)


def require_release(db, project, task, link, approval):
    """Inside task.transition. No intermediate writes survive a refused closure."""
    plans = _events(db, project, task, 'quality.plan')
    f = orchestrator.current(db, link['workflow'])
    if not plans and not (f.get('autonomy') or {}).get('branch_only'):
        return  # Read compatibility for tasks completed under the previous policy.
    proof = _cycle(db, f, task)
    start, checked = (_latest(db, f, task, k) for k in ('testing','checked'))
    require(start and checked and proof['plan'] < start['id'] < checked['id'] < approval[0],
            '分支已集成，整版功能尚待复验。无需重新派发分支。')
    value, record = checked['evidence'], approval[1]
    require(checked['id'] == record.get('checks_event') and value['start'] == start['id']
            and set(proof['required']) <= set(record['tests'])
            and record.get('receipt') == proof['receipt'] and record.get('sha256') == proof['branch']
            and all(value.get(k) == start['evidence'].get(k) == v for k,v in proof.items()),
            '主控验收与本次检查不对应。')
    current = _readback(f)
    verdict = check_matrix.evaluate(proof['required'], value['results'], current['sha256'])
    require(verdict['passed'] and value['passed'] is True and verdict['states'] == value['states']
            and current['sha256'] == start['evidence']['sha256'] == value['observed']
            == value['sha256'] == record.get('build_sha256'), '整版结果不全或版本已变化。请只复验当前版本。')
    return _record(db, f, task, 'released', checked=checked['id'], accepted=approval[0],
                   sha256=current['sha256'], count=current['count'], **proof)


def inspect(db, f):
    """On-demand comparison of this immutable test cycle with the current checkout."""
    require(ws.root_of(f) == ws.ROOT, '仅允许核对已登记的当前本机工程。')
    links = [r['task_id'] for r in db.execute(
        "SELECT task_id,evidence FROM events WHERE project_id=? AND kind='roadmap.link'", (f['project_id'],))
        if json.loads(r['evidence']).get('workflow') == f['id']]
    require(len(links) == 1, '没有唯一的整版验收关联。')
    task = links[0]
    proof = _evidence(db, f, task)
    start = _latest(db, f, task, 'testing')
    checked = _latest(db, f, task, 'checked')
    released = _latest(db, f, task, 'released')
    current = identify()
    valid = checked and start and checked['evidence']['start'] == start['id'] and checked['id'] > start['id']
    rows = checked['evidence']['results'] if valid else []
    verdict = check_matrix.evaluate(proof['required'], rows, current['sha256'])
    tested = start['evidence']['sha256'] if start else None
    match = bool(valid and tested == checked['evidence']['observed'] == current['sha256'])
    package = start['evidence'].get('program_sha256') if start else None
    package_ok = bool(match and package and package == checked['evidence'].get('program_sha256')
                      and package == program_digest())
    passed = bool(match and verdict['passed'] and checked['evidence']['passed'] is True
                  and (package_ok or not package))
    delivered = bool(passed and released and released['evidence']['checked'] == checked['id']
                     and released['evidence']['sha256'] == tested
                     and released['evidence'].get('program_sha256') == package)
    return dict(**proof, current=current['sha256'], tested=tested, count=current['count'],
                program_sha256=package, program_verified=package_ok,
                reports=checked['evidence'].get('reports', {}) if checked else {},
                states=verdict['states'], passed=passed, delivered=delivered,
                release=reported_id(released), checked=reported_id(checked), start=reported_id(start))


def reported_id(record):
    return record['id'] if record else None
