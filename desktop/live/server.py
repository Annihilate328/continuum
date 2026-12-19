"""Local control plane. GET reads the ledger only. Explicit POST gates all actions."""
import hashlib
import json
import secrets
import sqlite3
import socket
import threading
from contextlib import closing
import oversight
import orchestrator
import checkpoint
import development
import dispatch_queue
import resources
import template_access
import goals
import local_folder
import git_workspace
import git_inventory
import git_commit
import git_publish
import git_recovery
import project_inventory
import plan_editor
import project_memory
import quality
import maintenance
import workspaces
import resource_advice
import resource_pool
import delivery
import revision_history
import revisions
import bridge
import home_approvals
import jobs
import meter
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl

import store

HERE = Path(__file__).resolve().parent
DB = HERE.parents[1] / 'records/live/control.db'
FILES = {'/': ('index.html', 'text/html'), '/app.js': ('app.js', 'text/javascript'),
         '/icons.js': ('../icons.js', 'text/javascript'),
         '/board.js': ('board.js', 'text/javascript'),
         '/team_graph.js': ('team_graph.js', 'text/javascript'),
         '/team_graph.css': ('team_graph.css', 'text/css'),
         '/team_diff.js': ('team_diff.js', 'text/javascript'),
         '/team_timing.js': ('team_timing.js', 'text/javascript'),
         '/team_transfer.js': ('team_transfer.js', 'text/javascript'),
         '/team_manifest.js': ('team_manifest.js', 'text/javascript'),
         '/team_audit.js': ('team_audit.js', 'text/javascript'),
         '/team_report.js': ('team_report.js', 'text/javascript'),
         '/execution_trace.js': ('execution_trace.js', 'text/javascript'),
         '/execution_order.js': ('execution_order.js', 'text/javascript'),
         '/execution_boundary.js': ('execution_boundary.js', 'text/javascript'),
         '/execution_view.js': ('execution_view.js', 'text/javascript'),
         '/run_desk.js': ('run_desk.js', 'text/javascript'),
         '/run_desk.css': ('run_desk.css', 'text/css'),
         '/run_steps.js': ('run_steps.js', 'text/javascript'),
         '/run_history.js': ('run_history.js', 'text/javascript'),
         '/run_status.js': ('run_status.js', 'text/javascript'),
         '/run_details.js': ('run_details.js', 'text/javascript'),
         '/seat_summary.js': ('seat_summary.js', 'text/javascript'),
         '/seat_view.js': ('seat_view.js', 'text/javascript'),
         '/watch_health.js': ('watch_health.js', 'text/javascript'),
         '/plan_digest.js': ('plan_digest.js', 'text/javascript'),
         '/attention.js': ('attention.js', 'text/javascript'),
         '/task_links.js': ('task_links.js', 'text/javascript'),
         '/task_cost.js': ('task_cost.js', 'text/javascript'),
         '/task_tree.js': ('task_tree.js', 'text/javascript'),
         '/task_tree.css': ('task_tree.css', 'text/css'),
         '/record_state.js': ('record_state.js', 'text/javascript'),
         '/meter_message.js': ('meter_message.js', 'text/javascript'),
         '/record_help.js': ('record_help.js', 'text/javascript'),
         '/record_help.css': ('record_help.css', 'text/css'),
         '/view_scope.js': ('view_scope.js', 'text/javascript'),
         '/view_routes.js': ('view_routes.js', 'text/javascript'),
         '/project_scope.js': ('project_scope.js', 'text/javascript'),
         '/project_scope.css': ('project_scope.css', 'text/css'),
         '/project_capabilities.js': ('project_capabilities.js', 'text/javascript'),
         '/folder_recovery.js': ('folder_recovery.js', 'text/javascript'),
         '/access_steps.js': ('access_steps.js', 'text/javascript'),
         '/access_steps.css': ('access_steps.css', 'text/css'),
         '/goal_modes.js': ('goal_modes.js', 'text/javascript'),
         '/goal_impact.js': ('goal_impact.js', 'text/javascript'),
         '/intent_bar.js': ('intent_bar.js', 'text/javascript'),
         '/intent_bar.css': ('intent_bar.css', 'text/css'),
         '/find_rank.js': ('find_rank.js', 'text/javascript'),
         '/nav_sections.js': ('nav_sections.js', 'text/javascript'),
         '/finder.js': ('finder.js', 'text/javascript'),
         '/finder.css': ('finder.css', 'text/css'),
         '/draft_shape.js': ('draft_shape.js', 'text/javascript'),
         '/plan_drafts.js': ('plan_drafts.js', 'text/javascript'),
         '/plan_drafts.css': ('plan_drafts.css', 'text/css'),
         '/branch_focus.js': ('branch_focus.js', 'text/javascript'),
         '/branch_summary.js': ('branch_summary.js', 'text/javascript'),
         '/branch_brief.js': ('branch_brief.js', 'text/javascript'),
         '/branch_brief.css': ('branch_brief.css', 'text/css'),
         '/action_order.js': ('action_order.js', 'text/javascript'),
         '/response_gate.js': ('response_gate.js', 'text/javascript'),
         '/review_desk.js': ('review_desk.js', 'text/javascript'),
         '/review_desk.css': ('review_desk.css', 'text/css'),
         '/delivery_link.js': ('delivery_link.js', 'text/javascript'),
         '/delivery_coverage.js': ('delivery_coverage.js', 'text/javascript'),
         '/receipt_desk.js': ('receipt_desk.js', 'text/javascript'),
         '/receipt_desk.css': ('receipt_desk.css', 'text/css'),
         '/git_desk.js': ('git_desk.js', 'text/javascript'),
         '/git_desk.css': ('git_desk.css', 'text/css'),
         '/git_change_desk.js': ('git_change_desk.js', 'text/javascript'),
         '/git_change_desk.css': ('git_change_desk.css', 'text/css'),
         '/publish_desk.js': ('publish_desk.js', 'text/javascript'),
         '/publish_desk.css': ('publish_desk.css', 'text/css'),
         '/push_board.js': ('push_board.js', 'text/javascript'),
         '/push_history.js': ('push_history.js', 'text/javascript'),
         '/push_history.css': ('push_history.css', 'text/css'),
         '/roadmap.js': ('roadmap.js', 'text/javascript'),
         '/roadmap.css': ('roadmap.css', 'text/css'),
         '/workflow_index.js': ('workflow_index.js', 'text/javascript'),
         '/workflow_edges.js': ('workflow_edges.js', 'text/javascript'),
         '/overview.js': ('overview.js', 'text/javascript'),
         '/overview.css': ('overview.css', 'text/css'),
         '/stack_profile.js': ('stack_profile.js', 'text/javascript'),
         '/file_advice.js': ('file_advice.js', 'text/javascript'),
         '/profile.js': ('profile.js', 'text/javascript'),
         '/profile.css': ('profile.css', 'text/css'),
         '/goal_outline.js': ('goal_outline.js', 'text/javascript'),
         '/timeline_layout.js': ('timeline_layout.js', 'text/javascript'),
         '/plan_editor.js': ('plan_editor.js', 'text/javascript'),
         '/milestones.css': ('milestones.css', 'text/css'),
         '/rework_map.js': ('rework_map.js', 'text/javascript'),
         '/crew.js': ('crew.js', 'text/javascript'),
         '/crew.css': ('crew.css', 'text/css'),
         '/memory_index.js': ('memory_index.js', 'text/javascript'),
         '/memory.js': ('memory.js', 'text/javascript'),
         '/memory.css': ('memory.css', 'text/css'),
         '/seat_pressure.js': ('seat_pressure.js', 'text/javascript'),
         '/allocation.js': ('allocation.js', 'text/javascript'),
         '/allocation.css': ('allocation.css', 'text/css'),
         '/release_risk.js': ('release_risk.js', 'text/javascript'),
         '/quality.js': ('quality.js', 'text/javascript'),
         '/quality.css': ('quality.css', 'text/css'),
         '/spend_rollup.js': ('spend_rollup.js', 'text/javascript'),
         '/flow_performance.js': ('flow_performance.js', 'text/javascript'),
         '/insights.js': ('insights.js', 'text/javascript'),
         '/insights.css': ('insights.css', 'text/css'),
         '/runtime_health.js': ('runtime_health.js', 'text/javascript'),
         '/local_desk.js': ('local_desk.js', 'text/javascript'),
         '/local_desk.css': ('local_desk.css', 'text/css'),
         '/source_selection.js': ('source_selection.js', 'text/javascript'),
         '/team_editor.js': ('team_editor.js', 'text/javascript'),
         '/team_editor.css': ('team_editor.css', 'text/css'),
         '/home.js': ('home.js', 'text/javascript'),
         '/home.css': ('home.css', 'text/css'),
         '/goals.js': ('goals.js', 'text/javascript'),
         '/goals.css': ('goals.css', 'text/css'),
         '/project_start.js': ('project_start.js', 'text/javascript'),
         '/action_inbox.js': ('action_inbox.js', 'text/javascript'),
         '/action_inbox.css': ('action_inbox.css', 'text/css'),
         '/branch_activity.js': ('branch_activity.js', 'text/javascript'),
         '/branch_activity.css': ('branch_activity.css', 'text/css'),
         '/fleet.js': ('fleet.js', 'text/javascript'),
         '/fleet.css': ('fleet.css', 'text/css'),
         '/project_console.js': ('project_console.js', 'text/javascript'),
         '/decision_view.js': ('decision_view.js', 'text/javascript'),
         '/project_console.css': ('project_console.css', 'text/css'),
         '/change_view.js': ('change_view.js', 'text/javascript'),
         '/revision_view.js': ('revision_view.js', 'text/javascript'),
         '/revision_view.css': ('revision_view.css', 'text/css'),
         '/navigation.js': ('navigation.js', 'text/javascript'),
         '/board.css': ('board.css', 'text/css'),
         '/development.css': ('development.css', 'text/css'),
         '/style.css': ('style.css', 'text/css')}
