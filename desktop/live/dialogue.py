"""Native ledger CLI. Historical file work is never dispatched or resumed."""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import secrets
import sqlite3
import stat
import sys
from uuid import UUID

# In isolated CLI mode import only from this trusted application, never the target project.
if __name__ == '__main__' and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import agent_models
import bridge
import creation_contract as contract
import creation_files as files
import project_links
import retry_policy
import jobs
import local_folder
import native_team
from oversight import global_hold, require
import store
import workspaces as ws

DB = ws.DATA/'live/control.db'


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
    """Read only the current settings. An unrelated source cannot shadow a preference."""
    events = store.Events(store._event(row) for row in db.execute(
        """SELECT * FROM events WHERE id IN (
            SELECT max(id) FROM events WHERE kind='control.global' OR (project_id=? AND
            ((source=? AND kind IN (?,?,?)) OR (source=? AND kind=?))) GROUP BY kind
        ) ORDER BY id""", (pid, agent_models.SOURCE, agent_models.KIND, agent_models.CONTEXT,
                          agent_models.DISPATCH[1], retry_policy.REPAIR[2], retry_policy.KIND)))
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
    hold = global_hold(events)
    return dict(project=pid, status=project['status'] if project else 'unregistered', tasks=tasks,
                paused=hold['paused'] or bool(project and project['status'] != 'active'),
                dispatch=agent_models.dispatch(events, pid),
                models=agent_models.selection(events, pid)['models'],
                repair=retry_policy.preferences(events, pid)['repair'],
                hold_revision=hold['revision'], **agent_models.selection(events, pid, agent_models.CONTEXT))


def native_record(db, pid, tid, owner):
    ref = db.execute("SELECT evidence FROM events WHERE project_id=? AND task_id=? AND source=? "
                     "AND kind='dialogue.native' ORDER BY id LIMIT 1", (pid, tid, native_team.SOURCE)).fetchone()
    body = json.loads(ref[0]) if ref else {}
    require(body.get('owner') and body.get('server_project') == native_team.actor()[1]
            and native_team.controller(db, pid, tid, body['owner']) == owner,
            '仅当前主控可更新，冻结期间请核对接管回执。')
    return body


def _action(request, tid):
    action = request.get('action')
    fields = {
        'task.create': ('goal', 'profile reason required origin condition'),
        'task.extend': ('reason expected_version', 'profile required'),
        'task.transition': ('status expected_version evidence', 'basis'),
        'assignment.create': ('assignment_id title thread_id model reasoning write_paths', ''),
        'assignment.transition': ('assignment_id thread_id status expected_version evidence', ''),
        'agent.plan': ('assignment_id capabilities', 'override choice fork_turns reuse remaining reserve'),
        'agent.failed': ('assignment_id reason', ''),
        'agent.start': ('assignment_id thread_id role title', 'model reasoning write_paths kind parent depends retry_of fork_turns'),
        'agent.finish': ('assignment_id thread_id status expected_version basis report evidence', 'then'),
    }
    message = '请按原对话实际状态登记。'
    require(isinstance(action, str) and action in fields and (action == 'task.create') == (not tid), message)
    required, optional = fields[action]
    require(set(request) - set(optional.split()) == {'action', *required.split()}, message)
    return action


