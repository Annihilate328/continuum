"""A conversation owns the file work. There is no HTTP listener, queue or polling worker."""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import secrets
import sqlite3
import stat
import sys
import time
import threading
from types import SimpleNamespace
from urllib.parse import quote
from uuid import UUID

# In isolated CLI mode import only from this trusted application, never the target project.
if __name__ == '__main__' and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import agent_models
import bridge
import creation as work
import creation_contract as contract
import creation_files as files
import creation_render as render
import creation_versions as versions
import project_tests
import project_links
import retry_policy
import jobs
import local_folder
import native_team
import dispatch_queue
from oversight import ACTIVE, global_hold, require, task_rows
import store
import work_profile
import workspaces as ws

DB = ws.DATA/'live/control.db'
TOOLS = {
    'make_files': 'Delegate the complete files to the maker. Give filenames, a brief (including any proposed solution) '
                  'and only essential requirements. '
                  'Returns actual candidate and preview, not saved files. Supported UTF-8 extensions: ' + ', '.join(files.TYPES),
    'test_files': 'Optional independent technical test of the current files. Uses one turn. Do this before review.',
    'review_files': 'Independent acceptance against the original request. After revision check both filesets separately. '
                    'Required before delivery. '
                    'Includes technical checks even when no separate tester was involved. Uses one turn.',
    'revise_files': 'Fix confirmed defects together. Files, brief and findings go back automatically. '
                    'Optional restore selects a historical digest as the edit base, never as an accepted delivery. '
                    'Omit focus for a documented defect unless adding priorities or constraints. '
                    'Otherwise specify the defect. Leave implementation to the maker. '
                    'For uncertain or recurring failures, pair hypothesis with a discriminating probe. '
                    'Use issue_id to link an important recurring issue within this task. On reuse include progress '
                    '(same, partial, regression, unknown) and finding for its previous attempt. Use exclusion only '
                    'to explain evidence refuting that attempt’s hypothesis. Repeating it requires new evidence in reopen. '
                    'Uses one turn. Reserve required retest and fresh review.',
    'inspect_files': 'Inspect selected originals once before an edit. Other tools already return updated candidates and checks. '
                     'Costs no child turn.',
    'deliver_files': 'Choose a verified candidate by its eligible digest, including a better earlier attempt. Create new '
                     'files exclusively and read them back. Return the resulting links in the original chat.',
}
FIELDS = dict(make_files=('names', 'brief', 'criteria'), revise_files=('focus','restore','hypothesis','probe', *retry_policy.TRACKING), deliver_files=('digest',))
ROLES = dict(make_files='build', revise_files='build', test_files='test', review_files='review')


def arguments(name, args):
    require(name in TOOLS and type(args) is dict and
            (set(args) == set(FIELDS.get(name, ())) or name == 'revise_files' and set(args) <= set(FIELDS[name])),
            '工具名或参数不正确。')
    for key, value in args.items():
        if key == 'names':
            files.names(value)
        else:
            limit = 32768 if key in ('brief', 'focus') else 8192
            require(type(value) is str and (value.strip() or key in ('focus','restore')) and len(value) <= limit and '\0' not in value,
                    '需要简明有效的 ' + key + '。')
    return args


def documented(steps):
    return retry_policy.check_outcome(steps) == 'failed' or any(
        steps[k]['verdict'] == 'revise' and steps[k].get('evidence', '').strip()
        for k in ('test', 'review') if k in steps)


def revision_reason(steps, args):
    focus = args.get('focus', '').strip()
    require(focus or documented(steps), '没有明确的退回依据，请在 focus 中指出具体问题。')
    result = dict(focus=focus) if focus else {}
    if any(k in args for k in ('hypothesis', 'probe', *retry_policy.TRACKING)):
        result['investigation'] = retry_policy.investigation(steps['start'], args)
    return result


def next_checks(steps, left, fix, *, decision=None):
    """Use the same bounds for the lead's choices, a handoff and the actual call."""
    actions = set()
    if left < 1 or 'candidate' not in steps:
        return actions
    group = steps['start']
    if decision is None:
        decision = retry_policy.decision(steps, left)
    if decision.get('manual') or decision.get('needs_audit') or (decision and work.eligible(steps)):
        return actions
    if decision.get('review_only'):
        return {'review_files'}
    test = steps.get('test', {})
    required = group.get('run_tests')
    if (fix and left >= retry_policy.repair_cost(steps)
            and ('feedback' not in group or decision and (retry_policy.failed(steps) or decision.get('unconfirmed')))
            and all(steps[k]['verdict'] != 'blocked' for k in ('test', 'review') if k in steps)):
        actions.add('revise_files')
    if 'review' in steps or steps['candidate'].get('checkpoint'):
        return actions
    if 'test' not in steps:
        if left >= 2:
            actions.add('test_files')
        if required or group.get('feedback', {}).get('test', {}).get('verdict') == 'revise':
            return actions
    elif required and steps.get('verification', {}).get('passed') is not True:
        return actions
    elif test.get('verdict') != 'pass' and not versions.reviewable_previous(steps):
        return actions
    actions.add('review_files')
    return actions


def file_links(root, manifest):
    result = []
    for entry in manifest:
        name = entry['name']
        url = quote((Path(root) / name).as_posix(), safe='/:')
        link = f'[{name}]({url})'
        result.append(dict(name=name, path=str(Path(root) / name), size=entry['size'], sha256=entry['sha256'],
                           markdown=('!' + link + '\n\n' if name.lower().endswith('.svg') else '') + link))
    return result


def _server():
    ws.directory(DB.parent, create=True)
    server = SimpleNamespace(db=DB, gate=threading.RLock(), access={})
    # Reuse configured limits, never write or broaden the standing grant.
    permit = DB.with_name('access.json')
    if permit.exists():
        config = files.parse(ws.read(permit).decode('utf8'))
        require(Path(config['root']) == ws.ROOT and 'limit' in config, '请核对本机额度配置。')
        server.access = config
    work.setup(server, enabled=True)
    require(server.creation_exe, '未找到已安装的 Codex 桌面应用。')
    return server


def host_history(data, pid, owner=None):
    """Find a single writer from local receipts. Never load a conversation to guess."""
    events = [e for e in data['events'] if e['project_id'] == pid and e['source'] == work.DIALOGUE
              and e['kind'].startswith('dialogue.')]
    opened = {e['evidence']['owner']: e for e in events if e['kind'] == 'dialogue.opened'}
    frozen = {e['evidence']['owner'] for e in events if e['kind'] == 'dialogue.frozen'}
    if not owner:
        active = opened.keys() - frozen
        require(len(active) == 1, '没有唯一可接续的主对话，请核对交接状态或指定对话。未发送。')
        owner, = active
    require(owner in opened and owner not in frozen, '此主对话不存在或已停写。请从最后接管的对话继续。')
    head = opened[owner]
    if head['evidence'].get('predecessor'):
        transfer = [e for e in events if e['task_id'] == head['task_id']]
        steps = {e['kind']: e['evidence'] for e in transfer}
        prev = head['evidence']['predecessor']
        lock = steps.get('dialogue.frozen', {})
        accepted = steps.get('dialogue.accepted', {})
        done = steps.get('dialogue.transferred', {})
        returned = {(e['evidence']['owner'], e['evidence']['turn']) for e in transfer
                    if e['kind'] == 'dialogue.returned' and e['evidence'].get('outcome') == 'completed'
                    and e['evidence'].get('receipt') == done.get('receipt')}
        require(lock.get('owner') == prev == done.get('owner') == accepted.get('predecessor')
                and accepted.get('owner') == owner == done.get('target')
                and lock.get('sha256') and lock['sha256'] == accepted.get('sha256') == done.get('sha256')
                and done.get('target_turn') == accepted.get('turn') and done.get('receipt')
                and (owner, done['target_turn']) in returned
                and (prev not in opened or (prev, lock.get('turn')) in returned),
                '接管、交付或原主控的核对回执不完整，未续发。')
    return [e['evidence'] | {'kind': e['kind']} for e in events if e['evidence'].get('owner') == owner]


