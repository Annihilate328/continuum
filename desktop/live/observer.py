"""Small read model for the viewer. No dispatch, project scans or host calls."""
from collections import Counter, defaultdict
from contextlib import closing
import json
import re
import sqlite3

import agent_models
import creation_contract as contract
import creation_versions as versions
import jobs
import native_team
import team_insights
import oversight
import operations
import run_control
import project_links
import retry_policy
import store
import work_profile
import workspaces as ws


def _local(db, links, selected):
    # Keep project navigation, but decode only the selected project's bodies. A global
    # pause may be owned by a different project. Read its switch, never its explanation.
    projects = [store._project(r) for r in db.execute('SELECT * FROM projects ORDER BY rowid')]
    if links:
        projects.extend(project_links.entries(db))
    pid = None
    if selected is not None:
        visible = [p['id'] for p in projects if p['status'] != 'trashed']
        pid = selected if selected in visible else next(iter(visible), '')
    args = () if pid is None else (pid,)
    where = ' WHERE project_id=?' if args else ''

    def rows(table, order='rowid'):
        return db.execute(f'SELECT * FROM {table}{where} ORDER BY {order}', args)

    # Batch assignments rather than issuing one statement per task.
    assignments = defaultdict(list)
    for row in rows('assignments'):
        assignments[row['project_id'], row['task_id']].append(store._assignment(row))
    tasks = [dict(row, assignments=assignments[row['project_id'], row['id']]) for row in rows('tasks')]
    events = store.Events(store._event(r) for r in rows('events', 'id'))
    events.settings = store.console_settings(db)
    if args:
        hold = db.execute("""SELECT id, json_extract(evidence,'$.paused') FROM events
                             WHERE kind='control.global' ORDER BY id DESC LIMIT 1""").fetchone()
        if hold and hold[0] > events.settings.get('control.global', (0, 0))[0]:
            events.settings['control.global'] = tuple(hold)
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    flows = [json.loads(r['document']) for r in rows('workflows')] if 'workflows' in tables else []
    queue = [dict(r) for r in rows('dispatch_queue', 'seq')] if 'dispatch_queue' in tables else []
    return dict(projects=projects, tasks=tasks, flows=flows, events=events, queue=queue), jobs.read(
        db, include_results=False, project_id=pid)


def snapshot(path, *, links=False, selected=None, agents=False):
    if path.is_file():
        with closing(store._connect(path, readonly=True)) as db:
            db.execute('BEGIN')
            if store._schema(db):
                data, runs = _local(db, links, selected)
                if agents:
                    data['shared'] = operations.shared_owners(data, db)
                return data, runs
    return dict(projects=[], tasks=[], flows=[], queue=[], events=[]), []


def headline(title, goal=None):
    """Display only. Keep original text, hashes and previously assigned IDs intact."""
    original = ' '.join(goal.split()) if isinstance(goal, str) else ''
    subject = original if original.startswith(title) else title
    text = re.split(r'[。！？\n]|(?<=[.!?])\s+', subject.strip(), maxsplit=1)[0]
    text = re.sub(r'^(?:保留|保持|沿用)[^，,]{2,30}[，,]\s*再?(?=增加|新增|添加|支持|允许|修改|修复|完善|实现|优化|改为)', '', text)
    # A conditional preamble alone rarely says what the task is about.
    issue = re.fullmatch(r'(修复|排查|修正|解决|避免|处理)\s*[^，,]{3,40}(?:时|下|后)[，,]\s*(.+)', text)
    if issue:
        text = issue[1] + ' ' + issue[2].removesuffix('的问题')
    if len(text) > 26:
        clauses = re.split(r'[，；]|[,;]\s+', text)
        if len(clauses[0]) >= 8:
            text = clauses[0]
        elif len(clauses) > 2:
            text = text[:text.find(clauses[2])].rstrip('，；,; ')
    if len(text) > 36 and sum(1 if ch.isascii() else 2 for ch in text) > 70:
        cut = text.rfind(' ', 26, 37)
        text = text[:cut if cut > 0 else 36].rstrip('、，, ') + '…'
    return text or title[:36]