GOAL_UI = {'/goal_entry.js': ('goal_entry.js', 'text/javascript'),
           '/goal_entry.css': ('goal_entry.css', 'text/css')}
PROJECT_UI = {'/'+stem+'.'+suffix:(stem+'.'+suffix,mime)
              for stem in ('project_intake','project_guide')
              for suffix,mime in [('css','text/css'),('js','text/javascript')]}
FIELDS = {
    'project.create': {'name', 'root'},
    'project.transition': {'expected_version', 'status'},
    'task.create': {'task_id', 'title', 'evidence'},
    'task.transition': {'task_id', 'expected_version', 'status', 'evidence'},
    'event.record': {'task_id', 'kind', 'evidence'},
}


def ready(files):
    return all((HERE / f).is_file() for f,_ in files.values())


def goal_ready():
    return ready(GOAL_UI) and all((HERE/n).is_file() for n in ('goal_match.py','team_rules.py','team_editor.js'))


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(5)

    def log_message(self, *args):
        pass

    def reply(self, status, value, mime='application/json'):
        body = value if isinstance(value, bytes) else json.dumps(value).encode()
        self.send_response(status)
        self.send_header('Content-Type', mime + '; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy',
                         "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        try:
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError):
            # A navigated-away client cannot receive a second error response.
            self.close_connection = True

    def allowed(self, write=False):
        host = '127.0.0.1:' + str(self.server.server_port)
        origins = self.headers.get_all('Origin', [])
        return (self.headers.get_all('Host') == [host]
                and (origins == ['http://' + host] or (not origins and not write))
                and self.headers.get('Sec-Fetch-Site', 'none') in ('none', 'same-origin')
                and (not write or self.headers.get_all('X-Continuum') == [self.server.nonce]))

    def do_GET(self):
        if not self.allowed():
            return self.reply(403, {})
        if self.path=='/api/identity':
            return self.reply(200,maintenance.identity())
        if self.path=='/api/local':
            if self.headers.get_all('X-Continuum')!=[self.server.nonce]:
                return self.reply(403,{'error':'管理服务已更新，请刷新。'})
            try:
                with self.server.gate:
                    result=maintenance.summary(self.server,FILES|GOAL_UI|PROJECT_UI)
                return self.reply(200,result)
            except (OSError,ValueError,sqlite3.Error):
                return self.reply(503,{'error':'请检查本机维护记录和管理目录。'})
        if self.path in FILES or self.path in PROJECT_UI or self.path in GOAL_UI:
            name, mime = (FILES | PROJECT_UI | GOAL_UI)[self.path]
            if not (HERE / name).is_file():
                return self.reply(404, {})
            body=(HERE / name).read_bytes()
            if self.path=='/':
                with self.server.gate:
                    features=(GOAL_UI if goal_ready() else {}) | (PROJECT_UI if ready(PROJECT_UI) else {})
                    assets=''.join(f'<script src="{url}" defer></script>' if url.endswith('.js')
                                   else f'<link rel="stylesheet" href="{url}">' for url in features)
                    body=body.replace(b'<!-- project-ui -->',assets.encode())
            return self.reply(200,body,mime)
        if self.path.startswith(('/api/git/changes?', '/api/git/diff?', '/api/git/publish?')):
            if self.headers.get_all('X-Continuum') != [self.server.nonce]:
                return self.reply(403,{'error':'请刷新本机控制台。'})
            try:
                route,_,query=self.path.partition('?')
                fields=parse_qsl(query,keep_blank_values=True,strict_parsing=True,max_num_fields=3)
                params=dict(fields)
                if len(fields)!=len(params):
                    raise ValueError()
                if route=='/api/git/publish' and set(params)=={'project'}:
                    return self.reply(200,git_publish.menu(self.server.db,params['project']))
                if route=='/api/git/publish' and set(params)=={'project','event'}:
                    return self.reply(200,git_publish.local_scope(self.server.db,params['project'],int(params['event'])))
                if route=='/api/git/diff' and set(params)=={'project','path','sha'}:
                    return self.reply(200,git_inventory.diff(self.server.db,**params))
                if route=='/api/git/changes' and set(params) in ({'project'},{'project','receipt'}):
                    receipt=int(params['receipt']) if 'receipt' in params else None
                    return self.reply(200,git_inventory.inventory(self.server.db,params['project'],receipt))
                raise ValueError()
            except (store.StoreError,git_workspace.Unavailable) as exc:
                return self.reply(409,{'error':str(exc)})
            except (ValueError,OSError,sqlite3.Error,KeyError,TypeError):
                return self.reply(400,{'error':'无法核对所选文件或版本，请重新读取。'})
        if self.path.startswith('/api/git?'):
            if self.headers.get_all('X-Continuum') != [self.server.nonce]:
                return self.reply(403,{'error':'请刷新本机控制台。'})
            try:
                fields=parse_qsl(self.path.partition('?')[2],keep_blank_values=True,
                                 strict_parsing=True,max_num_fields=1)
                if len(fields)!=1 or fields[0][0]!='project':
                    raise ValueError()
                return self.reply(200,git_workspace.describe(self.server.db,fields[0][1]))
            except (ValueError,store.StoreError,sqlite3.Error,OSError):
                return self.reply(400,{'error':'请选择已登记的本机项目。'})
        if self.path.startswith('/api/quality?'):
            if self.headers.get_all('X-Continuum') != [self.server.nonce]:
                return self.reply(403,{'error':'请刷新后重新选择版本。'})
            try:
                fields=parse_qsl(self.path.partition('?')[2],keep_blank_values=True,
                                 strict_parsing=True,max_num_fields=1)
                if len(fields)!=1 or fields[0][0]!='event' or not fields[0][1].isascii() or not fields[0][1].isdigit():
                    return self.reply(400,{'error':'请选择登记的版本。'})
                return self.reply(200,quality.run(self.server,int(fields[0][1]),write=False))
            except store.StoreError as exc:
                return self.reply(409,{'error':str(exc)})
            except (ValueError,sqlite3.Error):
                return self.reply(400,{'error':'无法核对版本，请刷新。'})
        if self.path.startswith('/api/changes?'):
            return self.changes()
        if self.path.startswith('/api/report?'):
            return self.report()
        if self.path.startswith('/api/recovery?'):
            return self.flow_detail('recovery')
        if self.path.startswith('/api/revisions?'):
            return self.flow_detail('revisions')
        if self.path != '/api/state':
            return self.reply(404, {})
        try:
            with self.server.gate:
                data,runs = snapshot(self.server.db)
                data['host_actions']=home_approvals.status(self.server)
                data['git_push']=git_recovery.timeline(data['events'],getattr(self.server,'active_push',None))
                data['goal_ready']=goal_ready()
                data['memory']=project_memory.sources(data)
                permits=set(self.server.permits)
                usage = bridge.totals(self.server.db, runs, self.server.access)
                controls = oversight.project(data,runs,usage,self.server.access)
                orchestrator.project(data,runs,permits)
                checkpoint.project(self.server,data,runs)
                scopes=[g for pid in development.grants(self.server.db,self.server.access,data)
                        if (g:=development.options(self.server,data,pid))]
                data['development_permits']=scopes
                data['templates']=template_access.project(self.server,data)
                data['delivery_ready']=delivery.ready(data)
                data['resource_advice']=resource_advice.inspect(self.server,data,runs)
                data['reconcilable_flows']=[f['id'] for f in data.get('flows',[])
                                            if live_scope(self.server,data,f)]
                data['development_permit']=next((g for g in scopes if g['project_id']==self.server.access.get('project_id')),None)
                for g in scopes:
                    g['gate']=orchestrator.preflight(self.server,data,runs,g['project_id'],g['task_id'],
                                                      orchestrator.PLANNER,scope=g,enqueue=True)
        except (sqlite3.Error, OSError, ValueError,store.StoreError):
            return self.reply(503, {'error': '数据库不可用'})
        workspace_tag=hashlib.sha256(str(self.server.db.resolve()).encode('utf-8')).hexdigest()[:24]
        self.reply(200, dict(data, workspace_tag=workspace_tag, nonce=self.server.nonce, usage=usage, jobs=runs, **controls,
                             execution=self.server.access.get('project_id'), metering=self.server.metering,
                             read_at=datetime.now(timezone.utc).isoformat()))

    def report(self):
        if self.headers.get_all('X-Continuum') != [self.server.nonce]:
            return self.reply(403,{'error':'请刷新后重新查看'})
        try:
            fields=parse_qsl(self.path.partition('?')[2],keep_blank_values=True,
                             strict_parsing=True,max_num_fields=1)
            if len(fields)!=1 or fields[0][0]!='claim' or not fields[0][1].isascii() or not fields[0][1].isdigit():
                raise ValueError()
            with jobs._transaction(self.server.db) as db:
                result=resources.preview(db,int(fields[0][1]))
            return self.reply(200,result)
        except (ValueError,OverflowError,store.StoreError,sqlite3.Error):
            return self.reply(404,{'error':'没有匹配的封存报告，或摘要已变化'})

    def flow_detail(self,kind):
        if self.headers.get_all('X-Continuum') != [self.server.nonce]:
            return self.reply(403,{'error':'服务已变化，请刷新后再试'})
        try:
            fields=parse_qsl(self.path.partition('?')[2],keep_blank_values=True,
                             strict_parsing=True,max_num_fields=1)
            if len(fields)!=1 or fields[0][0]!='flow':
                raise ValueError()
            with self.server.gate, jobs._transaction(self.server.db) as connection:
                f=orchestrator.current(connection,fields[0][1])
                if 'development' not in f or not self.server.access:
                    return self.reply(403,{'error':'没有对应的开发授权'})
                if kind=='recovery':
                    development.authorized(self.server,f,orchestrator.data_in(connection))
                    result=development.recovery(connection,f)
                elif kind=='revisions':
                    entries=revision_history.build_history(revisions.records(connection,f))
                    result=dict(entries=entries)
                else:
                    raise ValueError()
            return self.reply(200,dict(result,revision=f['revision']))
        except store.StoreError as exc:
            return self.reply(409,{'error':str(exc)})
        except (ValueError,KeyError,TypeError):
            return self.reply(400,{'error':'请核对协作标识和请求范围'})
        except (sqlite3.Error,OSError):
            return self.reply(503,{'error':'无法核对当前文件和管理库，请保留现场'})

    def changes(self):
        """Explicit, same-client preview of sealed branch output. No host calls."""
        if self.headers.get_all('X-Continuum') != [self.server.nonce]:
            return self.reply(403,{'error':'服务已变化，请刷新后再试'})
        try:
            fields=parse_qsl(self.path.partition('?')[2],keep_blank_values=True,
                             strict_parsing=True,max_num_fields=2)
            params=dict(fields)
            if len(params)!=len(fields) or set(params) not in ({'job'},{'job','base'}):
                raise ValueError()
            mode=params.get('base','original')
            if mode not in ('original','previous'):
                raise ValueError()
            baseline=None
            with jobs._transaction(self.server.db) as db:
                if mode=='previous':
                    baseline,changes=revisions.relative_changes(db,params['job'])
                else:
                    changes=development.comparisons(db,params['job'])
            # Imported from the integrated application, never from an Agent's work tree.
            from change_summary import build_change
            response={'changes':[build_change(*entry) for entry in changes]}
            if baseline:
                response['previous']=baseline
            return self.reply(200,response)
        except (store.StoreError,ValueError,KeyError,TypeError):
            return self.reply(404,{'error':'未找到这次交回的分支代码'})
        except (sqlite3.Error,ImportError,OSError):
            return self.reply(503,{'error':'暂不能读取分支差异，请核对本机服务'})

    def do_POST(self):
        self.close_connection = True
        if not self.allowed(True):
            return self.reply(403, {})
        if self.path not in ('/api/command','/api/flow','/api/run','/api/control','/api/measure','/api/reconcile',
                             '/api/setup','/api/dispatch','/api/delivery','/api/permission','/api/goal','/api/folder','/api/inventory','/api/plan','/api/quality','/api/local','/api/git/commit','/api/git/publish'):
            return self.reply(404, {})
        if self.headers.get_content_type() != 'application/json':
            return self.reply(415, {})
        try:
            size = int(self.headers.get('Content-Length', '0'))
            if not 0 < size <= (49152 if self.path in ('/api/flow','/api/git/commit') else 16384) or self.headers.get('Transfer-Encoding'):
                return self.reply(413, {})
            # An operator must see one unambiguous value for every field.
            def unique(pairs):
                result={}
                for key,value in pairs:
                    if key in result:
                        raise ValueError()
                    result[key]=value
                return result
            cmd = json.loads(self.rfile.read(size),object_pairs_hook=unique)
            if type(cmd) is not dict:
                raise ValueError()
            if self.path == '/api/git/publish':
                return self.reply(200,git_publish.command(self.server,cmd))
            if self.path == '/api/git/commit':
                return self.reply(200,git_commit.command(self.server,cmd))
            if self.path == '/api/local':
                return self.reply(200,maintenance.command(self.server,cmd))
            if self.path == '/api/quality':
                return self.reply(200,quality.run(self.server,cmd,write=True))
            if self.path == '/api/permission':
                return self.reply(200,home_approvals.control(self.server,cmd))
            if self.path == '/api/measure':
                if not self.server.access or cmd!={'scope':'round','once':True}:
                    return self.reply(403,{})
                with self.server.gate:
                    try:
                        measured=meter.refresh(self.server.db,self.server.access)
                    except (ValueError,OSError,KeyError,TypeError):
                        return self.reply(409,{'error':'核对不完整，保留旧快照。请检查原线程计数。'})
                return self.reply(200,{'checked':measured['checked']})
            if self.path == '/api/setup':
                return self.reply(200,template_access.configure(self.server,cmd))
            if self.path == '/api/goal':
                if not goal_ready():
                    return self.reply(409,{'error':'自动执行组件未完成验收。请先使用分步下达。'})
                return self.reply(200,goals.preview(self.server,cmd))
            if self.path == '/api/plan':
                return self.reply(200,plan_editor.save(self.server,cmd))
            if self.path == '/api/inventory':
                return self.reply(200,project_inventory.inventory(self.server,cmd))
            if self.path == '/api/folder':
                result=local_folder.choose(self.server,cmd,self.connection)
                if result is None:
                    return  # The browser has already closed the request.
                return self.reply(200,result)
            if self.path == '/api/dispatch':
                return self.reply(200,resource_pool.configure(self.server,cmd))
            if self.path == '/api/delivery':
                return self.reply(200,delivery.command(self.server,cmd))
            if self.path == '/api/flow':
                if not self.server.access:
                    return self.reply(403,{'error':'本机项目未授权'})
                return self.reply(200,orchestrator.command(self.server,cmd,source='本机管理台 · 协作决定'))
            if self.path == '/api/control':
                with self.server.gate:
                    if cmd.get('kind')=='job.review':
                        with jobs._transaction(self.server.db) as db:
                            orchestrator.guard(db,cmd)
                    response=oversight.record(self.server.db,cmd)
                    orchestrator.tick(self.server)
                return self.reply(200,response)
            if self.path == '/api/run':
                return self.launch(cmd)
            if self.path == '/api/reconcile':
                return self.reconcile(cmd)
            action = cmd['action']
            if action not in FIELDS or set(cmd) - FIELDS[action] - {'action','project_id','request_id'}:
                return self.reply(403, {})
            if action == 'event.record' and cmd.get('kind') != 'note':
                return self.reply(403, {})
            if any(not (type(v) is int if k == 'expected_version' else isinstance(v, str))
                   for k,v in cmd.items()):
                raise ValueError()
            if action=='task.create' and 'evidence' in cmd and not 1<=len(cmd['evidence'].strip())<=1200:
                raise store.StoreError('invalid','请保留 1 至 1200 字的完整目标。')
            if action == 'project.create':
                cmd['root']=local_folder.folder(cmd['root'])
                if (not 1<=len(cmd['name'].strip())<=80 or not 1<=len(cmd['project_id'].strip())<=80 or
                        any(char.isspace() for char in cmd['project_id'])):
                    raise store.StoreError('invalid','请核对项目名和编号，最长 80 字，编号不能含空格。')
            with self.server.gate:
                result = store.apply(self.server.db, dict(cmd, source='本机管理台'),
                                     validate=lambda db:orchestrator.guard(db,cmd))
                orchestrator.tick(self.server)
        except store.StoreError as exc:
            return self.reply({'conflict':409,'blocked':409,'not_found':404}.get(exc.code,400),
                              {'error': str(exc), 'code': exc.code,
                               **({'issue':'file'} if getattr(exc,'issue',None)=='file' else {})})
        except (TypeError, ValueError, KeyError, RecursionError, OverflowError):
            return self.reply(400, {'error':'检查字段和本机目录'})
        except (sqlite3.Error, OSError):
            return self.reply(503, {'error':'数据库不可用，请刷新核对'})
        self.reply(200, result)

    def reconcile(self, cmd):
        s = self.server
        if not s.access or set(cmd) != {'request_id'}:
            return self.reply(403,{})
        data,runs=snapshot(s.db)
        job=next((j for j in runs if j['request_id']==cmd['request_id']),None)
        if not job or job['status'] not in ('unknown','completed','failed'):
            return self.reply(409,{'error':'没有可核对的执行记录'})
        cfg=s.access
        if job['project_id']!=cfg['project_id']:
            f=orchestrator.owner(data,job['project_id'],job['task_id'])
            if not f or not live_scope(s,data,f) or not any(
                    job['task_id']==n['task_id'] and job['request_id'] in n['jobs'] for n in f['nodes'].values()):
                return self.reply(403,{'error':'此项目没有有效的协作核对授权'})
            cfg=dict(cfg,project_id=job['project_id'])
        try:
            details=bridge.terminal_metadata(cfg,job)
        except bridge.Blocked as exc:
            return self.reply(409,{'error':str(exc)})
        if job['status']=='unknown':
            # A verified terminal status releases capacity, never approves the result.
            with s.gate:
                now=next(j for j in jobs.snapshot(s.db) if j['request_id']==job['request_id'])
                if (now['status']!='unknown' or now['turn_id']!=job['turn_id']
                        or now['updated_at']!=job['updated_at']):
                    raise store.StoreError('conflict','执行状态已变更，请刷新')
                jobs.update(s.db,job['request_id'],status='completed' if details['outcome']=='completed' else 'failed',
                            progress='宿主已确认结束，未取回原结果和完整用量',
                            receipt=('finished',dict(**details,reconciled=True)))
                orchestrator.tick(s)
        else:
            prior=job['receipts'].get('finished',{})
            if any(prior.get(k)!=v for k,v in details.items()):
                return self.reply(409,{'error':'已有回执与宿主状态不一致，请保留证据并核查'})
        return self.reply(200,dict(request_id=job['request_id'],turn_id=job['turn_id'],**details))

    def launch(self, cmd):
        s = self.server
        cfg = s.access
        if not cfg or cmd['project_id']!=cfg['project_id'] or cmd['model'] not in bridge.MODELS:
            return self.reply(403, {'error':'执行范围未授权'})
        for field in ('request_id','project_id','task_id','model'):
            if store._text(cmd,field)!=cmd[field]:
                raise ValueError()
        self.reply(202,s.dispatch(cmd))