def continuation(root, *, draft=False):
    data = store.snapshot(DB)
    path = Path(local_folder.folder(root))
    pid = next((p['id'] for p in data['projects'] if Path(p['root']) == path and p['status'] == 'active'), None)
    require(pid, '请核对独立对话所属的项目目录。')
    last = host_history(data, pid)[-1]
    require(last['kind'] == 'dialogue.returned' and last.get('outcome') == 'completed'
            and (last.get('receipt') is None if draft else last.get('receipt')),
            '最近一轮与所选来源不符，未发送。已交付用 latest，未交付且已停止的修订稿可明确选择 draft。')
    return last


def local_project(db, root):
    row = db.execute('SELECT id,status FROM projects WHERE root_key=?', (store._path_key(root),)).fetchone()
    if not row:
        require(not any(Path(p['root']) == root for p in project_links.entries(db)),
                '该项目只有只读关联，请在原配套程序核对。')
    return row


def ledger_exists():
    # A concurrent first registration can leave an empty SQLite file until COMMIT.
    if not os.path.lexists(DB):
        return False
    ws.directory(DB.parent)
    info = DB.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and
            not getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
            '登记库必须是独立的普通文件。')
    return True


def connection_events(db, pid=None):
    events = store.Events(store._event(row) for row in db.execute(
        "SELECT * FROM events WHERE kind='control.global' OR (project_id=? AND kind IN (?,?,?)) ORDER BY id",
        (pid, agent_models.KIND, agent_models.CONTEXT, retry_policy.KIND)))
    events.settings = store.console_settings(db)
    return events


def connection(path):
    """One local snapshot. No host connection or enumeration of the target directory."""
    root = ws.external_project(Path(local_folder.folder(path)))
    project, tasks, events = None, [], store.Events()
    if ledger_exists():
        with closing(store._connect(DB, readonly=True)) as db:
            db.execute('BEGIN')
            if store._schema(db):
                project = local_project(db, root)
                require(not project or project['status'] != 'trashed', '项目在回收站，请先恢复。')
                pid = project['id'] if project else None
                events = connection_events(db, pid)
                owner = os.environ.get('CODEX_THREAD_ID')
                if pid and owner:
                    for row in db.execute(
                            "SELECT t.id,t.status,t.version,e.kind,e.evidence FROM tasks t JOIN events e "
                            "ON t.id=e.task_id AND t.project_id=e.project_id WHERE t.project_id=? "
                            "AND e.kind IN ('dialogue.native','creation.start') ORDER BY e.id DESC", (pid,)):
                        origin = json.loads(row['evidence'])
                        assigned = origin.get('owner')
                        if row['kind'] == 'dialogue.native':
                            if origin.get('server_project'):
                                continue
                            assigned = native_team.controller(db, pid, row['id'], assigned)
                        if assigned == owner and not any(
                                item['task'] == row['id'] for item in tasks):
                            tasks.append(dict(task=row['id'], status=row['status'], version=row['version'],
                                              mode='native' if row['kind'] == 'dialogue.native' else 'current'))
                            if tasks[-1]['mode'] == 'native':
                                tasks[-1]['team'] = native_team.read(db, pid, row['id'])
                            if len(tasks) == 10:
                                break
    pid = project['id'] if project else None
    return dict(project=pid, status=project['status'] if project else 'unregistered', tasks=tasks,
                paused=global_hold(events)['paused'] or bool(project and project['status'] != 'active'),
                models=agent_models.selection(events, pid)['models'],
                repair=retry_policy.preferences(events, pid)['repair'],
                context=agent_models.selection(events, pid, agent_models.CONTEXT)['context'],
                revision=agent_models.selection(events, pid, agent_models.CONTEXT)['revision'],
                hold_revision=global_hold(events)['revision'])


def native_record(db, pid, tid, owner):
    ref = db.execute("SELECT evidence FROM events WHERE project_id=? AND task_id=? AND source=? "
                     "AND kind='dialogue.native' ORDER BY id LIMIT 1", (pid, tid, native_team.SOURCE)).fetchone()
    body = json.loads(ref[0]) if ref else {}
    require(body.get('owner') and body.get('server_project') == native_team.actor()[1]
            and native_team.controller(db, pid, tid, body['owner']) == owner,
            '仅当前主控可更新，冻结期间请核对接管回执。')
    return body


