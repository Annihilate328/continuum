"""Local viewer. A browser cannot issue tasks, accept work or change execution grants."""
import hashlib
import json
import secrets
import sqlite3
import socket
import threading
from contextlib import closing
import dispatch_queue
import local_service
import native_watch
import brand_assets
import git_workspace
import maintenance
import node_runtime
import workspaces
import bridge
import creation
import creation_files
import jobs
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl

import store
import observer
import run_control
import agent_models
import local_folder
import project_links

HERE = Path(__file__).resolve().parent
DB = workspaces.DATA / 'live/control.db'
FILES = {
    '/': ('monitor.html', 'text/html'),
    '/icons.js': ('../icons.js', 'text/javascript'),
    '/team_graph.js': ('team_graph.js', 'text/javascript'),
    '/team_graph.css': ('team_graph.css', 'text/css'),
    '/operations.css': ('operations.css', 'text/css'),
    '/operations.js': ('operations.js', 'text/javascript'),
    '/monitor.css': ('monitor.css', 'text/css'),
    '/monitor.js': ('monitor.js', 'text/javascript'),
    '/monitor_graph.js': ('monitor_graph.js', 'text/javascript'),
}


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def setup(self):
        super().setup()
        self.connection.settimeout(5)

    def log_message(self, *args):
        pass

    def reply(self, status, value, mime='application/json', *, revision=None):
        body = value if isinstance(value, bytes) else json.dumps(value).encode()
        self.send_response(status)
        self.send_header('Content-Type', mime + '; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        # Reuse connections only for ordinary, bodyless GET requests to local assets.
        # API responses, malformed requests and writes close their connection.
        if not (status == 200 and self.command == 'GET' and self.request_version == 'HTTP/1.1'
                and self.path in FILES
                and not any(k in self.headers for k in ('Transfer-Encoding', 'Content-Length', 'Expect'))
                and all(v.lower()=='keep-alive' for v in self.headers.get_all('Connection',[]))):
            self.send_header('Connection', 'close')
        if revision:
            self.send_header('X-Continuum-View', revision)
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        policy = "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
        if self.path == '/':
            policy += "; img-src 'self' data:"
        self.send_header('Content-Security-Policy',policy)
        try:
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError):
            # A navigated-away client cannot receive a second error response.
            self.close_connection = True

    def allowed(self, write=False):
        host = '127.0.0.1:' + str(self.server.server_port)
        origins = self.headers.get_all('Origin', [])
        expected = self.headers.get_all('X-Continuum-Workspace', [])
        return (self.headers.get_all('Host') == [host]
                and (not expected or expected == [maintenance.identity()['workspace']])
                and (origins == ['http://' + host] or (not origins and not write))
                and self.headers.get('Sec-Fetch-Site', 'none') in ('none', 'same-origin')
                and (not write or self.headers.get_all('X-Continuum') == [self.server.nonce]))

    def do_GET(self):
        if not self.allowed():
            return self.reply(403, {})
        if self.path == '/favicon.svg':
            return self.reply(200, brand_assets.FAVICON, 'image/svg+xml')
        if self.path == '/continuum.svg':
            return self.reply(200, brand_assets.LOGO, 'image/svg+xml')
        if self.path=='/api/identity':
            return self.reply(200,maintenance.identity())
        if self.path in ('/api/local', '/api/local?node'):
            if self.headers.get_all('X-Continuum')!=[self.server.nonce]:
                return self.reply(403,{'error':'管理服务已更新，请刷新。'})
            if self.path=='/api/local?node':
                return self.node_status(probe=False)
            try:
                with self.server.gate:
                    result=maintenance.summary(self.server,FILES)
                return self.reply(200,result)
            except (OSError,ValueError,sqlite3.Error):
                return self.reply(503,{'error':'请检查本机维护记录和管理目录。'})
        if self.path in FILES:
            name, mime = FILES[self.path]
            try:
                return self.reply(200, (HERE / name).read_bytes(), mime)
            except OSError:
                return self.reply(404, {})
        route, _, query = self.path.partition('?')
        if route == '/api/observe':
            try:
                pairs = parse_qsl(query, strict_parsing=True, keep_blank_values=True, max_num_fields=2)
            except ValueError:
                return self.reply(400, {})
            try:
                params = dict(pairs)
                home = params == {'home':'1'}
                room = params == {'operations':'1'}
                agents = bool(params.get('project')) and any(set(params)=={'project',key} and params[key]=='1'
                                                             for key in ('agents','panel'))
                if len(pairs) != len(params) or (not home and not room and not agents and params.keys() - {'project', 'task'}):
                    return self.reply(400, {})
                monitor = self.server.native_monitor if (params.get('agents')=='1'
                          and not self.server.review_only and not self.server.demo) else None
                cursor = self.headers.get('X-Continuum-Live')
                if (monitor and cursor and self.headers.get('X-Continuum-View')
                        and self.headers.get_all('X-Continuum-Workspace')==[maintenance.identity()['workspace']]
                        and self.headers.get_all('X-Continuum')==[self.server.nonce]):
                    monitor.wait_for_change(params['project'],cursor)
                view = (observer.operations_view(self.server.db) if room else
                        observer.read(self.server.db, params.get('project'), params.get('task'), home=home, agents=agents))
                if monitor:
                    monitor.attach(view,params['project'])
                view['demo'] = self.server.demo
                view['canControl'] = not self.server.review_only
                view.update(nonce=self.server.nonce, readonly=self.server.review_only or self.server.demo,
                            workspace=maintenance.identity()['workspace'])
                # Validate the whole projection, including workspace, control flags and linked state.
                # No cached record or cross-request SQLite handle survives this read.
                payload = json.dumps(view, ensure_ascii=False).encode('utf8')
                revision = hashlib.sha256(payload).hexdigest()
                if self.headers.get_all('X-Continuum-View') == [revision]:
                    return self.reply(200, dict(unchanged=True, revision=revision, workspace=view['workspace']))
                return self.reply(200, payload, revision=revision)
            except (OSError, sqlite3.Error, ValueError, KeyError, TypeError):
                return self.reply(503, {'error': '本机记录读取失败，请保留现场并刷新。'})
        if self.path.startswith('/api/git?'):
            if self.headers.get_all('X-Continuum') != [self.server.nonce]:
                return self.reply(403,{'error':'请刷新本机控制台。'})
            try:
                fields = parse_qsl(query, keep_blank_values=True, strict_parsing=True, max_num_fields=5)
                args = dict(fields)
                if len(args)!=len(fields) or not all(args.values()):
                    raise ValueError()
                pid = args.pop('project')
                details = args.pop('details', None)
                brief = args.pop('brief', None)
                if (details not in (None,'1') or brief not in (None,'1') or (brief and details)
                        or (args and not details) or args.keys()-{'ref','offset','commit','file'}
                        or ('file' in args and len(args)!=1)):
                    raise ValueError()
                offset = int(args.pop('offset', '0'))
                if not 0<=offset<=1000000 or any(not git_workspace.oid(args[k]) for k in ('commit','file') if k in args):
                    raise ValueError()
                result = git_workspace.describe(self.server.db, pid, viewer=True,
                                  details=bool(details), brief=bool(brief), offset=offset, **args)
                if details:
                    for remote in result.get('remotes', []):
                        if self.server.review_only or pid.startswith('LINK-'):
                            remote['refreshable'] = False
                        if remote.get('refreshable'):
                            remote['snapshot'] = self.server.remote_heads.get((pid, remote['name'], remote['fetch']))
                return self.reply(200, result)
            except (KeyError,ValueError,store.StoreError,sqlite3.Error,OSError):
                return self.reply(400,{'error':'请选择已登记的本机项目。'})
        # A local compatibility snapshot for maintenance and recovery clients.
        # The viewer uses only /api/observe and never downloads this full ledger.
        if self.path != '/api/state':
            return self.reply(404, {})
        try:
            with self.server.gate:
                payload = self.state_view()
            return self.reply(200, payload)
        except (sqlite3.Error, OSError, ValueError):
            return self.reply(503, {'error': '数据库不可用'})

    def state_view(self):
        # Only compatibility clients ask for the full ledger and its legacy projections.
        import checkpoint, development, git_recovery, home_approvals, orchestrator
        import oversight, project_memory, project_trash, resource_advice, share_monitor, template_access
        data,runs = snapshot(self.server.db)
        data['share_summary']=share_monitor.summary(data,runs)
        data['host_actions']=home_approvals.status(self.server)
        data['git_push']=git_recovery.timeline(data['events'],getattr(self.server,'active_push',None))
        data['goal_ready']=False
        data['creation']=creation.feature(self.server)
        data['memory']=project_memory.sources(data)
        permits=set(self.server.permits)
        usage = bridge.totals(self.server.db, runs, self.server.access)
        controls = oversight.project(data,runs,usage,self.server.access)
        orchestrator.project(data,runs,permits)
        checkpoint.project(self.server,data,runs)
        data['restart_readiness']=checkpoint.global_readiness(data,runs,
            busy=bool(getattr(self.server,'active_push',None) or self.server.callbacks))
        scopes=[g for pid in development.grants(self.server.db,self.server.access,data)
                if (g:=development.options(self.server,data,pid))]
        data['development_permits']=scopes
        data['templates']=template_access.project(self.server,data)
        data['delivery_ready']=None  # Historical receipts remain visible, publication is retired.
        data['resource_advice']=resource_advice.inspect(self.server,data,runs)
        data['reconcilable_flows']=[f['id'] for f in data.get('flows',[])
                                    if live_scope(self.server,data,f)]
        data['development_permit']=next((g for g in scopes if g['project_id']==self.server.access.get('project_id')),None)
        for g in scopes:
            g['gate']=orchestrator.preflight(self.server,data,runs,g['project_id'],g['task_id'],
                                              orchestrator.PLANNER,scope=g,enqueue=True)
        workspace_tag=hashlib.sha256(str(self.server.db.resolve()).encode('utf-8')).hexdigest()[:24]
        return project_trash.visible(dict(data, workspace_tag=workspace_tag, nonce=self.server.nonce, usage=usage, jobs=runs, **controls,
                    execution=self.server.access.get('project_id'), metering=self.server.metering,
                    read_at=datetime.now(timezone.utc).isoformat()))

    def post_body(self):
        # On Windows, closing with a pending body can discard even the error reply.
        lengths = self.headers.get_all('Content-Length', [])
        if len(lengths) != 1 or 'Transfer-Encoding' in self.headers:
            return 400, None
        try:
            size = int(lengths[0])
            if not 0 <= size <= 16384:
                return 413, None
            body = self.rfile.read(size)
        except (ValueError, OSError):
            return 400, None
        return (0, body) if len(body) == size else (400, None)

    def node_status(self, *, probe):
        available, text = node_runtime.diagnose(probe=probe)
        return self.reply(200, dict(available=available, text=text))

    def do_POST(self):
        self.close_connection = True
        if not self.allowed(True):
            self.post_body()  # Drain bounded bodies before closing, even for a missing Origin.
            if self.headers.get('Origin') and self.allowed():
                return self.reply(403, {'error':'请刷新本机查看页后再试。'})
            return self.reply(403, {})
        if not self.server.life.begin():
            return self.reply(409, {'error':'服务正在停止，请重新打开控制台。'})
        try:
            return self.post_command()
        finally:
            self.server.life.end()

    def post_command(self):
        try:
            status, body = self.post_body()
            if status:
                return self.reply(status, {})
            if self.path not in ('/api/run-control', '/api/project-control', '/api/agent-models', '/api/project-records', '/api/local', '/api/git/branches', '/api/native-live', '/api/native-recovery', '/api/native-usage'):
                return self.reply(404, {})
            if self.headers.get_content_type() != 'application/json':
                return self.reply(415, {})
            cmd = creation_files.parse(body)
            if type(cmd) is not dict:
                raise ValueError()
            if self.server.review_only and self.path != '/api/local':
                return self.reply(403, {'error': '当前只允许查看记录。'})
            if self.path in ('/api/run-control', '/api/project-control'):
                if self.headers.get_all('X-Continuum-Workspace') != [maintenance.identity()['workspace']]:
                    return self.reply(403, {'error':'请核实工作区后重试。'})
                with self.server.gate:
                    change = run_control.change_project if self.path == '/api/project-control' else run_control.change
                    return self.reply(200, change(self.server.db, cmd))
            if self.server.demo and not (self.path == '/api/local' and cmd.get('action') == 'stop'):
                return self.reply(403, {'error':'演示窗口仅允许模拟暂停与恢复。'})
            if self.path in ('/api/native-live', '/api/native-recovery', '/api/native-usage'):
                monitor = self.server.native_monitor
                if (not monitor or self.server.db != DB or self.server.review_only or self.server.demo
                        or self.headers.get_all('X-Continuum-Workspace') != [maintenance.identity()['workspace']]):
                    return self.reply(403, {})
                if self.path == '/api/native-usage':
                    import native_usage
                    if (cmd.keys() != {'project','task','owner','confirm'} or cmd['confirm'] is not True
                            or not native_watch.uuid(cmd['owner'])):
                        return self.reply(400, {})
                    reading = native_usage.collect(DB, cmd['project'], cmd['task'], confirmed_owner=cmd['owner'])
                    return self.reply(200, dict(complete=reading['complete'], missing=reading['missing']))
                if self.path == '/api/native-recovery':
                    import native_recovery
                    return self.reply(200, native_recovery.command(self.server, cmd))
                with self.server.gate:
                    result = monitor.command(DB, self.server.nonce, cmd)
                return self.reply(200, result)
            if self.path == '/api/git/branches':
                import git_targets
                git_targets.refresh_branches(self.server, cmd)
                return self.reply(200, {})
            if self.path == '/api/agent-models':
                return self.reply(200, agent_models.update(self.server.db, cmd))
            if self.path == '/api/project-records':
                if cmd.get('action') == 'choose':
                    return self.reply(200, local_folder.choose(self.server, cmd, self.connection))
                if cmd.get('action') in ('add','rename'):
                    return self.reply(200, local_folder.register(self.server.db, cmd))
                if cmd.get('action') in ('link','rename-link','unlink'):
                    return self.reply(200, project_links.change(self.server.db, cmd))
                if cmd.get('action') in ('open','view'):
                    return self.reply(200, local_folder.destination(self.server.db, cmd))
                import project_trash
                return self.reply(200,project_trash.command(self.server,cmd))
            if self.path == '/api/local':
                if cmd.get('action') == 'resolve-job':
                    if self.server.review_only or self.headers.get_all('X-Continuum-Workspace') != [maintenance.identity()['workspace']]:
                        return self.reply(403, {'error':'请核实本机工作区后重试。'})
                    if set(cmd) != {'action','project_id','task_id','job','repair','reason','request_id'}:
                        raise ValueError()
                    projects = store.snapshot(self.server.db)['projects']
                    if not any(p['id'] == cmd['project_id'] and p['status'] != 'trashed' for p in projects):
                        return self.reply(403, {'error':'仅可登记本机项目的修复。'})
                    import oversight
                    record = dict(project_id=cmd['project_id'], task_id=cmd['task_id'], kind='job.resolved',
                                  request_id=cmd['request_id'], revision=0,
                                  evidence={k:cmd[k] for k in ('job','repair','reason')})
                    return self.reply(200, oversight.record(self.server.db, record))
                if cmd=={'action':'stop','confirm':'idle-only'}:
                    self.server.life.stop(self.server)
                    try:
                        self.reply(200, {'stopping':True})
                    finally:
                        self.server.shutdown()
                    return
                if cmd == {'action':'check-node'} and not self.server.review_only:
                    return self.node_status(probe=True)
                if cmd.get('action') == 'backup' and not self.server.review_only:
                    return self.reply(200, maintenance.backup_request(self.server,cmd))
                return self.reply(403, {})
        except store.StoreError as exc:
            return self.reply({'conflict':409,'blocked':409,'not_found':404}.get(exc.code,400),
                              {'error': str(exc), 'code': exc.code,
                               **({'issue':'file'} if getattr(exc,'issue',None)=='file' else {})})
        except (TypeError, ValueError, KeyError, RecursionError, OverflowError):
            return self.reply(400, {'error':'检查字段和本机目录'})
        except (sqlite3.Error, OSError, bridge.Blocked):
            return self.reply(503, {'error':'记录或宿主接口不可用，请核实后再试。'})