def record_native(root, tid, request, *, request_id=None, brief=False):
    """Log an existing conversation's work, never launch, impersonate host proof or adopt old tasks."""
    owner, server_project = native_team.actor()
    require(owner and str(UUID(owner)) == owner, '缺少原对话标识。')
    root = ws.external_project(Path(local_folder.folder(root)))
    source = native_team.SOURCE
    action = _action(request, tid)
    follow = request.get('then')
    if 'then' in request:
        require(request['status'] == 'accepted' and type(follow) is dict
                and (_action(follow, tid) == 'agent.plan' or
                     follow['action'] == 'task.transition' and follow['status'] == 'completed'
                     and follow.get('basis') == request['basis']), '只可在验收后衔接派发决策或同版结案。')
    if not tid:
        goal = store._text(request, 'goal')
        require(len(goal) <= 1200, '请简明登记目标。')
        goal.encode('utf8')
        plan = native_team.decide(request)
        condition = request.get('condition')
        if 'condition' in request:
            require(condition == store._text(request, 'condition') and condition.isprintable() and len(condition) <= 100,
                    '比较条件须为 1 到 100 个可见字符，首尾不留空白。')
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
        settings = connection_events(db, pid)
        dispatch = agent_models.dispatch(settings, pid)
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
                    require(not global_hold(settings)['paused'], '全局已暂停，未登记新任务。')
                # The store compares the entire original command before accepting a replay.
                store.apply_in(db, dict(create, request_id=key))
                if prior:
                    row = store._require(db, 'tasks', project_id=pid, id=prior['task_id'])
                    original = native_record(db, pid, row['id'], owner)
                    saved = original.get('plan')
                    require(original.get('origin') == origin and original.get('condition') == condition and
                            (saved == plan or saved is None and not {'profile','required'}.intersection(request)),
                            '原登记的分工判断、来源或比较条件不同，请核对原任务。')
                    return dict(project=pid, task=row['id'], id=row['id'], version=row['version'],
                                dispatch=dispatch,
                                status=row['status'], reused=True, **({'origin': origin} if origin else {}),
                                **native_team.instruction(saved, resumed=row['status']))
            else:
                require(not global_hold(settings)['paused'], '全局已暂停，未登记新任务。')
                store.apply_in(db, create)
            native = dict(owner=owner, plan=plan, edition=ws.VERSION)
            if condition:
                native['condition'] = condition
            if origin:
                require(origin != owner, '来源对话与主控相同时无需另填来源。')
                native['origin'] = origin
            if server_project:
                native['server_project'] = server_project
            store.apply_in(db, dict(scope, action='event.record', kind='dialogue.native', evidence=native))
            request = dict(action='task.transition', status='running', expected_version=1, evidence='原对话接手。')
            result = store.apply_in(db, dict(scope, **request))['entity']
            extra = dict(dispatch=dispatch, **native_team.instruction(plan))
        else:
            native_record(db, pid, tid, owner)
            paused = global_hold(settings)['paused'] or p['status'] != 'active'
            if action in ('agent.plan','agent.failed'):
                return native_team.prepare(db, scope, owner, request, dispatch, paused)
            result = native_team.change(db, scope, owner, request, paused, dispatch)
            brief = brief and action in ('agent.start','agent.finish')
            extra = {}
            if follow:
                if follow['action'] == 'agent.plan':
                    extra['dispatch'] = native_team.prepare(db, scope, owner, follow, dispatch, paused)['dispatch']
                else:
                    closed = native_team.change(db, scope, owner, follow, paused)
                    extra['completed'] = result['task_version'] = closed['version']
            team = extra['team'] = native_team.read(db, pid, tid, detailed=not brief)
            if brief:
                extra['task_version'] = result['task_version']
                member, = (a for a in team['agents'] if a['id'] == result['id'])
                for key in ('version', 'status', 'label'):
                    del member[key]
                team.update(brief=True, agents=[member])
                for key in ('plans', 'required', 'kinds'):
                    del team[key]
                if paused:
                    team['paused'] = True
        if not tid and origin:
            extra['origin'] = origin
        if request_id is not None:
            extra.update(project=pid, reused=False)
        return dict(task=scope['task_id'], id=result['id'], version=result['version'], status=result['status'], **extra)


