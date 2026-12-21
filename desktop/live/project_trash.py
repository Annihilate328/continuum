"""Project records only. This module never opens a project path or removes a file."""
from datetime import datetime, timezone
import json
import secrets
import time

import development
import git_recovery
import jobs
import orchestrator
import oversight
from oversight import require
import share_monitor
import store

SOURCE = '本机控制台 · 项目回收站'
ACTIONS = ('trash', 'restore', 'purge')


def _prior(events, pid):
    entry = next((e for e in reversed(events) if e['project_id'] == pid
                  and e['source'] == SOURCE and e['kind'] == 'project.trashed'), None)
    return entry['evidence']['prior'] if entry else None


def visible(data):
    """Filter the read models after global limits and usage have been evaluated."""
    hidden = {p['id'] for p in data['projects'] if p['status'] == 'trashed'}
    data['trash'] = [dict(id=p['id'], name=p['name'], root=p['root'], version=p['version'], created_at=p['created_at'],
                          removed_at=p['updated_at'], prior=_prior(data['events'], p['id']))
                     for p in data['projects'] if p['id'] in hidden]
    data['omitted_decisions'] = 0
    if hidden:
        data['projects'] = [p for p in data['projects'] if p['id'] not in hidden]
        ids = {j['request_id'] for j in data['jobs'] if j['project_id'] in hidden}
        seqs = {q['seq'] for q in data['queue'] if q['project_id'] in hidden}
        for k in ('tasks', 'events', 'jobs', 'flows', 'queue', 'resources', 'allocations',
                  'approvals', 'memory', 'templates', 'development_permits', 'host_actions'):
            data[k] = [v for v in data[k] if v.get('project_id') not in hidden]
        data['git_push'] = [v for v in data['git_push'] if v['project'] not in hidden]
        data['queue_history'] = [v for v in data['queue_history'] if v['seq'] not in seqs]
        data['decisions'] = [v for v in data['decisions'] if v['seq'] not in seqs]
        data['overlaps'] = [v for v in data['overlaps'] if not ids.intersection((v['first'], v['second']))]
        if data.get('usage'):
            data['usage']['rows'] = [v for v in data['usage']['rows'] if v.get('request_id') not in ids]
        data['share_summary'] = share_monitor.summary(data, data['jobs'])
    # A historical multi-project ranking is incomplete without all its candidates.
    complete = [v for v in data['decisions'] if not any(
        c.get('removed') or c.get('project_id') in hidden for c in v['candidates'])]
    data['omitted_decisions'] = len(data['decisions']) - len(complete)
    data['decisions'] = complete
    return data