def compact(job, events, title):
    state = oversight.outcome(job, events)
    proof = job['receipts'].get('thread', {})
    finding = (state['finding'] or {}).get('evidence', {})
    partial = job['status'] == 'unknown' or bool(job['receipts'].get('finished', {}).get('reconciled'))
    return dict(title=title, status=job['status'], stage=state['stage'], requested=job['model'],
                actual=proof.get('model'), effort=proof.get('effort'),
                partial=partial,
                started=job['created_at'], updated=job['updated_at'],
                duration=job['receipts'].get('finished', {}).get('duration_ms'),
                progress=(job['progress'] or '')[:220], summary=str(finding.get('summary') or '')[:360])


def report(check):
    fields = ('passed','runner','tests','duration_ms','exit_code','scope')
    return dict({k: check[k] for k in fields if k in check}, evidence=check['evidence'][:1600])


def file_work(history):
    """Project one attempt onto the task. Earlier attempts stay in its job timeline."""
    start = next((e for e in reversed(history) if e['kind'] == 'creation.start'), None)
    if not start:
        return None, {}
    group = start['evidence']
    steps = {}
    for event in history:
        kind = event['kind']
        if not kind.startswith('creation.') or event['evidence'].get('uid') != group['uid']:
            continue
        if kind == 'creation.continued':
            steps.pop('stop', None)
        steps[kind[9:]] = event
    detail = {}
    owner = group.get('owner')
    if owner:
        detail.update(owner=owner, lead=group.get('host', {}), limit=group['limit'],
                      feedback=group.get('feedback', {}).get('focus', '')[:360], pinned=group.get('pinned'))
        if group.get('repair'):
            state = {k: v['evidence'] for k, v in steps.items()}
            used = sum(e['kind'] in ('creation.candidate','creation.test','creation.audit','creation.review')
                       for e in history)
            detail['repair'] = retry_policy.decision(state, group['limit'] - used)
            if state.get('audit'):
                detail['audit'] = state['audit']['summary'][:400]
        detail['handoffs'] = [dict(stage=e['kind'].split('.')[1], at=e['recorded_at'],
                                    **{k: e['evidence'][k] for k in ('owner','target','remaining','threshold','used','window')
                                       if k in e['evidence']})
                              for e in history if e['kind'] in ('dialogue.frozen','dialogue.accepted','dialogue.transferred')]
    parent = group.get('parent')
    if parent:
        detail['parent'] = {k: parent[k] for k in ('task_id','event','edition')}
    if group.get('draft'):
        detail['draft_task'] = group['draft']['task_id']
    earlier = group.get('feedback', {}).get('verification')
    if earlier:
        detail['before'] = report(earlier)
    if 'verification' in steps:
        check = steps['verification']['evidence']
        if 'saved' in steps and check['digest'] != steps['saved']['evidence']['digest']:
            check = group.get('feedback', {}).get('verification')
        if check:
            detail['verification'] = report(check)
    if 'saved' in steps:
        saved = steps['saved']
        returned = bool(owner and any(
            e['kind'] == 'dialogue.returned' and e['id'] > saved['id']
            and e['evidence'].get('owner') == owner and e['evidence'].get('receipt') == saved['id']
            and e['evidence'].get('outcome') == 'completed'
            for e in history))
        detail.update(files=[f['name'] for f in saved['evidence']['manifest']],
                      changes=versions.changes(group, saved['evidence']['manifest']),
                      receipt=saved['id'], returned=returned, edition=saved['evidence'].get('edition', 1))
        return ('saved' if owner and not returned else None), detail
    if 'stop' in steps:
        detail['stop'] = steps['stop']['evidence'].get('reason', '')[:320]
        if steps['stop']['evidence'].get('manual'):
            detail['manual'] = True
    if {'reject', 'stop', 'partial'} & steps.keys():
        return 'blocked', detail
    if detail.get('handoffs') and detail['handoffs'][-1]['stage'] == 'frozen':
        return 'handoff', detail
    if 'candidate' not in steps:
        return None, detail
    stages = {k: e['evidence'] for k, e in steps.items()}
    states = versions.checks(stages).values()
    return next(s for s in ('reviewed', 'checking', 'blocked') if s in states), detail