def legacy(project, task, reason=None):
    """Read minimal legacy receipts. A stop is local to this ledger, not a host cancellation."""
    import continuity
    import creation
    require(task and ledger_exists(), '请指定已有文件任务的编号。')
    root = ws.external_project(Path(local_folder.folder(project)))
    with jobs._transaction(DB, write=reason is not None) as db:
        p = local_project(db, root)
        require(p and p['status'] != 'trashed', '请核对原项目。')
        pid = p['id']
        rows = [dict(r) for r in db.execute("""
            SELECT id, kind, json_extract(evidence,'$.uid') AS uid,
                   json_extract(evidence,'$.digest') AS digest
            FROM events WHERE project_id=? AND task_id=? AND source IN (?,?)
              AND kind LIKE 'creation.%' ORDER BY id""", (pid, task, creation.SOURCE, creation.DIALOGUE))]
        start = next((r for r in reversed(rows) if r['kind']=='creation.start'), None)
        require(start and start['uid'], '未找到旧文件任务。')
        item, = continuity._snapshot(db, pid, task)
        if reason is None:
            return dict(item, records=rows, dispatch=False,
                        migration='仅核对本库。未结案或已验收待保存的文件任务留在 1.4 原环境按原编号收尾。')
        owner = os.environ.get('CODEX_THREAD_ID')
        event = store._event(db.execute('SELECT * FROM events WHERE id=?', (start['id'],)).fetchone())
        group = event['evidence']
        require(owner and str(UUID(owner)) == owner and event['source'] == creation.DIALOGUE
                and group.get('mode') == 'current' and group.get('owner') == owner and p['status']=='active'
                and group.get('root') == str(root) and group.get('project_id') == pid and group.get('task_id') == task
                and group.get('identity') == files.directory(str(root), empty=False)[1]
                and item['status']=='running' and item['version']==group.get('version'),
                '仅可在原主控停止本库当前版本的旧文件任务。')
        active = {r['kind'] for r in rows if r['uid']==start['uid'] and r['id']>=start['id']}
        require(not active.intersection({'creation.saving','creation.saved','creation.partial','creation.reject',
                                     'creation.superseded','creation.continued'})
                and not item['assignments'] and all(j['stage'] in ('completed','unsent') for j in item['jobs'])
                and all(a['state'] in ('recorded','resolved','withdrawn') for a in item['approvals'])
                and not db.execute("""SELECT 1 FROM events WHERE project_id=? AND task_id=?
                    AND kind IN ('dialogue.frozen','dialogue.accepted','dialogue.native')""", (pid,task)).fetchone(),
                '任务已有交接、保存或未确认操作，请在原环境核对。')
        if 'creation.stop' not in active:
            store.apply_in(db, dict(action='event.record', project_id=pid, task_id=task,
                           kind='creation.stop', source=creation.DIALOGUE,
                           evidence=dict(uid=start['uid'], reason=reason[:600], manual=True)))
        return dict(task=task, stopped=True, local_only=True)


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False, description='登记原生协作。旧文件任务仅支持核对与本库停写，未完成工作留在 1.4 原环境收尾。')
    parser.add_argument('--project', required=True, help='独立项目的绝对路径')
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--preferences', action='store_true', help='只读查询本项目的模型偏好')
    mode.add_argument('--connect', action='store_true', help='只读核对项目与偏好，带请求编号时登记原生工作')
    parser.add_argument('--request-id', help='原生任务的固定 UUID，仅与 --connect 同用')
    mode.add_argument('--record', action='store_true', help='只登记当前对话的原生任务和分工进度，不派发')
    mode.add_argument('--legacy', action='store_true', help='按任务编号只读核对旧文件任务')
    mode.add_argument('--stop', action='store_true', help='仅在本库记录旧文件任务停写，不取消宿主回合')
    parser.add_argument('--brief', action='store_true', help='登记分工时只回传当前成员与验收状态')
    parser.add_argument('--task', help='原对话接续的任务编号')
    context = parser.add_mutually_exclusive_group()
    context.add_argument('--observe-context', action='store_true', help='仅按本次授权和项目偏好检查当前回合')
    context.add_argument('--handoff-once', nargs='?', const=0, type=int, metavar='PERCENT',
                         help='已单独获准按阶段采样并交接一次，默认用项目阈值')
    parser.add_argument('--confirmed', action='store_true', help='交接前确认模式已取得本次明确确认')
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

    def read_request():
        raw = sys.stdin.buffer.read(65537)
        require(len(raw) <= 65536, '登记内容过长。')
        request = files.parse(raw.decode('utf-8-sig'))
        require(type(request) is dict, '输入须为一个 JSON 对象。')
        return request

    if opt.connect:
        require(all(value == parser.get_default(name) for name, value in vars(opt).items()
                    if name not in ('project', 'connect', 'request_id', 'observe_context', 'handoff_once', 'confirmed')), '接入不接受执行选项。')
        if opt.request_id is None:
            return observed(connection(opt.project))
        require(str(UUID(opt.request_id)) == opt.request_id, '请复用原生任务 UUID。')
        request = read_request()
        require('goal' in request and
                set(request) <= {'goal','profile','required','reason','origin','condition'}, '请核对目标、分工、来源与比较条件。')
        return observed(record_native(opt.project, None, dict(action='task.create', **request), request_id=opt.request_id))
    require(not watch or opt.record, '只有原生工作可申请上下文检查。')
    if opt.legacy:
        return legacy(opt.project, opt.task)
    if opt.preferences:
        data = store.snapshot(DB)
        project = next((p for p in data['projects'] if Path(p['root']) == Path(opt.project)
                        and p['status'] != 'trashed'), None)
        pid = project['id'] if project else None
        return dict(agent_models.selection(data['events'], pid),
                    dispatch=agent_models.dispatch(data['events'], pid),
                    repair=retry_policy.preferences(data['events'], pid),
                    policy=agent_models.selection(data['events'], pid, agent_models.CONTEXT))
    request = read_request()
    if opt.record:
        if request.get('action') in ('task.checkpoint','relay.accept','relay.release'):
            import native_relay
            require(opt.task, '接管须指定原任务编号。')
            if request['action'] == 'task.checkpoint':
                require(watch, '核对阶段采样或宿主信号许可。')
                return native_relay.check(opt.project, opt.task, opt, request)
            require(not watch, '接管不能同时申请采样或再次换聊。')
            action = native_relay.resume if request['action'] == 'relay.accept' else native_relay.release
            return action(opt.project, opt.task, request)
        return observed(record_native(opt.project, opt.task, request, brief=opt.brief))
    require(opt.stop and opt.task and set(request) == {'reason'}, '请指定待停止的任务和原因。')
    return legacy(opt.project, opt.task, store._text(request, 'reason'))


if __name__ == '__main__':
    try:
        value = main()
    except sqlite3.Error:
        sys.exit('管理库不可用，请核对原请求回执后再决定是否重试。')
    except (OSError, ValueError, bridge.Blocked) as error:
        sys.exit(str(error) if isinstance(error, (store.StoreError, bridge.Blocked)) else '参数或路径有误，请核对。')
    print(json.dumps(value, ensure_ascii=False))