def live_scope(server,data,f):
    if 'development' not in f or f['phase'] in orchestrator.END or not server.access:
        return False
    g=development.grant(server.db,server.access,f['project_id'],data,tid=f['task_id'])
    if not g or not development.matches(data,g):
        return False
    try:
        development.authorized(server,f,data)
    except (store.StoreError,OSError):
        return False
    return True


def dispatch(s,cmd,uid=None,schema=None,env=None):
    def admit(db):
        orchestrator.check_launch(s,orchestrator.data_in(db),jobs.read(db),cmd,uid,db)
        if uid:
            resource_pool.admit(db,s,cmd)
            dispatch_queue.admit(db,uid,cmd)

    def recheck():
        with jobs._transaction(s.db) as db:
            orchestrator.check_launch(s,orchestrator.data_in(db),
                        [j for j in jobs.read(db) if j['request_id']!=cmd['request_id']],cmd,uid,db,reserved=True)

    def run():
        try:
            bridge.execute(s.db,s.access,cmd,s.gate,recheck,schema,env,server=s)
        finally:
            orchestrator.tick(s)

    with s.gate:
        job,created=jobs.reserve(s.db,cmd,admit=admit)
        if created:
            try:
                threading.Thread(target=run,daemon=True).start()
            except RuntimeError:
                jobs.update(s.db,cmd['request_id'],status='failed',progress='线程未启动，未发送')
                raise store.StoreError('blocked','执行线程没有启动')
    return job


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
        data=orchestrator.data_in(db)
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
    server = LocalServer(('127.0.0.1', port), Handler)
    server.db = Path(db)
    server.gate = threading.RLock()
    server.permits = set()
    server.standby = set()
    server.continuation_errors = {}
    server.restored = False
    server.tickets = {}
    server.goal_tickets = {}
    server.callbacks = {}
    server.dispatch = lambda cmd, uid=None, schema=None, env=None: dispatch(server,cmd,uid,schema,env)
    server.access = {}
    server.metering = False
    server.nonce = secrets.token_urlsafe()
    return server


def run_local(*, on_ready=None, isolated=False):
    """Bind before reconciliation. An isolated smoke test can never attach a host."""
    workspaces.directory(DB.parent,create=True)
    if isolated and DB.with_name('access.json').exists():
        raise ValueError('测试工作区不允许包含执行授权。')
    with make_server(DB, 0 if isolated else 18769) as server:
        # Capture uncertainty before recovery marks unsent reservations failed
        # or records that a pending host prompt lost its original channel.
        blocker=checkpoint.before_recovery(DB)
        jobs.recover(DB)
        home_approvals.recover(server)
        permit=DB.with_name('access.json')
        if not isolated and permit.is_file():
            cfg=json.loads(permit.read_text('utf8'))
            if (Path(cfg['root'])==bridge.ROOT and Path(cfg['exe']).is_file()
                    and 'limit' in cfg and (cfg['limit'] is None or
                    (type(cfg['limit']) is int and cfg['limit']>=0))):
                server.access=cfg
        checkpoint.restore(server,blocker=blocker)
        url='http://127.0.0.1:'+str(server.server_port)+'/'
        print(url, flush=True)
        if on_ready:
            on_ready(url)
        server.serve_forever()


if __name__=='__main__':
    run_local()