def issue_view(group, candidate):
    """Number the task's drafts, including untagged ones. A finding judges the linked earlier attempt."""
    drafts = {item['uid']: i for i, item in enumerate(group['history'], 1)}
    drafts[group['uid']] = len(group['history']) + 1
    previous, rows = {}, []
    for uid, check in retry_policy.attempts(group):
        issue = check['issue_id']
        row = dict(issue_id=issue, draft=drafts[uid], materialized=uid != group['uid'] or uid == candidate,
                   hypothesis=check['hypothesis'], probe=check['probe'])
        # Never attach a disconnected judgment to an adjacent draft or another issue.
        if issue in previous and check.get('compares') == previous[issue]:
            row['compares'] = drafts[previous[issue]]
            row.update({k: check[k] for k in ('progress', 'finding', 'exclusion', 'reopen') if k in check})
        previous[issue] = uid
        rows.append(row)
    return rows


def attention(detail, assignments):
    """Surface actionable evidence only. A missing role alone is normal in a new plan."""
    team = detail.get('team')
    if team and team['restriction']:
        return '验收受限'
    if any(a['status'] == 'returned' for a in assignments):
        return '主控待裁决'
    if team:
        checks = {k for k,v in team.get('kinds', {}).items() if v == 'check'} | native_team.CHECKS
        if team.get('needs_check'):
            return '待补独立检查'
        if team.get('unresolved'):
            return '退回待修复'
        missing = set(team['missing'])
        early = set(team.get('profile', {}).get('before_cutoff', ()))
        if missing and missing <= checks:
            stale = {a['role'] for a in team['agents'] if a['id'] in early}
            pending = {a['role'] for a in team['agents'] if a['id'] not in early
                       and a['status'] in ('issued', 'active')}
            if pending <= checks:
                unfilled = missing - pending
                if unfilled & stale:
                    return '需按新版本复测'
                if team['basis'] and any(a['role'] in unfilled and a['status'] == 'accepted'
                                         and a['basis'] and a['basis'] != team['basis'] for a in team['agents']):
                    return '检查版本不一致'
        if team['rejections'] and not team['pending'] and missing:
            upstream = missing - checks
            if upstream:
                if any(a['role'] in upstream and a['status'] == 'rejected' for a in team['agents']):
                    return '上游退回待核实'
                return '上游成果待核实'
            return '退回后待复验'
    repair = detail.get('repair', {})
    if detail.get('manual') or repair.get('manual'):
        return '等待人工审核'
    if repair.get('audit_at_risk') and 'stop' not in detail:
        return '诊断额度风险'


def attempts(rows, details, history, prior):
    """Keep a stopped attempt reachable from its verified delivery without counting it twice."""
    failed, by_id = {}, {r['id']:r for r in rows}
    for row in rows:
        key = row['id']
        d = details[key]
        if not d.get('owner') or not d.get('parent'):
            continue
        start = next(e['evidence'] for e in reversed(history[key]) if e['kind'] == 'creation.start')
        scope = (d['owner'], d['parent']['event'], start['goal_sha256'])
        if row['status'] == 'blocked' and d.get('stop') and start.get('turn'):
            failed[(scope, start['turn'])] = row
    for row in rows:
        d = details[row['id']]
        draft = by_id.get(d.get('draft_task'))
        if d.get('returned') and draft and draft['status'] == 'blocked':
            original = details[draft['id']]
            if original.get('stop') and original.get('owner') == d['owner']:
                draft['history_of'] = row['id']
        if not (d.get('returned') and d.get('parent')):
            continue
        start = next(e['evidence'] for e in reversed(history[row['id']]) if e['kind'] == 'creation.start')
        scope = (d['owner'], d['parent']['event'], start['goal_sha256'])
        turn = prior.get((d['owner'], start.get('turn')))
        while (old := failed.pop((scope, turn), None)):
            old['history_of'] = row['id']
            d.setdefault('attempts', []).append(dict(id=old['id'], updated=old['updated'], jobs=old['jobs'],
                                                     reason=details[old['id']]['stop']))
            turn = prior.get((d['owner'], turn))