def _inspect(server, db, cmd):
    pid, operation = cmd['project_id'], cmd['operation']
    data = orchestrator.data_in(db)
    p = next((r for r in data['projects'] if r['id'] == pid), None)
    require(p and p['version'] == cmd['version'], '项目状态已变化，请刷新后重新选择。', 'conflict')
    removed = p['status'] == 'trashed'
    require((operation == 'trash' and p['status'] in ('active', 'paused'))
            or (operation in ('purge', 'restore') and removed), '请从项目中心或回收站重新选择。')
    tasks = [t for t in data['tasks'] if t['project_id'] == pid]
    assignments = [a for t in tasks for a in t['assignments']]
    flows = [f for f in data['flows'] if f['project_id'] == pid]
    runs = [j for j in jobs.read(db) if j['project_id'] == pid]
    events = [e for e in data['events'] if e['project_id'] == pid]
    prior = _prior(events, pid) if removed else p['status']
    require(prior in ('active', 'paused'), '缺少移入回收站时的状态，请核对记录。')
    if operation != 'restore':
        require(pid != server.access.get('project_id'),
                '本项目仍绑定控制台执行权限。请先解除执行绑定，删除操作不会代改本机权限。')
        require(not any(j['status'] not in ('completed', 'failed') for j in runs)
                and not any(f['phase'] not in orchestrator.END for f in flows)
                and not any(q['project_id'] == pid and q['state'] == 'waiting' for q in data['queue'])
                and not any(a['status'] in ('issued', 'active', 'returned') for a in assignments),
                '项目仍有在途回合、排队任务、协作或待处理分工。请先核对并结束这些工作。')
        require(not any(not r.get('reply') for r in oversight.requests(events)),
                '项目还有未处理审批，请在待办中核对。')
        require(not any(r['status'] in ('pending', 'sending') for r in git_recovery.timeline(events)),
                '项目还有待核对的推送，请先确认远端状态。')
        require(not getattr(server, 'active_push', None) and not getattr(server, 'checking_commit', False)
                and not getattr(server, 'organizing', False) and not server.metering,
                '正在处理提交、推送、目标或用量，请结束后再操作。')
        require(pid not in development.grants(server.db, server.access, data),
                '项目仍有有效的文件授权，请先结束相关任务并核对授权。')
        seen, opened = set(), set()
        for e in events:
            if e['kind'] in ('creation.start', 'creation.continued'):
                seen.add(e['evidence']['uid'])
                opened.add(e['evidence']['uid'])
            elif e['kind'] in ('creation.saved', 'creation.reject', 'creation.stop', 'creation.superseded'):
                opened.discard(e['evidence']['uid'])
        require(not seen.intersection(server.creating) and not opened,
                '还有文件正在生成、等待验收或待核对保存。请先回到任务处理。')
        if _has(db, 'publications'):
            require(not db.execute("SELECT 1 FROM publications WHERE project_id=? AND state='held'",
                                   (pid,)).fetchone(), '仍有文件发布占位，请先核对。')
    counts = dict(tasks=len(tasks), assignments=len(assignments), flows=len(flows), jobs=len(runs),
                  events=len(events), versions=sum(e['kind'] == 'creation.saved' for e in events))
    return dict(project_id=pid, name=p['name'], root=p['root'], version=p['version'], prior=prior,
                operation=operation, counts=counts, latest=events[-1]['id'], created=p['created_at']), runs, events


def _has(db, table):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()


def _retain(db, events, runs):
    """Only anonymous, console-wide settings survive. Never reuse a deleted event id."""
    db.execute('CREATE TABLE IF NOT EXISTS console_settings('
               'key TEXT PRIMARY KEY, revision INTEGER NOT NULL, value INTEGER NOT NULL)')
    old = store.console_settings(db)

    def keep(key, revision, value):
        db.execute('INSERT OR REPLACE INTO console_settings VALUES (?,?,?)', (key, revision, value))

    for name, column in store.RECORD_KEYS.items():
        if _has(db, name):
            high = db.execute(f'SELECT COALESCE(MAX({column}),0) FROM {name}').fetchone()[0]
            keep(name, max(old.get(name, (0, 0))[0], high), 0)
    for key, field in (('control.global', 'paused'), ('control.capacity', 'limit')):
        entry = oversight.last(events, key)
        if entry and entry['id'] > old.get(key, (0, 0))[0]:
            keep(key, entry['id'], int(entry['evidence'][field]))
    used = [old.get('used', (0, 0))[1], *(row.get('used') for row in oversight.host_usage(runs))]
    if len(used) > 1:
        keep('used', 0, sum(used) if all(type(v) is int and v >= 0 for v in used) else -1)