def live_scope(server,data,f):
    if 'development' not in f or f['phase'] in dispatch_queue.END or not server.access:
        return False
    import development
    g=development.grant(server.db,server.access,f['project_id'],data,tid=f['task_id'])
    if not g or not development.matches(data,g):
        return False
    try:
        development.authorized(server,f,data)
    except (store.StoreError,OSError):
        return False
    return True


def snapshot(path):
    def first_open():
        # A fresh workspace has no schema yet. Viewing it must not create a database.
        data=store.snapshot(path)
        for name in ('flows','queue','queue_history','resources','decisions'):
            data.setdefault(name,[])
        return data,[]
    if not path.is_file():
        return first_open()
    with closing(store._connect(path,readonly=True)) as db:
        db.execute('BEGIN')
        if not store._schema(db):
            return first_open()
        import resource_pool, resources
        data=dispatch_queue.data_in(db)
        data['queue_history']=dispatch_queue.journal(db)
        data['resources']=resources.records(db)
        data['decisions']=resource_pool.decisions(db)
        return data,jobs.read(db)


class LocalServer(ThreadingHTTPServer):
    # Several tabs can request all of the static assets before the accept loop
    # runs again. The default TCP backlog of five can refuse even local clients.
    request_queue_size = 64

    if hasattr(socket,'SO_EXCLUSIVEADDRUSE'):
        allow_reuse_address=False

        def server_bind(self):
            self.socket.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
            super().server_bind()