def _project_views(data, projects):
    """Partition one local snapshot. Global switches and shared owners span projects."""
    histories = defaultdict(store.Events)
    for event in data['events']:
        histories[event['project_id']].append(event)
    for project in projects:
        events = histories[project['id']]
        events.settings = getattr(data['events'], 'settings', {})
        yield project, dict(data, events=events)


def _operations(project, data, runs, pid):
    def monitoring(history):
        # Expose only the meter fields. Never copy transfer payloads to the dashboard.
        fields = ('at', 'observed_at', 'used', 'window', 'threshold', 'trigger', 'reason',
                  'action', 'detail', 'remaining', 'stage', 'owner')
        return {key: {k: value[k] for k in fields if k in value}
                for key, value in context_view(history).items()}

    project['contextPolicy'] = agent_models.selection(data['events'], pid, agent_models.CONTEXT)['context']
    project['ops'] = operations.rows(data, runs, pid, file_status=lambda h: file_work(h)[0], monitoring=monitoring)
    project['collaborationAdvice'] = team_insights.recommend(project['ops'])


def _session_models(path):
    """Optional local display hints. Never inspect conversations or query the host on refresh."""
    if path != ws.DATA / 'live/control.db':
        return {}
    try:
        raw = ws.read(ws.directory(path.parent) / 'topology-models.json', optional=True)
        if not raw:
            return {}
        entries = json.loads(raw)
        if not isinstance(entries, list) or len(entries) > 4096:
            return {}
        result = {}
        for item in entries:
            if not isinstance(item, dict):
                continue
            key = tuple(item.get(k) for k in ('project', 'task', 'assignment', 'thread', 'created'))
            model = operations._model(item.get('model'))
            if model and all(isinstance(k, str) for k in key) and operations._identity(key[3]):
                # Repeated identical hints agree. Conflicting hints prove neither model.
                if key not in result or result[key] != model:
                    result[key] = model if key not in result else None
        return {k: v for k, v in result.items() if v}
    except (OSError, ValueError, RecursionError):
        return {}


def _attach_session_models(item, models):
    # Thread paths may repeat. Bind each hint to one project, task and registration time.
    for row in item['ops']:
        scope = (item['id'], row['id'])
        if row['owner'] and not row['ownerModel']:
            row['ownerSessionModel'] = row.get('ownerSessionModel') or models.get((*scope, '', row['owner'], row['started']))
        for agent in row['agents']:
            if agent['thread'] and not agent['model'] and agent['collaboration'] == '原生协作':
                agent['sessionModel'] = agent.get('sessionModel') or models.get((*scope, agent['id'], agent['thread'], agent['started']))
        operations._relation_models(row)


def _source_paused(db, linked, foreign):
    # Read the external global flag, never another project's history or reasons.
    hold = db.execute("""SELECT id,json_extract(evidence,'$.paused') FROM events
        WHERE kind='control.global' ORDER BY id DESC LIMIT 1""").fetchone()
    retained = linked['events'].settings.get('control.global', (0, 0))
    paused = hold[1] if hold and hold[0] > retained[0] else retained[1]
    return foreign['status'] == 'paused' or bool(paused)