def record_native(root, tid, request, *, request_id=None):
    """Log an existing conversation's work, never launch, impersonate host proof or adopt old tasks."""
    owner, server_project = native_team.actor()
    require(owner and str(UUID(owner)) == owner, '缺少原对话标识。')
    root = ws.external_project(Path(local_folder.folder(root)))
    source = native_team.SOURCE
    fields = {'task.create': {'goal'}, 'task.transition': {'status', 'expected_version', 'evidence'},
              'assignment.create': {'assignment_id', 'title', 'thread_id', 'model', 'reasoning', 'write_paths'},
              'assignment.transition': {'assignment_id', 'thread_id', 'status', 'expected_version', 'evidence'}}
    fields.update({'agent.start': {'assignment_id','thread_id','role','title'},
                   'agent.finish': {'assignment_id','thread_id','status','expected_version','basis','report','evidence'},
                   'task.extend': {'reason','expected_version'}})
    action = request.get('action')
    if action == 'agent.start':
        fields[action].update({'model','reasoning','write_paths','kind','parent','depends','retry_of'}
                              .intersection(request))
    if action == 'task.transition' and 'basis' in request:
        fields[action].add('basis')
    if action in ('task.create', 'task.extend'):
        fields[action].update({'profile','reason','required'}.intersection(request))
    if action == 'task.create' and 'origin' in request:
        fields[action].add('origin')
    require(isinstance(action, str) and action in fields and set(request) == fields[action] | {'action'}
            and (action == 'task.create') == (not tid), '请按原对话实际状态登记。')
    if not tid:
        goal = store._text(request, 'goal')
        require(len(goal) <= 1200, '请简明登记目标。')
        goal.encode('utf8')
        plan = native_team.decide(request)
        origin = None
        if 'origin' in request:
            origin = store._text(request, 'origin')
            require(str(UUID(origin)) == origin and origin != str(UUID(int=0)), '请核对来源对话 UUID。')
    else:
        require(ledger_exists(), '任务不存在。')
    ws.directory(DB.parent, create=True)
    ledger_exists()
    with closing(store._connect(DB)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        store._schema(db, initialize=True)
        p = local_project(db, root)
        if not p:
            require(not tid, '项目不存在。')
            p = store.apply_in(db, dict(action='project.create', project_id='P-' + secrets.token_hex(6),
                               name=root.name, root=str(root), source=source))['entity']
        pid = p['id']
        scope = dict(source=source, project_id=pid, task_id=tid or 'TASK-' + secrets.token_hex(5))
        if not tid:
            create = dict(scope, action='task.create', title=' '.join(goal.split())[:54], evidence=goal)
            if request_id is not None:
                # A request belongs to its project, including requests created before the first transfer.
                key = 'native-' + ws.digest(contract.encode([pid, request_id]).encode())
                prior = store._find(db, 'events', request_id=key)
                if not prior:
                    owners = {json.loads(r[0])['owner'] for r in db.execute(
                        "SELECT evidence FROM events WHERE project_id=? AND source=? AND kind='dialogue.native'",
                        (pid, source))}
                    matches = [row for initial in owners if (row := store._find(
                        db, 'events', request_id='native-' + ws.digest(
                            contract.encode([pid, initial, request_id]).encode())))]
                    require(len(matches) <= 1, '旧请求对应多项工作，请先核对原编号。')
                    if matches:
                        prior = matches[0]
                        key = prior['request_id']
                if prior:
                    create['task_id'] = prior['task_id']
                else:
                    require(not global_hold(connection_events(db))['paused'], '全局已暂停，未登记新任务。')
                # The store compares the entire original command before accepting a replay.
                store.apply_in(db, dict(create, request_id=key))
                if prior:
                    row = store._require(db, 'tasks', project_id=pid, id=prior['task_id'])
                    original = native_record(db, pid, row['id'], owner)
                    saved = original.get('plan')
                    require(original.get('origin') == origin and
                            (saved == plan or saved is None and not {'profile','required'}.intersection(request)),
                            '原登记的分工判断或来源不同，请核对原任务。')
                    return dict(project=pid, task=row['id'], id=row['id'], version=row['version'],
                                status=row['status'], reused=True, **({'origin': origin} if origin else {}),
                                **native_team.instruction(saved, resumed=row['status']))
            else:
                require(not global_hold(connection_events(db))['paused'], '全局已暂停，未登记新任务。')
                store.apply_in(db, create)
            native = dict(owner=owner, plan=plan)
            if origin:
                require(origin != owner, '来源对话与主控相同时无需另填来源。')
                native['origin'] = origin
            if server_project:
                native['server_project'] = server_project
            store.apply_in(db, dict(scope, action='event.record', kind='dialogue.native', evidence=native))
            request = dict(action='task.transition', status='running', expected_version=1, evidence='原对话接手。')
            result = store.apply_in(db, dict(scope, **request))['entity']
            extra = native_team.instruction(plan)
        else:
            native_record(db, pid, tid, owner)
            result = native_team.change(db, scope, owner, request, global_hold(connection_events(db))['paused'])
            extra = dict(team=native_team.read(db, pid, tid))
        if not tid and origin:
            extra['origin'] = origin
        if request_id is not None:
            extra.update(project=pid, reused=False)
        return dict(task=scope['task_id'], id=result['id'], version=result['version'], status=result['status'], **extra)


class Session:
    def __init__(self, root, *, goal=None, task=None, turns=None, source=None,
                 save=False, fix=False, models=None, verify=None, run_tests=False, inputs=None, repair=None):
        self.server = _server()
        self.verify = verify
        self.run_tests = run_tests
        self.group = None
        self.task = task
        self.host = {}
        self.owner = None
        self.turn = None
        self.goal = goal
        self.save = save
        self.fix = fix
        self.limit = turns
        self.source = source
        self.inputs = None if inputs is None else files.names(inputs).copy()
        require(not inputs or not (source or task), '指定原件只能在新任务中使用，不能混用已保存版本。')
        self.parent = None
        self.source_seen = False
        self.presented = None
        self.presented_rows = None
        self.shown_checks = None
        self.excerpts = {}
        self.frozen = False
        self.stopped = False
        if task:
            require(not any((goal, turns, source, models, save, fix, run_tests)) and repair is None, '接续时不能更改授权。')
        else:
            require(type(goal) is str and goal.strip() == goal and 0 < len(goal) <= 1200
                    and '\0' not in goal, '请保留完整目标，最多 1200 字。')
            require(turns == 'policy' or type(turns) is int and 2 <= turns <= retry_policy.RANGES['turns'][1],
                    '请按授权指定子回合数或 policy。')
            require((type(run_tests) is bool or run_tests == 'auto') and (not run_tests or verify is None),
                    '项目实跑需要制作、测试和独立验收三个回合，不能同时指定其他执行器。')
            require(source is None or type(source) is int and source > 0
                    or type(source) is dict and set(source) in ({'owner','turn'}, {'owner','paused'}), '原件编号无效。')
        root, identity = files.directory(root, empty=not (source or inputs or task))
        self.root = root
        with closing(store._connect(DB)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            store._schema(db, initialize=True)
            data = dispatch_queue.data_in(db)
            project = next((p for p in data['projects'] if Path(p['root']) == root), None)
            if not project:
                require(not task and not source, '此目录没有登记过对应的任务。')
                project = store.apply_in(db, dict(action='project.create', project_id='P-' + secrets.token_hex(6),
                        name=root.name, root=str(root), source=work.DIALOGUE))['entity']
            self.pid = project['id']
            require(project['status'] == 'active' and self.pid != self.server.access.get('project_id'),
                    '请使用独立的启用项目，不改变常设开发权限。')
            self.prefs = agent_models.selection(data['events'], self.pid)
            if not task:
                self.strategy = retry_policy.preferences(data['events'], self.pid)
                require(repair is None or type(repair) is dict, '单次纠错设置须为 JSON 对象。')
                self.repair = retry_policy.validate(self.strategy['repair'] | (repair or {}))
                self.limit = self.repair['turns'] if turns == 'policy' else min(turns, self.repair['turns'])
                require(not run_tests or self.limit >= 3, '实跑项目至少需要三个获准子回合。')
            self.models = agent_models.check(models) if models is not None else self.prefs['models'].copy()
            self.pinned = self.fixed_lead = models is not None
            if source or inputs:
                self.parent = work.selection(data, jobs.read(db, project_id=self.pid), project, source, self.inputs)
                require(self.parent['identity'] == identity, '项目目录已被替换。')
                if isinstance(source, dict) and 'paused' in source:
                    require(goal != self.parent['draft']['goal'], '请提供人工审核后的调整意见，不得重发原请求。')

    def attach(self, owner, *, turn=None, host=None, returning=False):
        require(owner and str(UUID(owner)) == owner, '缺少发起对话的真实标识。')
        if isinstance(self.source, dict) and 'paused' in self.source:
            require(not host and owner == self.source['owner'], '暂停任务只能由原对话继续。')
        self.owner, self.turn, self.host = owner, turn, host or {}
        if self.task:
            with jobs._transaction(DB) as db:
                cmd = dict(project_id=self.pid, task_id=self.task)
                _, _, goal, steps = work._context(dispatch_queue.data_in(db), cmd, latest=False)
                group = steps.get('start', {})
                mode = 'new' if returning else 'current'
                require(group.get('owner') == owner and group.get('mode') == mode
                        and Path(group['root']) == self.root, '仅原对话可以接续此任务。')
                self.group, self.goal = group, goal
                self.models, self.limit = group['models'], group['limit']
                self.save, self.fix = group['save'], group['fix']
                self.run_tests = group.get('run_tests', False)
                self.repair = group.get('repair')
                if returning:
                    self.turn, self.host = group['turn'], group['host']
                self.server.creating.add(group['uid'])

    def record(self, kind, *, db=None, **proof):
        cmd = dict(action='event.record', project_id=self.pid, task_id=self.task,
                   kind='dialogue.' + kind, source=work.DIALOGUE,
                   evidence=dict(owner=self.owner, turn=self.turn, **proof))
        return (store.apply_in(db, cmd) if db is not None else store.apply(DB, cmd))['event']['id']

    def _require_idle(self, data):
        opened = set()
        for event in data['events']:
            if event['project_id'] != self.pid or not event['kind'].startswith('creation.'):
                continue
            key = event['evidence']['uid']
            if event['kind'] in ('creation.start', 'creation.continued'):
                opened.add(key)
            elif event['kind'] in ('creation.stop', 'creation.saved', 'creation.reject', 'creation.superseded'):
                opened.discard(key)
        require(not opened, '本项目仍有进行中的候选，请在原对话核对。')

    def followup(self, prior, *, claim=False):
        """Tie one new user turn to the last receipt and an explicit, immutable source."""
        require(self.parent and self.owner and not self.group and not self.task and not self.turn
                and prior and str(UUID(prior)) == prior, '接续需要原对话、上次回合和核实过的原件。')
        with jobs._transaction(DB, write=claim) as db:
            data, runs = dispatch_queue.data_in(db), jobs.read(db, project_id=self.pid)
            project = next((p for p in data['projects'] if p['id'] == self.pid), None)
            require(project and project['status'] == 'active' and project['root'] == str(self.root)
                    and not global_hold(data['events'])['paused']
                    and not any(j['project_id'] == self.pid and j['status'] in ACTIVE for j in runs),
                    '项目已变化或有在途执行。')
            self._require_idle(data)
            events = host_history(data, self.pid, self.owner)
            draft = self.parent.get('draft')
            linked = (self.source == dict(owner=self.owner, turn=prior) if draft else
                      any(e['kind'] == 'dialogue.returned' and e.get('receipt') == self.source for e in events))
            require(events and events[0]['kind'] == 'dialogue.opened'
                    and events[-1]['kind'] == 'dialogue.returned' and events[-1].get('outcome') == 'completed'
                    and events[-1]['turn'] == prior and linked, '原对话、上次回合或原件不匹配，未续发。')
            require(not draft or draft['goal'] != self.goal and (not draft['run_tests'] or self.run_tests),
                    '草稿只用于新的需求，不能自动重发或跳过原有实跑要求。')
            host = events[0]['host']
            if not self.fixed_lead and not claim:
                # A changed preference applies to future leads, not this verified conversation.
                self.models['plan'] = host['model']
            require(host['model'] == self.models['plan'] and host['effort'] == 'high'
                    and (not claim or self.host == host), '发起模型或只读权限不匹配，未续发。')
            require(work.selection(data, runs, project, self.source) == self.parent and (self.pinned or agent_models.selection(
                    data['events'], self.pid) == self.prefs), '原件或模型设置发生变化。')
            if claim:
                store.apply_in(db, dict(action='event.record', project_id=self.pid, kind='dialogue.followup',
                    source=work.DIALOGUE, evidence=dict(owner=self.owner, prior=prior, draft=bool(draft),
                    source_event=draft['event'] if draft else self.source,
                    host=host, models=self.models, limit=self.limit, save=self.save, fix=self.fix, run_tests=self.run_tests,
                    goal_sha256=ws.digest(self.goal.encode()))))
            return host

    def _begin(self, args):
        require(self.owner and not self.group, '本轮已有制作约定，请核对当前候选。')
        test = self.run_tests is True or self.run_tests == 'auto' and any(project_tests.entries(args['names']))
        require(not (self.parent or {}).get('draft', {}).get('run_tests') or test,
                '请保留原项目自带的测试并重新实跑。')
        if test:
            project_tests.suite(args['names'], root=self.root)
        uid = secrets.token_hex(10)
        with jobs._transaction(DB, write=True) as db:
            data = dispatch_queue.data_in(db)
            require(not any(e['kind'] == 'dialogue.frozen' and e['project_id'] == self.pid
                            and e['evidence'].get('owner') == self.owner for e in data['events']),
                    '此主对话已停写，请由接管方继续。')
            require(self.pinned or agent_models.selection(data['events'], self.pid) == self.prefs,
                    '模型偏好在准备时已变化，未派发。')
            require(retry_policy.preferences(data['events'], self.pid)['revision'] == self.strategy['revision'],
                    '纠错设置在准备时已变化，未派发。')
            self._require_idle(data)
            base = dict(project_id=self.pid, task_id='TASK-' + uid[:10], source=work.DIALOGUE)
            task = store.apply_in(db, dict(base, action='task.create', title=' '.join(self.goal.split())[:54],
                                           evidence=self.goal))['entity']
            cmd = dict(project_id=self.pid, task_id=base['task_id'], action='prepare', version=task['version'])
            if self.source:
                cmd['source'] = self.source
            binding, goal, _ = work._eligible(self.server, dispatch_queue.data_in(db), jobs.read(db, project_id=self.pid), cmd, inputs=self.inputs)
            require(goal == self.goal and Path(binding['root']) == self.root, '任务或项目已变化。')
            require(not self.parent or all(binding[k] == v for k, v in self.parent.items()),
                    '已查看的版本或交付目录发生变化。')
            running = store.apply_in(db, dict(base, action='task.transition', expected_version=task['version'],
                                     status='running', evidence='由发起对话分工，按实际结果逐步验收。'))
            binding['version'] = running['entity']['version']
            brief = dict(names=args['names'], summary=args['brief'], criteria=args['criteria'], uid=uid)
            group = dict(binding, uid=uid, models=self.models, requested=brief['names'], effort='high',
                         owner=self.owner, turn=self.turn, mode='new' if self.host else 'current',
                         host=self.host, brief=brief, save=self.save, fix=self.fix, limit=self.limit,
                         pinned=self.pinned, model_revision=self.prefs['revision'], contract=contract.CURRENT, run_tests=test,
                         repair=self.repair, history=[], deadline=(int(time.time()) + 60*self.repair['minutes']
                                                                if self.repair['minutes'] else 0))
            work._event(db, group, 'creation.start', group)
            work._event(db, group, 'creation.plan', brief)
        self.group, self.task = group, group['task_id']
        self.server.creating.add(uid)

    def _state(self, db, *, observed=None):
        require(self.group, '请先安排制作。')
        data, runs = dispatch_queue.data_in(db), jobs.read(db, project_id=self.pid, task_id=self.task)
        _, steps = work._live(self.server, data, self.group)
        remaining = self.limit - len(runs)
        require(remaining >= 0 and all(j['status'] == 'completed' for j in runs),
                '已有未确认或失败的分工，禁止重复派发。')
        rows = work._verified(data, runs, self.group)[-1] if 'candidate' in steps else None
        if observed is not None:
            observed.extend(runs)
        return steps, remaining, rows

    def usage(self):
        """Attribute each child once. Local checks run inside the maker's turn."""
        with jobs._transaction(DB) as db:
            runs = work._task_jobs(db, self.group)
        result = []
        for job in runs:
            role = job['request_id'].rsplit('-', 1)[-1]
            item = dict(role=role, used=job['used'], cached=job['cached'])
            checks = job['receipts'].get('finished', {}).get('self_check', {}).get('attempts')
            if checks:
                item.update(submissions=len(checks), runs=len({a['run']['digest'] for a in checks if 'run' in a}))
            result.append(item)
        return result

    def _return_to_maker(self, args):
        with jobs._transaction(DB, write=True) as db:
            steps, left, _ = self._state(db)
            group = self.group
            require('revise_files' in next_checks(steps, left, self.fix),
                    '检查受阻或没有剩余的返工及独立复核授权。')
            reports = {k: steps[k] for k in ('test', 'review', 'verification', 'audit') if k in steps}
            if steps['candidate'].get('checkpoint'):
                reports['checkpoint'] = steps['candidate']['checkpoint']
            feedback = dict(reports, uid=group['uid'], digest=steps['candidate']['digest'],
                            **revision_reason(steps, args))
            base = steps['candidate']
            if group.get('contract') in contract.RETEST:
                feedback['rejected_files'] = versions.source_files(base['manifest'])
            if args.get('restore'):
                require(group.get('repair'), '旧任务不支持指定历史底稿。')
                base = work.restore_point(dispatch_queue.data_in(db), group, args['restore'])['candidate']
                feedback['restore'] = base['digest']
            if group.get('contract') in contract.EDITIONS:
                feedback['base'] = versions.source_files(base['manifest'])
            if contract.keep_previous(group, feedback):
                feedback['candidate'] = steps['candidate']
            uid = secrets.token_hex(10)
            new = dict(group, uid=uid, feedback=feedback, brief=dict(group['brief'], uid=uid))
            if group.get('repair'):
                new['history'] = retry_policy.history(steps)
                if 'feedback' in group:
                    feedback['prior_base'] = dict(base=group['feedback']['base'])
            work._event(db, group, 'creation.superseded', dict(uid=group['uid'], next_uid=uid,
                                                               digest=feedback['digest']))
            work._event(db, new, 'creation.start', new)
            work._event(db, new, 'creation.plan', new['brief'])
        self.server.creating.discard(group['uid'])
        self.server.creating.add(uid)
        self.group = new

    def inspect(self, *, checks_only=False, revised=False, generated=False):
        if not self.group and self.parent:
            parent = self.parent.get('draft') or self.parent['parent']
            contents = versions.materials(self.parent)
            with jobs._transaction(DB) as db:
                data, runs = dispatch_queue.data_in(db), jobs.read(db, project_id=self.pid)
                project = next((p for p in data['projects'] if p['id'] == self.pid), None)
                require(project and project['root'] == str(self.root) and project['status'] == 'active'
                        and work.selection(data, runs, project, self.source, self.inputs) == self.parent,
                        '原件或项目已变化。')
                saved = next((e['evidence'] for e in data['events'] if e['id'] == self.source), {})
            # Revalidate the source on every read, but only render it once per initiating turn.
            if self.source_seen:
                return dict(source=parent, remaining=self.limit, can_save=False, unchanged=True,
                            note='原件未变，已核实摘要。请复用首次查阅的内容，制作会取得完整原件。')
            rows = [dict(name=name, text=raw.decode('utf8')) for name, raw in contents.items()]
            origin = dict(uid=saved.get('file_uid', parent.get('uid')))
            view = self._material(origin, saved.get('manifest', parent['files']), rows)
            self._remember(view)
            self.source_seen = True
            return dict(source=parent, remaining=self.limit, can_save=False, **view)
        with jobs._transaction(DB) as db:
            observed = []
            steps, left, rows = self._state(db, observed=observed)
            if checks_only:
                return self._view(steps, left, None, observed=observed)
            candidates = versions.candidates(steps)
            previous = None
            if len(candidates) > 1:
                digest = candidates[1]['digest']
                if not (revised and self.host and self.presented == (self.owner, self.turn, digest)):
                    previous = work._output(observed, self.group, steps, digest)
        result = self._view(steps, left, rows, previous, observed=observed)
        feedback = self.group.get('feedback', {})
        delta = revised and self.group.get('contract') in contract.DELTA
        seen = (self.owner, self.turn, feedback.get('digest'))
        if delta and self.host and self.turn and self.presented == seen and self.presented_rows:
            self._revision_text(result, self.presented_rows, rows, feedback['digest'])
        elif delta and previous:
            # A fresh caller (including --current) still needs the original previews.
            result['line_changes'] = versions.revision_changes(previous, rows)
        self._remember(result, reuse=generated)
        if len(candidates) > 1 and previous is None:
            result['previous'] = dict(candidate=candidates[1], unchanged=True)
        self.presented = (self.owner, self.turn, steps['candidate']['digest'])
        self.presented_rows = rows if self.host and self.turn and self.group.get('contract') in contract.DELTA else None
        return result

    @staticmethod
    def _revision_text(view, before, after, digest):
        changes = versions.revision_changes(before, after, excerpts=True)
        for item in view['text']:
            change = changes[item['name']]
            if change == 'same':
                item.pop('excerpt')
                item['unchanged'] = True
            elif isinstance(change, tuple):
                spans, diff = change
                if len(contract.encode(diff)) < len(contract.encode(item['excerpt'])):
                    item.pop('excerpt')
                    item.pop('truncated')
                    item['diff'] = diff
                else:
                    item['line_changes'] = spans
            else:
                item['change'] = 'added' if change == 'added' else 'modified'
        view['compared_to'] = digest
        view['removed'] = [name for name, change in changes.items() if change == 'removed']
        view['preview_scope'] = 'diff 为上稿至本稿的逐行变化。截断或仅标 modified 时请核实原件。inspect_files 可回读原预览和检查依据。'

    def _reuse_checks(self, view, name):
        """Only a successful test already seen by this live caller may be referenced."""
        if not self.host or not self.turn or self.group.get('contract') not in contract.DELTA:
            return
        test, run = view.get('test', {}), view.get('verification', {})
        digest = view.get('candidate', {}).get('digest')
        if not (digest and run.get('digest') == digest and run.get('passed') is True
                and run.get('runner') and test.get('verdict') == 'pass'):
            return
        stamp = contract.stamp([test, run])
        key = (self.owner, self.turn, self.task, self.group['uid'], digest, stamp)
        if name == 'test_files':
            self.shown_checks = key
        elif name == 'review_files' and key == self.shown_checks:
            review = view.get('review', {})
            if (review.get('verdict') != 'pass' or view.get('audit') or view.get('stopped')
                    or review.get('previous', {}).get('verdict') != test.get('previous', {}).get('verdict')):
                return
            brief = contract.findings(dict(test=test), compact=True)['test']
            brief.pop('evidence', None)
            if len(contract.encode(test)) - len(contract.encode(brief)) > 160:
                view['test'] = brief
                view['verification'] = {k: run[k] for k in ('digest','runner','passed','tests','exit_code') if k in run}
                view['same_checks'] = stamp
                view['checks_note'] = '本稿测试依据与上次 test_files 一致。需要全文时调用 inspect_files。'

    def _remember(self, view, *, reuse=False):
        """Reuse only a prefix already shown in this host turn. Never infer file equality."""
        if not self.host or not self.turn:
            return
        seen = {}
        for item in view['text']:
            if 'excerpt' not in item:
                continue
            key = (self.owner, self.turn, item['name'])
            text = seen[key] = item['excerpt']
            if reuse and len(text) > 128 and getattr(self, 'excerpts', {}).get(key, '').startswith(text):
                del item['excerpt']
                item['same_prefix_chars'] = len(text)
        self.excerpts = seen

    def _material(self, group, manifest, rows):
        folder = work._view_dir(group) if group['uid'] else None
        if self.group:
            pictures = list(render.pictures(folder, manifest))
        else:
            manifest, pictures = render.source_views(folder, rows, manifest, local=not self.host)
        limit = min(8192 if self.group else 32768, 32768 // len(rows))
        return dict(**({'preview_manifest': manifest} if not self.group else {}),
                    previews=[raw if self.host else str(path) for _, path, raw in pictures],
                    pictured=[manifest[i]['name'] for i, _, _ in pictures],
                    text=[dict(name=v['name'], excerpt=v['text'][:limit], truncated=len(v['text']) > limit)
                          for v, meta in zip(rows, manifest)
                          if not self.group or not meta.get('picture') or meta.get('preview_note')])

    def _view(self, steps, left, rows, previous=None, *, observed=()):
        candidate = steps['candidate']
        allowed = work.eligible(steps)
        decision = retry_policy.decision(steps, left)
        actions = next_checks(steps, left, self.fix, decision=decision)
        result = dict(task=self.task, remaining=left, can_revise='revise_files' in actions,
                      can_test='test_files' in actions, can_review='review_files' in actions,
                      can_save=self.save and bool(allowed), eligible_digests=allowed,
                      candidate=candidate, **contract.findings(steps))
        if decision:
            result['repair'] = decision
            if result['can_revise'] and self.group['history']:
                result['history'] = self.group['history']
                if observed:
                    attempts = [*self.group['history'], self.group]
                    result['profile'] = work_profile.host(observed, attempts=(
                        (group['uid'], index > 0) for index, group in enumerate(attempts)))
        if result['can_revise'] and not documented(steps):
            result['focus_required'] = True
        if allowed:
            result['next'] = ('已验收，可按合格摘要保存，不占子回合。' if self.save else
                              '已验收，本次仅预览，未授权保存。')
        elif not actions:
            result['note'] = decision.get('manual', '本轮无法继续检查或返工。') + '请说明未解决的问题并停止。'
        elif result['can_review'] and versions.reviewable_previous(steps) and steps['test']['verdict'] == 'revise':
            result['next'] = '新版退回，上一稿可用 1 个子回合独立验收。核对原退回问题，分别判断两稿。'
        elif decision.get('unconfirmed') and result.get('focus_required'):
            result['next'] = '检查未确认，不能据此认定实现失败。先核实原因，仅有具体问题才用 focus 返工。'
        elif result['can_revise'] and not result.get('focus_required'):
            hint = '此稿自检未通过，仅供修复。' if candidate.get('checkpoint') else ''
            cost = retry_policy.repair_cost(steps)
            result['next'] = hint + f'余 {left} 个子回合，修复至验收至少需 {cost} 个。核对依据后可用 revise_files({{}}) 返工。'
            if decision.get('audit_at_risk'):
                result['next'] += '当前未到诊断条件。若同阶段再次退回，余额将不足以完成诊断及修复验收。'
        elif result['can_test'] and self.group.get('run_tests'):
            result['project_tests'] = '每份新候选先用 test_files 实跑。自动化测试和测试 Agent 均通过才可验收。'
        elif result['can_review']:
            result['next'] = '可独立验收，需 1 个子回合。'
        elif result['can_test']:
            result['next'] = '退回后须独立复测，连同验收至少需 2 个子回合。'
        if result['can_revise']:
            assessment = retry_policy.reassess(steps)
            if assessment:
                result['reassessment'] = assessment
                if assessment['matched'] or assessment['previous_check'] or decision.get('audit_at_risk'):
                    result['decision_note'] = (
                        '对照触发条件、实际变化和已排除原因。措辞或摘要变化不能证明取得进展。'
                        '已有新证据就定向修复，前提存疑时比较恢复旧稿、换路线和停止的代价。'
                        '说明 hypothesis 和 probe。仅在原授权、余额和可用动作内选择。')
        # Checks consume the same immutable bytes. Only a new lead, explicit
        # inspection or changed candidate needs the text and rendered files.
        if rows is None:
            return dict(result, unchanged=True, candidate=dict(digest=candidate['digest']))
        result.update(self._material(candidate, candidate['manifest'], rows))
        if previous:
            prior = versions.candidates(steps)[1]
            other = self._material(prior, prior['manifest'], previous)
            result['previews'].extend(other.pop('previews'))
            result['previous'] = dict(candidate=prior, **other)
            result['preview_order'] = 'candidate, previous'
        return result

    def _recover_build(self, db, steps, job, call, *, claim):
        """A completed build rejected before assembly can be replayed from its exact bytes."""
        group, rid = self.group, job['request_id']
        items = call.get('contentItems')
        require(steps.get('stop', {}).get('reason') == versions.INVALID_SOURCE and items
                and items[0] == dict(type='inputText', text=versions.INVALID_SOURCE)
                and versions.editing(group) and group.get('contract') in contract.EDITIONS,
                '只能重新核对原件引用未识别的已完成制作。')
        request = work._request(group, 'build', self.goal, steps)
        stored = db.execute('SELECT request_hash FROM jobs WHERE request_id=?', (rid,)).fetchone()[0]
        folder = ws.directory(ws.base(group['uid']) / rid)
        require(stored == ws.digest(store._json(request).encode()) and steps['plan'] == group['brief']
                and ws.read(folder / 'request.txt') == self.goal.encode()
                and versions.working_copy(group) == versions.materials(group)
                and not os.path.lexists(work._view_dir(group)), '制作约定、原件或预览已变化。')
        result = work._build(group, steps, contract.reply(job, 'build'), preview=claim)
        if claim:
            work._event(db, group, 'creation.candidate', dict(result, uid=group['uid'], job=rid))
            work._finding(db, group, 'build', 'reported', result['summary'])

    def recover_result(self, call, *, claim=False):
        """Recover only an unreturned first candidate, never an ambiguous send or a new job."""
        group = self.group
        with jobs._transaction(DB, write=claim) as db:
            data = dispatch_queue.data_in(db)
            p, task, current, steps = work._scope_data(data, group)
            work.check_control(self.server, data, group)
            self._require_idle(data)
            rebuild = 'candidate' not in steps
            require(current == group and group.get('mode') == 'new' and group['owner'] == self.owner
                    and group['turn'] == self.turn and group.get('host') == self.host
                    and set(steps) - {'candidate'} == {'start', 'plan', 'stop'}
                    and group['goal_sha256'] == ws.digest(self.goal.encode())
                    and not group.get('feedback') and task['status'] == 'running'
                    and p['status'] == 'active' and p['version'] == group['project_version']
                    and p['root'] == group['root'], '只能补送首次工具回传中断的原候选。')
            brief = group['brief']
            require(call.get('tool') == 'make_files' and call.get('status') == 'failed'
                    and call.get('success') is False and call.get('id')
                    and call.get('arguments') == dict(names=brief['names'], brief=brief['summary'],
                                                     criteria=brief['criteria']), '工具或原始参数不匹配。')
            runs = jobs.read(db, project_id=self.pid)
            require(len(task_rows(data, runs, self.pid, self.task)) == 1, '存在其他回合，不能补送。')
            work._gate(self.server, data, runs, group, self.models['review'])
            versions.verify_target(group)
            if rebuild:
                require(any(e['kind'] == 'dialogue.tool' and e['task_id'] == self.task
                            and e['evidence']['turn'] == self.turn and e['evidence']['call_id'] == call['id']
                            and e['evidence']['name'] == 'make_files' and not e['evidence']['success']
                            for e in data['events']), '缺少原制作工具回执。')
                self._recover_build(db, steps, work._job(runs, group, 'build'), call, claim=claim)
                if not claim:
                    return
            else:
                require(not call.get('contentItems') and steps['stop']['reason'] == '原对话未确认保存，未自动重派。',
                        '只能补送未返回的制作结果。')
            _, _, _, steps, rows = work._candidate(db, group)
            view = self._view(steps, self.limit - 1, rows)
            if claim:
                work._event(db, group, 'creation.continued', dict(uid=group['uid'], call=call['id'],
                            original=self.turn, digest=steps['candidate']['digest']))
            return view

    def _deliver(self, digest):
        group = self.group
        controller = getattr(self.server, 'successor', None)
        require(self.save and group.get('save') and self.owner == (controller or group['owner']),
                '本次没有新建成果权限。')
        with jobs._transaction(DB) as db:
            steps, _, _ = self._state(db)
            require(digest in work.eligible(steps),
                    '请核对同一份候选，需独立验收及本版所有检查通过。')
        candidate = versions.selected(steps, digest)
        key = work._ticket(self.server, work._target(group, {'version': group['version']}, steps, None, digest))
        outcome = work._decide(self.server, dict(group, action='accept', ticket=key, digest=digest))
        saved = dict(outcome, task=self.task, files=file_links(versions.location(group), candidate['manifest']),
                     changes=versions.changes(group, candidate['manifest']))
        self.server.creating.discard(group['uid'])
        return saved

    def stop(self, reason, *, manual=False):
        if not self.frozen and self.group and self.group['uid'] in self.server.creating:
            with jobs._transaction(DB, write=True) as db:
                work.check_control(self.server, dispatch_queue.data_in(db), self.group)
                _, _, group, steps = work._scope(db, self.group)
                if not {'saving', 'saved', 'stop'}.intersection(steps):
                    work._event(db, group, 'creation.stop', dict(uid=group['uid'], reason=reason[:600], manual=manual))
            self.server.creating.discard(self.group['uid'])
            self.stopped = True

    def _verify(self):
        """Only the trusted caller can supply a check. A model cannot provide commands."""
        with jobs._transaction(DB) as db:
            steps, _, rows = self._state(db)
            digest = steps['candidate']['digest']
        passed, evidence = self.verify({r['name']: r['text'].encode() for r in rows})
        require(type(passed) is bool and type(evidence) is str and 0 < len(evidence) <= 2000,
                '缺少可复核的实际检查结果。')
        with jobs._transaction(DB, write=True) as db:
            now, _, _ = self._state(db)
            require(now == steps and 'verification' not in steps, '检查期间候选发生变化。')
            work._event(db, self.group, 'creation.verification', dict(uid=self.group['uid'],
                        digest=digest, passed=passed, evidence=evidence))

    def _result(self, **options):
        view = self.inspect(**options)
        manual = view.get('repair', {}).get('manual')
        if manual and not view['eligible_digests']:
            self.stop('等待人工审核。' + manual, manual=True)
            view['stopped'] = True
        return view

    def call(self, name, args):
        require(not self.frozen, '本任务已移交，原主控不能再派发或保存。')
        arguments(name, args)
        if (self.group and self.group.get('deadline') and time.time() >= self.group['deadline']
                and name in ('test_files', 'review_files', 'revise_files')):
            return self._result(checks_only=True)
        if name == 'make_files':
            self._begin(args)
        elif name == 'revise_files':
            self._return_to_maker(args)
        elif name == 'deliver_files':
            require(self.group, '尚无候选。')
            return self._deliver(args['digest'])
        elif name == 'inspect_files':
            return self.inspect()
        else:
            with jobs._transaction(DB) as db:
                steps, left, _ = self._state(db)
                require(name in next_checks(steps, left, self.fix),
                        '当前不能验收，请核对测试结论和剩余回合。' if name == 'review_files'
                        else '测试需有未检查的新候选，并为独立验收保留回合。')
        try:
            result = work._turn(self.server, self.group, ROLES[name])
            if self.verify and ROLES[name] == 'build':
                self._verify()
            if self.group.get('repair') and (self.verify or result.get('checkpoint') or name in ('test_files', 'review_files')):
                with jobs._transaction(DB) as db:
                    steps, left, _ = self._state(db)
                if retry_policy.decision(steps, left).get('needs_audit'):
                    work._turn(self.server, self.group, 'audit')
        except Exception as exc:
            self.stop(str(exc) if isinstance(exc, store.StoreError) else type(exc).__name__)
            raise
        view = self._result(checks_only=ROLES[name] != 'build', revised=name == 'revise_files',
                            generated=ROLES[name] == 'build')
        self._reuse_checks(view, name)
        return view


def latest_source(root, owner):
    """Only the last verified save tied to this project and originating conversation."""
    root = ws.external_project(Path(local_folder.folder(root)))
    require(owner and str(UUID(owner)) == owner, '请核对原对话标识。')
    data = store.snapshot(DB)
    pid = next((p['id'] for p in data['projects'] if Path(p['root']) == root and p['status'] == 'active'), None)
    originals = {e['evidence']['uid'] for e in data['events'] if e['project_id'] == pid
                 and e['kind'] == 'creation.start' and e['evidence'].get('owner') == owner}
    for event in reversed(data['events']):
        if event['project_id'] != pid:
            continue
        evidence = event['evidence']
        if (event['kind'] == 'dialogue.returned' and evidence['owner'] == owner
                and evidence.get('receipt') and evidence.get('outcome') == 'completed'):
            return evidence['receipt']
        if event['kind'] == 'creation.saved' and evidence['uid'] in originals:
            return event['id']
    require(False, '本项目没有找到属于当前对话的已验收版本。')


def completed_children(root, receipts):
    """Select exact deliveries and, only if named, a superseded draft they resolved."""
    root, identity = files.directory(root, empty=False)
    pending = set(receipts)
    require(pending and len(pending) == len(receipts), '请指定互不重复的交付编号。')
    with jobs._transaction(DB) as db:
        data = dispatch_queue.data_in(db)
        project = next((p for p in data['projects'] if p['root'] == str(root) and p['status'] == 'active'), None)
        require(project, '项目未启用。')
        pid = project['id']
        runs = jobs.read(db, project_id=pid)
        require(runs and not any(j['status'] in ACTIVE for j in runs), '项目缺少回执或尚有执行在途。')
        repeated = {r[0] for r in db.execute('SELECT thread_id FROM jobs GROUP BY thread_id HAVING COUNT(*)>1')}
    events = [e for e in data['events'] if e['project_id'] == pid and e['source'] == work.DIALOGUE]
    leads = {e['evidence'].get('owner') for e in events if e['kind'].startswith('dialogue.')}
    groups = {e['evidence']['uid']: e['evidence'] for e in events if e['kind'] == 'creation.start'}
    children = {}

    def collect(source):
        group = groups[source['uid']]
        attempts = {group['uid'], group.get('feedback', {}).get('uid'), *(h['uid'] for h in group.get('history', []))}
        for job in runs:
            if job['task_id'] != source['task_id']:
                continue
            tid = job['thread_id']
            require(tid and tid not in leads and tid not in children and tid not in repeated
                    and job['status'] == 'completed' and any(job['request_id'] == contract.role_id(uid, role)
                    for uid in attempts if uid for role in ('build','test','review','audit')),
                    '子回合存在复用或归属不明，不归档。')
            children[tid] = job
        pending.remove(source['event'])

    for event in events:
        ref = event['id']
        if ref not in pending or event['kind'] != 'creation.saved':
            continue
        parent = work._source(data, runs, project, ref, identity)
        group = groups.get(parent['uid'], {})
        history = [e for e in events if e['task_id'] == parent['task_id']]
        returned = {e['evidence']['owner'] for e in history if e['id'] > ref and e['kind'] == 'dialogue.returned'
                    and e['evidence'].get('receipt') == ref and e['evidence'].get('outcome') == 'completed'
                    and e['evidence'].get('goal_sha256') == group.get('goal_sha256')}
        expected = {group.get('owner')} | {e['evidence']['owner'] for e in history if e['kind'] == 'dialogue.accepted'}
        require(group.get('mode') == 'new' and returned == expected and None not in expected,
                '缺少独立主对话或交接后的交付回执，不归档。')
        versions.originals(dict(root=str(root), identity=identity, parent=parent, edition=parent['edition']+1))
        collect(parent)
        draft = group.get('draft')
        if draft and draft['event'] in pending:
            old = groups.get(draft['uid'], {})
            require(old.get('owner') == group['owner'] and draft['event'] < ref, '草稿不属于此交付。')
            checked, _ = work._draft(data, runs, project, old, identity, event=draft['event'])
            require(checked == draft, '草稿来源已变化。')
            collect(draft)
    require(not pending, '请指定已交付的保存回执。未交付草稿只能与接续它的已验收交付一起选中。')
    return children


def archive_completed(root, receipts):
    """Opt-in, reversible, and scoped to the explicitly named completed deliveries."""
    children = completed_children(root, receipts)
    require(children, '没有可归档的子回合。')
    archived, retained = [], []
    with closing(bridge.Channel(_server().creation_exe, Path(root))) as client:
        bridge.initialize(client)

        def listed(job, archived):
            tid = job['thread_id']
            group = job['request_id'].split('-')[1]
            folder = ws.directory(ws.base(group) / job['request_id'])
            page = client.rpc('thread/list', includedThreadIds=[tid], cwd=str(folder), archived=archived,
                              sourceKinds=['appServer','exec','cli','vscode'], useStateDbOnly=True, limit=1)
            return len(page['data']) == 1 and page['data'][0]['id'] == tid and not page['data'][0]['turns'] \
                and Path(page['data'][0]['cwd']) == folder and page['data'][0]['status']['type'] in ('idle','notLoaded')

        for tid, job in children.items():
            if not listed(job, False):
                retained.append(tid)
                continue
            try:
                terminal = bridge.terminal_turn(client, job)
            except bridge.Blocked:
                retained.append(tid)
                continue
            if terminal['outcome'] != 'completed':
                retained.append(tid)
                continue
            client.rpc('thread/archive', threadId=tid)
            require(listed(job, True) and not listed(job, False), '归档未得到回读确认，停止后续操作。')
            archived.append(tid)
    return dict(receipts=receipts, archived=archived, skipped=retained)


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False, description='从原对话调用文件协作。UTF-8 JSON 从标准输入读取。')
    parser.add_argument('--project', required=True, help='独立项目的绝对路径')
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--current', action='store_true', help='原对话只执行一个获准的工具动作')
    mode.add_argument('--new', action='store_true', help='仅在明确授权后启动一个独立发起对话')
    mode.add_argument('--follow-up', nargs='?', const='latest', metavar='THREAD',
                      help='向项目当前独立主对话续发一次已获准的原话。指定对话时同时提供上次回合。')
    parser.add_argument('--after', metavar='TURN', help='上次已回读的原对话回合，防止重复续发')
    mode.add_argument('--return-result', metavar='THREAD', help='另获授权后仅向同一中断对话补送已核对的制作工具结果')
    mode.add_argument('--preferences', action='store_true', help='只读查询本项目的模型偏好')
    mode.add_argument('--archive-completed', action='append', type=int, metavar='RECEIPT',
                      help='仅在授权后可恢复归档指定交付的独立子回合，可重复指定交付编号')
    mode.add_argument('--connect', action='store_true', help='只读核对项目与偏好，带请求编号时登记原生工作')
    parser.add_argument('--request-id', help='原生任务的固定 UUID，仅与 --connect 同用')
    mode.add_argument('--record', action='store_true', help='只登记当前对话的原生任务和分工进度，不派发')
    mode.add_argument('--stop', action='store_true', help='由原对话停止未交付的后续分工，不取消已发出的回合')
    parser.add_argument('--brief', action='store_true', help='登记分工时只回传当前成员与验收状态')
    parser.add_argument('--task', help='原对话接续的任务编号')
    parser.add_argument('--turns', type=lambda s: s if s == 'policy' else int(s), help='获准子回合上限，或 policy 使用已配置预算')
    parser.add_argument('--repair', type=files.parse, help='仅本次生效的纠错设置，JSON 对象')
    parser.add_argument('--save', action='store_true', help='允许主控验收后排他新建')
    parser.add_argument('--fix', action='store_true', help='允许按纠错策略定向返工，计入总上限')
    parser.add_argument('--run-tests', nargs='?', const=True, default=False, choices=('auto',),
                        help='授权禁网只读实跑。单独使用时必须实跑，auto 由主控选择是否安排项目测试')
    parser.add_argument('--input', action='append', metavar='PATH', help='仅以明确列出的相对路径为只读原件，可重复')
    parser.add_argument('--source', help='已验收的保存编号、latest 最近成果，或续发时明确指定 draft 使用最近停写的草稿')
    context = parser.add_mutually_exclusive_group()
    context.add_argument('--observe-context', action='store_true', help='仅按本次授权和项目偏好检查当前回合')
    context.add_argument('--handoff-once', nargs='?', const=0, type=int, metavar='PERCENT',
                         help='已单独获准按阶段采样并交接一次，默认用项目阈值')
    parser.add_argument('--confirmed', action='store_true', help='交接前确认模式已取得本次明确确认')
    parser.add_argument('--pin-defaults', action='store_true', help='按明确指定的默认分工锁定本轮模型')
    parser.add_argument('--model', action='append', default=[], help='按明确指定的角色=模型锁定本轮，例如 build=gpt-6.2-sol')
    opt = parser.parse_args()
    require(not opt.brief or opt.record, '简报只用于原生登记。')
    require(opt.request_id is None or opt.connect, '原生任务请求标识仅用于接入。')
    watch = opt.observe_context or opt.handoff_once is not None
    require(not opt.confirmed or opt.handoff_once is not None, '请核对本次交接许可。')
    require(opt.handoff_once is None or 0 <= opt.handoff_once <= 100, '请核对阈值。')

    def observed(result):
        if watch:
            import native_relay
            result['observation'] = native_relay.check(opt.project, result.get('task'), opt)
        return result

    if opt.connect:
        require(all(value == parser.get_default(name) for name, value in vars(opt).items()
                    if name not in ('project', 'connect', 'request_id', 'observe_context', 'handoff_once', 'confirmed')), '接入不接受执行选项。')
        if opt.request_id is None:
            return observed(connection(opt.project))
        require(str(UUID(opt.request_id)) == opt.request_id, '请复用原生任务 UUID。')
        raw = sys.stdin.buffer.read(65537)
        require(len(raw) <= 65536, '登记内容过长。')
        request = files.parse(raw.decode('utf-8-sig'))
        require(type(request) is dict and 'goal' in request and
                set(request) <= {'goal','profile','required','reason','origin'}, '请核对目标、分工与来源字段。')
        return observed(record_native(opt.project, None, dict(action='task.create', **request), request_id=opt.request_id))
    require(opt.repair is None or (opt.current or opt.new or opt.follow_up) and not opt.task,
            '只能在开始新任务时指定单次策略。')
    require(not opt.input or (opt.current or opt.new) and not opt.source and not opt.task,
            '列出原件仅用于发起新任务，不与已保存版本或续发混用。')
    require(not opt.run_tests or (opt.current or opt.new or opt.follow_up) and not opt.task,
            '项目测试仅在本轮制作前单独授权。')
    require(not watch or opt.record or opt.current or opt.new or opt.follow_up or opt.return_result,
            '仅本轮对话协作可申请上下文检查。')
    auto = opt.follow_up == 'latest'
    draft = opt.source == 'draft'
    require(not draft or auto, '未交付草稿只可在同一主对话按新需求续改。')
    if auto:
        last = continuation(opt.project, draft=draft)
        require(not opt.after or opt.after == last['turn'], '上次回合已变化，未发送。')
        opt.follow_up, opt.after = last['owner'], last['turn']
        if opt.source in (None, 'latest'):
            opt.source = str(last['receipt'])
    if opt.source is not None:
        require((opt.current or opt.new or opt.follow_up) and not opt.task, '只能在本轮开始前选定原件。')
        if draft:
            opt.source = dict(owner=last['owner'], turn=last['turn'])
        elif opt.source.startswith('paused:'):
            require(opt.current and opt.source[7:], '人工暂停的日常任务只能在原对话按编号接续。')
            opt.source = dict(owner=os.environ.get('CODEX_THREAD_ID'), paused=opt.source[7:])
        elif opt.source == 'latest':
            require(not opt.new, '新对话需明确指定已验收版本。')
            opt.source = latest_source(opt.project, opt.follow_up or os.environ.get('CODEX_THREAD_ID'))
        else:
            opt.source = int(opt.source)
    require((opt.follow_up is None and opt.after is None) or
            (opt.follow_up and opt.after and opt.source),
            '独立对话续改需同时指定 --follow-up、--after 和 --source。')
    require(opt.return_result is None or opt.return_result, '缺少补送目标。')
    if opt.archive_completed:
        require(not any((opt.task, opt.turns, opt.save, opt.fix, opt.pin_defaults, opt.model)),
                '归档只接受项目和已确认交付的编号。')
        return archive_completed(opt.project, opt.archive_completed)
    if opt.return_result:
        require(opt.task and not any((opt.turns, opt.source, opt.save, opt.fix, opt.pin_defaults, opt.model)),
                '只允许指定原项目、原任务及发起对话，不能更改本轮权限。')
        from chat_host import run
        session = Session(opt.project, task=opt.task)
        session.attach(opt.return_result, returning=True)
        return run(session, relay=watcher(session, opt) if watch else None)
    if opt.preferences:
        data = store.snapshot(DB)
        project = next((p for p in data['projects'] if Path(p['root']) == Path(opt.project)
                        and p['status'] != 'trashed'), None)
        pid = project['id'] if project else None
        return dict(agent_models.selection(data['events'], pid),
                    repair=retry_policy.preferences(data['events'], pid),
                    policy=agent_models.selection(data['events'], pid, agent_models.CONTEXT))
    request = files.parse(sys.stdin.buffer.read(65537).decode('utf-8-sig'))
    require(type(request) is dict, '输入须为一个 JSON 对象。')
    if opt.record:
        require(not any((opt.turns, opt.source, opt.save, opt.fix, opt.pin_defaults, opt.model)),
                '原生登记不接受执行选项。')
        if request.get('action') in ('task.checkpoint','relay.accept','relay.release'):
            import native_relay
            require(opt.task, '接管须指定原任务编号。')
            if request['action'] == 'task.checkpoint':
                require(watch, '核对阶段采样或宿主信号许可。')
                return native_relay.check(opt.project, opt.task, opt, request)
            require(not watch, '接管不能同时申请采样或再次换聊。')
            action = native_relay.resume if request['action'] == 'relay.accept' else native_relay.release
            return action(opt.project, opt.task, request)
        result = observed(record_native(opt.project, opt.task, request))
        team = result.get('team')
        if opt.brief and team and request.get('action') in ('agent.start','agent.finish'):
            team['agents'] = [a for a in team['agents'] if a['id']==result['id']]
            team['brief'] = True
            team.pop('plans', None)
        return result
    if opt.stop:
        require(opt.task and set(request) == {'reason'} and not any(
            (opt.turns, opt.source, opt.save, opt.fix, opt.pin_defaults, opt.model)), '请指定待停止的任务和原因。')
        session = Session(opt.project, task=opt.task)
        session.attach(os.environ.get('CODEX_THREAD_ID'))
        session.stop(store._text(request, 'reason'))
        return dict(task=opt.task, stopped=True)
    goal = request.pop('goal', None)
    if auto and isinstance(goal, str):
        require(ws.digest(goal.encode()) != last['goal_sha256'],
                '这条原话已经发过，未重复发送。')
    if opt.new or opt.follow_up:
        require(not opt.task and not request, '独立发起只接收用户原话。')
    else:
        name = request.pop('tool', '')
        arguments(name, request)
        require((not opt.task and (name == 'make_files' or name == 'inspect_files' and (opt.source or opt.input)))
                or (opt.task and name != 'make_files'), '首次可查阅原件或制作，后续只用同一任务编号。')
    session = Session(opt.project, goal=goal, task=opt.task, turns=opt.turns, source=opt.source,
                      save=opt.save, fix=opt.fix, run_tests=opt.run_tests, inputs=opt.input, repair=opt.repair,
                      models=contract.DEFAULTS if opt.pin_defaults else None)
    if opt.model:
        overrides = dict(pair.split('=', 1) for pair in opt.model)
        require(not opt.task and len(overrides) == len(opt.model), '接续时不能换模型，角色不能重复。')
        session.models = agent_models.check({**session.models, **overrides})
        session.pinned = True
        session.fixed_lead = opt.pin_defaults or 'plan' in overrides
    relay = watcher(session, opt) if watch else None
    if opt.new or opt.follow_up:
        from chat_host import run
        if opt.follow_up:
            session.attach(opt.follow_up)
        return run(session, after=opt.after, relay=relay)
    session.attach(os.environ.get('CODEX_THREAD_ID'))
    if relay:
        _, value = relay.invoke(session, name, request)
        return value
    return session.call(name, request)


def watcher(session, opt):
    from dialogue_relay import policy
    return policy(session, observe=opt.observe_context, once=opt.handoff_once, confirmed=opt.confirmed)


if __name__ == '__main__':
    try:
        value = main()
    except bridge.Occupied as error:
        print(json.dumps(dict(status='occupied', thread=error.owner, sent=False, children=0,
                              link='codex://threads/' + error.owner, reason=str(error)), ensure_ascii=False))
        sys.exit(3)
    except sqlite3.Error:
        sys.exit('管理库不可用，请核对原请求回执后再决定是否重试。')
    except (OSError, ValueError, bridge.Blocked) as error:
        sys.exit(str(error) if isinstance(error, (store.StoreError, bridge.Blocked)) else '参数或路径有误，请核对。')
    print(json.dumps(value, ensure_ascii=False))