def _purge(db, pid, runs, events):
    """Remove children first. Any conflict rolls back the whole transaction."""
    db.execute('PRAGMA secure_delete=ON')
    _retain(db, events, runs)
    if _has(db, 'admission_decisions'):
        # Keep independent decisions intact. Redact shared candidates without
        # presenting a shortened ranking as the original admission evidence.
        for request, raw in db.execute('SELECT request_id,candidates FROM admission_decisions').fetchall():
            items = json.loads(raw)
            if any(c.get('project_id') == pid for c in items):
                items = [dict(removed=True) if c.get('project_id') == pid else c for c in items]
                db.execute('UPDATE admission_decisions SET candidates=? WHERE request_id=?',
                           (store._json(items), request))
    if _has(db, 'publications'):
        db.execute('UPDATE publications SET owner=NULL WHERE owner IN '
                   '(SELECT id FROM publications WHERE project_id=?)', (pid,))
    related = (
        ('publication_evidence', 'claim_id', 'id', 'publications'),
        ('admission_decisions', 'seq', 'seq', 'dispatch_queue'),
        ('dispatch_history', 'seq', 'seq', 'dispatch_queue'),
        ('workflow_requests', 'workflow_id', 'id', 'workflows'),
        ('code_artifacts', 'workflow', 'id', 'workflows'),
        ('job_context', 'request_id', 'request_id', 'jobs'),
        ('job_delivery', 'request_id', 'request_id', 'jobs'),
        ('job_receipts', 'request_id', 'request_id', 'jobs'),
    )
    for table, key, field, parent in related:
        if _has(db, table):
            db.execute(f'DELETE FROM {table} WHERE {key} IN '
                       f'(SELECT {field} FROM {parent} WHERE project_id=?)', (pid,))
    for table in ('publications', 'dispatch_queue', 'workflows', 'jobs', 'events', 'assignments', 'tasks'):
        if _has(db, table):
            db.execute(f'DELETE FROM {table} WHERE project_id=?', (pid,))
    require(db.execute("DELETE FROM projects WHERE id=? AND status='trashed'", (pid,)).rowcount == 1
            and not db.execute('PRAGMA foreign_key_check').fetchone(),
            '还有关联记录无法核对，已撤销本次清除。')


def _change(db, plan):
    pid, operation = plan['project_id'], plan['operation']

    def note(kind):
        store.apply_in(db, dict(action='event.record', kind=kind, source=SOURCE, project_id=pid,
                                evidence=dict(prior=plan['prior'])))

    if operation == 'trash':
        note('project.trashed')
    status = 'trashed' if operation == 'trash' else plan['prior']
    at = datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')
    db.execute('UPDATE projects SET status=?, version=version+1, updated_at=? WHERE id=?', (status, at, pid))
    if operation == 'restore':
        note('project.restored')


def command(server, cmd):
    apply = cmd.get('action') == 'confirm'
    fields = {'action', 'operation', 'project_id', 'version'}
    require(cmd.get('action') in ('preview', 'confirm') and cmd.get('operation') in ACTIONS
            and set(cmd) == (fields | {'ticket', 'typed'} if apply else fields)
            and type(cmd['version']) is int and type(cmd['project_id']) is str
            and (not apply or (type(cmd['ticket']) is str and type(cmd['typed']) is str)),
            '请从项目中心重新操作。', 'invalid')
    with server.gate, jobs._transaction(server.db, write=apply) as db:
        plan, runs, events = _inspect(server, db, cmd)
        tickets = server.project_tickets
        now = time.monotonic()
        if not apply:
            for key in tuple(tickets):
                if tickets[key][0] < now:
                    del tickets[key]
            while len(tickets) >= 48:
                del tickets[next(iter(tickets))]
            key = secrets.token_urlsafe()
            tickets[key] = (now + 300, plan)
            return dict(plan, ticket=key)
        expiry, previous = tickets.pop(cmd['ticket'], (0, None))
        require(expiry > now and previous == plan, '确认已过期或记录已变化，请重新核对。', 'conflict')
        purge = cmd['operation'] == 'purge'
        require(cmd['typed'] == (cmd['project_id'] if purge else ''), '请输入完整项目编号。')
        if purge:
            _purge(db, cmd['project_id'], runs, events)
        else:
            _change(db, plan)
        return dict(operation=cmd['operation'], project_id=cmd['project_id'], saved=True)