def operations_view(path):
    """One local snapshot and at most one read per linked project, with no host polling."""
    data, runs = snapshot(path, links=True)
    data['shared'] = operations.shared_owners(data)
    session_models = _session_models(path)
    projects, trash = [], []
    for item, local in _project_views(data, data['projects']):
        if item['status'] == 'trashed':
            trash.append(item)
            continue
        projects.append(item)
        if not item.get('linked'):
            _operations(item, local, runs, item['id'])
            if session_models:
                _attach_session_models(item, session_models)
            continue
        try:
            with project_links.source(path, item['root'], item['runtime'], item) as (db, foreign):
                linked, work = project_links.records(db, foreign)
                linked['shared'] = operations.shared_owners(linked, db)
                item['sourcePaused'] = _source_paused(db, linked, foreign)
            _operations(item, linked, work, foreign['id'])
        except (OSError, sqlite3.Error, ValueError, KeyError, TypeError, AttributeError, IndexError, RecursionError):
            item.update(unavailable=True, ops=[])
    control = run_control.state(data)
    return dict(projects=projects, trash=trash, tasks=[], detail=None, ledger=str(path),
                control=control, paused=control['paused'], roles=agent_models.ROLES, channels=oversight.CHANNELS,
                initial=dict(models=contract.DEFAULTS, context=agent_models.DEFAULT_CONTEXT,
                             dispatch=agent_models.dispatch(data['events'], None),
                             repair=retry_policy.preferences(data['events'], None)))


def read(path, pid=None, tid=None, *, home=False, agents=False):
    data, runs = snapshot(path, links=True, selected=None if home else (pid or ''), agents=agents)
    events = data['events']
    projects, trash = [], []
    for item in data['projects']:
        (trash if item['status'] == 'trashed' else projects).append(item)
    response = dict(projects=projects, trash=trash, tasks=[], detail=None, roles=agent_models.ROLES, ledger=str(path),
                    channels=oversight.CHANNELS, paused=oversight.global_hold(events)['paused'])
    response['initial'] = dict(models=contract.DEFAULTS, context=agent_models.DEFAULT_CONTEXT,
                               dispatch=agent_models.dispatch(events, None),
                               repair=retry_policy.preferences(events, None))
    if home:
        for project, local in _project_views(data, projects):
            view = _view(path, local, runs, response, project, None, summary=True)
            if view.get('linkError'):
                project['unavailable'] = True
            else:
                rows = [t for t in view['tasks'] if not t.get('history_of')]
                project['total'] = len(rows)
                project['latest'] = max((t['updated'] for t in rows), default=project['created_at'])
                fields = ('id','headline','status','running','native_active','attention')
                project['activity'] = [{k:t[k] for k in fields if k in t} for t in rows
                                       if t['running'] or t['status'] not in ('completed','cancelled')]
        return response
    if not projects:
        return response
    project = next((p for p in projects if p['id'] == pid), None if agents else projects[0])
    if not project:
        return response
    response['project'] = project['id']
    return _view(path, data, runs, response, project, tid, agents=agents)


def _view(path, data, runs, response, project, tid, *, summary=False, agents=False):
    def render(pid, data, runs):
        # Use one snapshot for both navigation and topology, including linked projects.
        if agents:
            _operations(project, data, runs, pid)
            if not project.get('linked'):
                _attach_session_models(project, _session_models(path))
                project['dispatch'] = run_control.project_state(data['events'], project)
        if not (summary or agents):
            response['advice'] = team_insights.advice(data['events'], runs, pid)
        return project_view(data, runs, response, pid, tid, summary=summary or agents)

    if project.get('linked'):
        try:
            with project_links.source(path, project['root'], project['runtime'], project) as (db, foreign):
                data, runs = project_links.records(db, foreign)
                if agents:
                    data['shared'] = operations.shared_owners(data, db)
                    project['sourcePaused'] = _source_paused(db, data, foreign)
            return render(foreign['id'], data, runs)
        except (OSError, sqlite3.Error, ValueError, KeyError, TypeError, AttributeError, IndexError, RecursionError):
            return dict(response, linkError='请核对项目和程序目录，确认记录库可用后刷新。原记录仍在原位置。')
    return render(project['id'], data, runs)