def make_server(db, port=0):
    if port in (18769, 18775):
        raise ValueError('不能绑定正式版或前一试用版端口。')
    server = LocalServer(('127.0.0.1', port), Handler)
    server.db = Path(db)
    server.native_monitor = None
    server.review_only = False
    server.demo = False
    if server.db.parts[-3:] == ('records', 'live', 'control.db'):
        root = server.db.parents[2]
        marker = root / '.continuum-demo'
        if marker.is_file() and marker.stat().st_size < 4096:
            server.demo = marker.read_bytes() == str(root.resolve()).encode('utf-8')
    server.gate = threading.RLock()
    server.remote_heads = {}
    server.remote_lock = threading.Lock()
    server.life = local_service.Lifecycle()
    server.permits = set()
    server.standby = set()
    server.continuation_errors = {}
    server.project_tickets = {}
    server.callbacks = {}
    server.access = {}
    server.metering = False
    creation.setup(server)
    server.nonce = secrets.token_urlsafe()
    return server


def run_local(*, on_ready=None, isolated=False, port=workspaces.PORT, review_only=False):
    """Start a viewer without a dispatcher, even with existing execution records."""
    workspaces.directory(DB.parent,create=True)
    if review_only and (isolated or port != 0 or not DB.is_file() or DB.with_name('access.json').exists()):
        raise ValueError('单独复核需使用原有的独立工作区，不允许接入执行。')
    if isolated and DB.with_name('access.json').exists():
        raise ValueError('测试工作区不允许包含执行授权。')
    if not isolated and not review_only and port != workspaces.PORT and (port != 0 or DB.exists() or DB.with_name('access.json').exists()):
        raise ValueError('临时查看服务需使用全新独立工作区。')
    with make_server(DB, 0 if isolated and port == workspaces.PORT else port) as server:
        server.review_only = review_only
        # An observer may start while a conversation owns a live turn. Never
        # reconcile another process's jobs, recover approvals or restore a queue.
        permit=DB.with_name('access.json')
        if not isolated and not review_only and permit.is_file():
            cfg=json.loads(permit.read_text('utf8'))
            executable=local_service.executable(cfg['exe'])
            if (Path(cfg['root'])==bridge.ROOT and executable
                    and 'limit' in cfg and (cfg['limit'] is None or
                    (type(cfg['limit']) is int and cfg['limit']>=0))):
                server.access=dict(cfg,exe=str(executable))
        url='http://127.0.0.1:'+str(server.server_port)+'/'
        print(url, flush=True)
        if on_ready:
            on_ready(url)
        if not isolated and not review_only and not server.demo and port != 0:
            server.native_monitor = native_watch.Monitor()
            server.native_monitor.restore(DB)
        try:
            server.serve_forever()
        finally:
            if server.native_monitor:
                worker = server.native_monitor.close()
                if worker:
                    worker.join(10)


if __name__=='__main__':
    run_local()