def context_view(history):
    """Keep the last valid observation separate from the last attempt and transfer."""
    result = {}
    for e in history:
        kind, body = e['kind'], e['evidence']
        if kind == 'dialogue.context':
            item = dict(body, at=e['recorded_at'], task=e['task_id'])
            result['context'] = item
            if (type(body.get('used')) is int and type(body.get('window')) is int
                    and body['window'] > 0 and 0 <= body['used'] <= body['window']
                    and body.get('action') != 'unavailable'):
                result['lastReading'] = item
        if kind in ('native.frozen','native.accepted','native.released') and e['source']==native_team.SOURCE:
            result['transfer'] = dict(stage=kind.split('.')[1], at=e['recorded_at'], task=e['task_id'],
                                      owner=body['owner'], remaining=body['remaining'])
        if kind in ('dialogue.frozen','dialogue.accepted','dialogue.transferred'):
            result['transfer'] = dict(stage=kind.split('.')[1], at=e['recorded_at'], task=e['task_id'],
                                      owner=body.get('target') or body.get('owner'), remaining=0)
    return result


def project_view(data, runs, response, pid, tid, *, summary=False):
    events = oversight._DisplayEvents(data['events'])
    response = dict(response, tasks=[], preference=agent_models.selection(events, pid),
                    dispatch=agent_models.dispatch(events, pid, catalog=True),
                    repair=retry_policy.preferences(events, pid),
                    policy=agent_models.selection(events, pid, agent_models.CONTEXT))
    response.update(context_view(e for e in events if e['project_id']==pid))
    # Group legacy branch tasks under their real parent. Keep every receipt in order.
    parents, labels, checks, graphs, goals = {}, {}, {}, {}, {}
    for flow in data['flows']:
        if flow['project_id'] != pid:
            continue
        root = flow['task_id']
        if flow.get('goal'):
            goals[root] = flow['goal']
        nodes = {}
        for key, node in flow['nodes'].items():
            parents[node['task_id']] = root
            nodes[key] = dict(title=node['title'], depends=node['depends'], model=node['model'],
                              jobs=node['jobs'], feedback=str(node.get('feedback') or '')[:260])
            labels.update({rid: node['title'] for rid in node['jobs']})
        graphs[root] = dict(phase=flow['phase'], nodes=nodes, reason=flow.get('reason', '')[:320])
    parent = lambda k: parents.get(k, k)
    by_task, evidence, assigned = defaultdict(list), defaultdict(list), defaultdict(list)
    prior, owners, native_tasks = {}, set(), set()
    for event in events:
        if event['project_id'] == pid:
            evidence[parent(event['task_id'])].append(event)
            if event['kind'] in ('task.create','task.amend') and isinstance(event['evidence'], str):
                goals[event['task_id']] = event['evidence']
            elif event['kind'] == 'dialogue.native' and event['source'] == native_team.SOURCE:
                native_tasks.add(event['task_id'])
            elif event['kind'] == 'dialogue.accepted' or (
                    event['kind'] == 'dialogue.opened' and not event['evidence'].get('predecessor')):
                owners.add(event['evidence']['owner'])
            elif event['kind'] == 'dialogue.frozen':
                owners.discard(event['evidence']['owner'])
            elif event['kind'] == 'dialogue.started':
                entry = event['evidence']
                prior[entry['owner'], entry['turn']] = entry.get('prior')
            elif event['kind'] == 'creation.start':
                group = event['evidence']
                names = group.get('brief', {}).get('names', [])
                target = '、'.join(names)
                labels[contract.role_id(group['uid'], 'audit')] = '独立诊断评审'
                for role, title in contract.ROLES.items():
                    if target and role != 'plan':
                        action = {'build':'返工修改' if group.get('feedback') else
                                  '开发' if group.get('run_tests') else
                                  '修改' if group.get('parent') else '制作',
                                  'test':'复测' if group.get('feedback') else '测试', 'review':'独立验收'}
                        title = action[role] + ' ' + target
                    labels[contract.role_id(group['uid'], role)] = title
            elif event['kind'] in ('creation.test', 'creation.review', 'creation.audit'):
                body = event['evidence']
                checks[body['job']] = body['verdict']
    if len(owners) == 1:
        response['owner'] = next(iter(owners))
    for item in data['tasks']:
        if item['project_id'] == pid:
            assigned[parent(item['id'])].extend(item['assignments'])
    for job in runs:
        if job['project_id'] == pid:
            by_task[parent(job['task_id'])].append(job)
    approvals = {parent(e['task_id']) for e in oversight.requests(events)
                 if e['project_id'] == pid and not e['reply']}
    waiting = {parent(q['task_id']) for q in data['queue'] if q['project_id'] == pid and q['state'] == 'waiting'}
    details = {}
    for t in data['tasks']:
        key = t['id']
        if t['project_id'] != pid or parent(key) != key:
            continue
        history, rows = evidence[key], by_task[key]
        active = [j for j in rows if j['status'] in oversight.ACTIVE]
        running = [j for j in active if j['status']=='running']
        progress, details[key] = file_work(history)
        signal = context_view(history)
        if signal:
            details[key]['monitoring'] = signal
        team = native_team.state(history, t['assignments'])
        if team:
            team['planned'] = [native_team.label(k) for k in team['required']]
            team['gaps'] = [native_team.label(k) for k in team['missing']]
            details[key]['team'] = team
        status = t['status']
        if any(j['status'] == 'unknown' for j in active):
            status = 'unknown'
        elif key in approvals:
            status = 'approval'
        elif active:
            status = ('executing' if running else
                      'starting' if any(j['status']=='starting' for j in active) else 'queued')
        elif key in waiting:
            status = 'queued'
        elif progress == 'saved':
            status = progress
        elif status not in ('completed', 'cancelled'):
            if progress:
                status = progress
            elif rows:
                status = oversight.outcome(rows[-1], events)['stage']
        updated = max([t['updated_at']] + [j['updated_at'] for j in rows]
                      + [e['recorded_at'] for e in history])
        working = '、'.join(labels[j['request_id']].split(' ')[0] for j in running if j['request_id'] in labels)
        native = t['assignments'] if key in native_tasks else ()
        count = sum(a['status'] == 'active' for a in native)
        if team and not working:
            working = (f'登记执行中 {count} 项' if count else '已取消' if status == 'cancelled' else
                       '验收受限' if team['restriction'] else '待回收' if team['pending'] else
                       '主控核验' if not team['required'] else '待独立验收' if team['missing'] else
                       '独立检查已登记')
        if key in native_tasks and signal.get('transfer', {}).get('stage') == 'frozen':
            status, working = 'handoff', '原主控停写，待接管'
        row = dict(id=key, title=t['title'], headline=headline(t['title'], goals.get(key)),
            status=status, updated=updated, working=working,
            edition=details[key].get('edition'), returned=details[key].get('returned'),
            jobs=len(rows), active=len(active), running=len(running), native_active=count, assignments=len(assigned[key]))
        if t['status'] not in ('completed', 'cancelled') and (label := attention(details[key], native)):
            row['attention'] = label
        response['tasks'].append(row)
    attempts(response['tasks'], details, evidence, prior)
    rank = dict(executing=4, approval=4, unknown=4, handoff=4, running=3, cancelled=-1)
    response['tasks'].sort(key=lambda row: (-2 if 'history_of' in row else rank.get(row['status'], 2),
                                             row['updated']), reverse=True)
    if summary or not response['tasks']:
        return response
    selected = next((row for row in response['tasks'] if row['id'] == tid), response['tasks'][0])
    key = selected['id']
    last = {e['kind']: e for e in evidence[key]}
    graph = graphs.get(key)
    jobs_by_id = {j['request_id']: dict(compact(j, events, labels.get(j['request_id'], '执行回合')),
                                     verdict=checks.get(j['request_id']))
                  for j in by_task[key]}
    if graph:
        selected_flow = next(f for f in reversed(data['flows']) if f['project_id'] == pid and f['task_id'] == key)
        for name, node in graph['nodes'].items():
            brief = (selected_flow.get('branches') or {}).get(name, {})
            finding = (selected_flow.get('reports') or {}).get(name, {})
            if isinstance(brief, dict) and isinstance(finding, dict):
                node.update(objective=str(brief.get('objective') or '')[:520],
                            finding=str(finding.get('finding') or '')[:520],
                            check=str(finding.get('check') or '')[:520])
            node['latest'] = next((jobs_by_id[k] for k in reversed(node.pop('jobs')) if k in jobs_by_id), None)
    detail = dict(id=key, graph=graph, goal=goals.get(key), jobs=list(jobs_by_id.values()), assignments=[
        {k: a[k] for k in ('title', 'status', 'model', 'reasoning')} for a in assigned[key]])
    if 'dialogue.native' in last:
        detail['native'] = last['dialogue.native']['evidence']['owner']
    detail.update(details[key])
    if 'repair' in detail and last['creation.start']['task_id'] == key:
        group = last['creation.start']['evidence']
        fields = ('summary', 'issue', 'passed', 'failed', 'audit')
        detail['history'] = [{k: h[k] for k in fields if k in h} for h in group['history']]
        if (group.get('contract') in contract.RETEST and group.get('task_id', key) == key
                and group.get('project_id', pid) == pid):
            current = last.get('creation.candidate', {})
            candidate = current['evidence']['uid'] if current.get('task_id') == key else None
            if issues := issue_view(group, candidate):
                detail['issues'] = issues
    queue = [q for q in data['queue'] if q['project_id'] == pid and parent(q['task_id']) == key]
    if by_task[key] or queue:
        groups = (e['evidence'] for e in evidence[key] if e['kind'] == 'creation.start')
        detail['profile'] = work_profile.host(by_task[key], queue, attempts=(
            (g['uid'], bool(g.get('feedback'))) for g in groups))
    if detail.get('team'):
        team = detail['team']
        reports = {e['assignment_id']: e['evidence'] for e in evidence[key]
                   if e['kind'] == 'assignment.transition' and e['status'] == 'returned'}
        decisions = {e['assignment_id']: e['evidence'] for e in evidence[key]
                     if e['kind'] == 'assignment.transition' and e['status'] in ('accepted','rejected')
                     and isinstance(e['evidence'], str)}
        by_id = {a['id']:a for a in assigned[key] if a['task_id'] == key}
        thread_counts = Counter(native_team._worker(a['thread'], a.get('owner'))
                                for a in team['agents'] if a['thread'])
        for item in team['agents']:
            aid = item['id']
            item.update({k: by_id[aid][k] for k in ('title','model','reasoning')})
            item['registrations'] = (thread_counts[native_team._worker(item['thread'], item.get('owner'))]
                                     if item['thread'] else 0)
            report = reports.get(aid)
            if isinstance(report, dict):
                report = report.get('report')
            item.update(report=str(report or ''),
                        decision=decisions.get(aid, ''))
    detail['history_of'] = selected.get('history_of')
    if detail.get('owner'):
        detail['roles'] = [dict(title=j['title'].split(' ')[0], status=j['verdict'] or j['status'])
                           for j in detail['jobs']]
    response['detail'] = detail
    return response
