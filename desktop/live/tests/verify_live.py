"""用本机管理服务及其真实 SQLite 备份复验，运行库只读。"""

import hashlib
import http.client
import json
import sqlite3
import sys
import tempfile
import threading
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path


TESTS = Path(__file__).resolve().parent
LIVE = TESTS.parent
ROOT = LIVE.parent.parent
DATABASE = ROOT / "records" / "live" / "control.db"
ADDRESS = "127.0.0.1"
LIVE_PORT = 18769

sys.dont_write_bytecode = True
sys.path.insert(0, str(LIVE))
import server
import store


def read_only(db):
    return closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True))


@contextmanager
def backup():
    with tempfile.TemporaryDirectory(prefix="continuum-accept-") as directory:
        db = Path(directory) / DATABASE.name
        with read_only(DATABASE) as src, closing(sqlite3.connect(db)) as dst:
            src.backup(dst)
        yield db


@contextmanager
def isolated_service(db):
    with server.make_server(db, port=0) as service:
        host, port = service.server_address
        if host != ADDRESS or port in (18775, 18776, LIVE_PORT) or not db.samefile(service.db):
            raise RuntimeError("验收服务未绑定到独立回环端口")
        if service.access or service.metering or hasattr(service, 'dispatch'):
            raise RuntimeError("隔离验收不允许启用执行、派发或采样")
        worker = threading.Thread(target=service.serve_forever, kwargs={"poll_interval": 0.05})
        worker.start()
        try:
            yield port
        finally:
            service.shutdown()
            worker.join()


def request(port, command=None, **headers):
    with closing(http.client.HTTPConnection(ADDRESS, port, timeout=10)) as conn:
        if command is None:
            conn.request("GET", "/api/state", headers=headers)
        else:
            if port in (18775, 18776, LIVE_PORT):
                raise RuntimeError("禁止向运行库写入")
            headers["Content-Type"] = "application/json"
            conn.request("POST", "/api/command", json.dumps(command).encode(), headers)
        response = conn.getresponse()
        return response.status, response.getheaders(), response.read()


def origin(port):
    return f"http://{ADDRESS}:{port}"


def rejected_run(port, *, nonce=None, source=None):
    """仅允许在隔离端口检查缺凭据或非同源的空请求。"""
    if port in (18775, 18776, LIVE_PORT) or (nonce and source == origin(port)):
        raise RuntimeError("禁止向运行服务或以完整同源凭据请求执行")
    headers = {"Content-Type": "application/json"}
    if source:
        headers["Origin"] = source
    if nonce:
        headers["X-Continuum"] = nonce
    with closing(http.client.HTTPConnection(ADDRESS, port, timeout=10)) as conn:
        conn.request("POST", "/api/run", headers=headers)
        response = conn.getresponse()
        response.read()
        return response.status


def concurrent_requests(port, command=None, **headers):
    count = 4
    ready = threading.Barrier(count, timeout=10)

    def submit():
        ready.wait()
        return request(port, command, **headers)

    with ThreadPoolExecutor(max_workers=count) as pool:
        responses = [pool.submit(submit) for _ in range(count)]
        return [r.result() for r in responses]


class LiveAcceptance(unittest.TestCase):
    def test_oversight(self):
        state=self.state(request(LIVE_PORT))
        self.assertFalse(state['metering'])
        usage=state['usage']
        if usage:
            for key in ('used','input','output','cached'):
                if usage.get(key) is not None:
                    self.assertEqual(usage[key],sum(row[key] for row in state['allocations']))
            for source in usage['rows']:
                if source['id'] and source.get('used') is not None:
                    self.assertEqual(source['used'],sum(r['used'] for r in state['allocations']
                                                       if r['id']==source['id']))
        for j in state['jobs']:
            if j['status']=='completed' and not j['review']:
                self.assertIn(j['stage'],('pending','blocked'))
            if j['stage']=='blocked':
                self.assertTrue(j['finding'] or j['review'] or not j['result'])
            if j['status']=='completed' and not j['result']:
                self.assertNotEqual(j['stage'],'accepted')
            if j['receipts'].get('thread'):
                flow=next((f for f in state['flows'] if f['id']==j.get('flow_id')),None)
                proof=j['receipts']['sandbox']
                if flow and flow.get('development') and j.get('node') in flow['branches']:
                    self.assertIn(j['request_id'],flow['nodes'][j['node']]['jobs'])
                    self.assertEqual(j['receipts']['thread']['sandbox'],'workspaceWrite')
                    team=flow.get('team')
                    if team:
                        role=next(r for r in team['rows'] if r['key']==j['node'])
                        self.assertEqual(j['model'],role['model'])
                        self.assertIn(j['model'],('gpt-6.2-sol','gpt-6.3-astra'))
                        if not team.get('decision'):
                            self.assertEqual(j['model'],'gpt-6.2-sol')
                        sources=team['handoffs'].get(j['request_id'],{}).get('files',[])
                        self.assertEqual({r['branch'] for r in sources},set(role['depends']))
                        self.assertEqual(proof['inputs_readonly'],[r['sha256'] for r in sources])
                    else:
                        self.assertEqual(j['model'],'gpt-6.2-sol')
                    self.assertEqual(proof['workspace'],j['request_id'])
                    self.assertFalse(proof['network'])
                    self.assertTrue(proof['main_denied'] and proof['peer_denied'] and proof['own_write'])
                else:
                    self.assertTrue(proof['write_denied'])
                    self.assertEqual(j['receipts']['thread']['sandbox'],'readOnly')
                self.assertEqual(j['receipts']['thread']['model'],j['model'])
                self.assertEqual(j['receipts']['thread']['reviewer'],'user')
                self.assertEqual(j['receipts']['thread']['login'],'chatgpt')
        by_request={j['request_id']:j for j in state['jobs']}
        for item in state['overlaps']:
            first,second=[by_request[item[k]] for k in ('first','second')]
            self.assertNotEqual(first['turn_id'],second['turn_id'])
            self.assertNotEqual(first['thread_id'],second['thread_id'])
            self.assertGreater(item['host_s'],0)
            self.assertGreater(item['observed_s'],0)
            start=max(datetime.fromisoformat(j['receipts']['started']['at']) for j in (first,second))
            end=min(datetime.fromisoformat(j['receipts']['finished']['at']) for j in (first,second))
            self.assertAlmostEqual((end-start).total_seconds(),item['observed_s'])
        if state['budget']['unlimited']:
            self.assertIsNone(state['budget']['turn'])
            self.assertEqual(state['budget']['held'],0)
            self.assertEqual(state['budget']['buffer'],0)
        for t in state['tasks']:
            runs=[j for j in state['jobs'] if (j['project_id'],j['task_id'])==(t['project_id'],t['id'])]
            if runs and t['stage']=='completed':
                self.assertEqual(runs[-1]['review']['evidence']['verdict'],'accepted')
            if not state['budget']['unlimited'] and (
                    state['budget']['available'] is None or state['budget']['available']<state['budget']['turn']):
                self.assertTrue(all(t['gates'].values()))
        with read_only(DATABASE) as conn:
            indexes={row[1] for row in conn.execute('PRAGMA index_list(jobs)') if row[2] and row[4]}
            self.assertNotIn('jobs_single_inflight',indexes)
            self.assertIn('jobs_task_inflight',indexes)
            self.assertEqual([r[2] for r in conn.execute('PRAGMA index_info(jobs_task_inflight)')],
                             ['project_id','task_id'])
            sql=conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name='jobs_task_inflight'").fetchone()[0]
            self.assertIn("WHERE status IN ('queued', 'starting', 'running', 'unknown')",sql)
            self.assertEqual(conn.execute('PRAGMA integrity_check').fetchone(),('ok',))
            self.assertEqual(conn.execute('PRAGMA foreign_key_check').fetchall(),[])

    def jobs(self, state):
        jobs = state["jobs"]
        self.assertIsInstance(jobs, list)
        self.assertEqual(len(jobs), len({job["request_id"] for job in jobs}))
        tasks = {(t["project_id"], t["id"]): t for t in state["tasks"]}
        usage = state["usage"]
        rows = {r["id"]: r for r in usage["rows"]} if usage else {}
        occupied = {"queued", "starting", "running", "unknown"}
        live = [(j["project_id"],j["task_id"]) for j in jobs if j["status"] in occupied]
        self.assertLessEqual(len(live), state["budget"]["parallel"])
        self.assertEqual(len(set(live)),len(live))
        for job in jobs:
            self.assertFalse({"instruction", "prompt"}.intersection(job))
            self.assertIn(job["status"], occupied | {"completed", "failed"})
            task = tasks[job["project_id"], job["task_id"]]
            self.assertLessEqual(job["expected_version"], task["version"])
            for key in ("created_at", "updated_at"):
                self.assertIsNotNone(datetime.fromisoformat(job[key]).utcoffset())
            if job["status"] in ("running", "completed"):
                self.assertTrue(job["thread_id"] and job["turn_id"])
            counts = job["input_tokens"], job["output_tokens"], job["cached"]
            for value in counts:
                if value is not None:
                    self.assertIs(type(value), int)
                    self.assertGreaterEqual(value, 0)
            if None in counts:
                self.assertIsNone(job["used"])
            else:
                # 服务已从宿主输入中扣除缓存。
                self.assertEqual(job["used"], job["input_tokens"] + job["output_tokens"])
                if usage and (job['status']=='unknown' or job['receipts'].get('finished',{}).get('reconciled')):
                    if job['thread_id']:
                        self.assertIsNone(rows[job['thread_id']]['used'])
                elif usage:
                    row = rows[job["thread_id"]]
                    self.assertEqual(counts, (row["input"], row["output"], row["cached"]))
                    self.assertEqual(job["used"], row["used"])

    def usage(self, usage):
        if usage is None:
            return
        self.assertIsNotNone(datetime.fromisoformat(usage["checked"]).utcoffset())
        rows = usage["rows"]
        self.assertIsInstance(rows, list)
        ids = [row["id"] for row in rows if row["id"]]
        self.assertEqual(len(ids), len(set(ids)))
        for row in [*rows, usage]:
            for key in ("input", "output", "cached", "used"):
                if row.get(key) is not None:
                    self.assertIs(type(row[key]), int)
                    self.assertGreaterEqual(row[key], 0)
            if row.get("input") is None or row.get("output") is None:
                self.assertIsNone(row.get("used"))
            else:
                self.assertEqual(row["used"], row["input"] + row["output"])
        for key in ("input", "output", "cached", "used"):
            if rows and all(r.get(key) is not None for r in rows):
                self.assertEqual(usage[key], sum(r[key] for r in rows))
            else:
                self.assertIsNone(usage[key])

    def state(self, response):
        status, headers, data = response
        self.assertEqual(status, 200)
        self.assertIn(("Cache-Control", "no-store"), headers)
        self.assertFalse(any(k.lower() == "access-control-allow-origin" for k, _ in headers))
        state = json.loads(data)
        self.assertTrue(state["nonce"])
        return state

    def test_live_reads(self):
        for response in concurrent_requests(LIVE_PORT):
            state = self.state(response)
            self.jobs(state)
            self.usage(state["usage"])
            project = next(p for p in state["projects"] if Path(p["root"]) == ROOT)
            tasks = [t for t in state["tasks"] if t["project_id"] == project["id"]]
            self.assertTrue(any(t["assignments"] for t in tasks))
            for task in tasks:
                events = [e for e in state["events"] if e["project_id"] == project["id"]
                          and e["task_id"] == task["id"] and e["version"] is not None]
                latest = {e["assignment_id"]: e for e in events}
                for key in ("version", "status"):
                    self.assertEqual(latest[None][key], task[key])
                    for assignment in task["assignments"]:
                        self.assertEqual(latest[assignment["id"]][key], assignment[key])

    def test_backup(self):
        with backup() as db:
            digest = hashlib.sha256(db.read_bytes()).hexdigest()
            observed = datetime.now(timezone.utc).isoformat()
            before = store.snapshot(db)
            project = next(p for p in before["projects"] if Path(p["root"]) == ROOT)
            command = {
                "action": "event.record",
                "project_id": project["id"],
                "kind": "note",
                "request_id": str(uuid.uuid4()),
                "evidence": f"{observed} 验收读取 SQLite 隔离备份，SHA-256 {digest}",
            }
            with isolated_service(db) as port:
                state = self.state(request(port))
                nonce = state["nonce"]
                self.assertIsNone(state["execution"])
                self.assertIs(state["metering"], False)
                self.assertIsNone(state["usage"], "验收库无计量文件时应返回未知")
                jobs = state["jobs"]
                self.assertIsNone(state["budget"]["available"])
                self.assertFalse(state["budget"]["fresh"])
                counted = {j["request_id"]:j for j in jobs if j["turn_id"] or j["status"]!="failed"}
                rows = state["allocations"]
                self.assertEqual(len(rows),len(counted))
                self.assertEqual({r["request_id"] for r in rows},set(counted))
                for row in rows:
                    job=counted[row["request_id"]]
                    self.assertEqual(row["origin"],"host")
                    self.assertEqual((row["project_id"],row["task_id"]),(job["project_id"],job["task_id"]))
                    partial=job["status"]=="unknown" or job["receipts"].get("finished",{}).get("reconciled")
                    for key in ["input","output","used","cached"]:
                        source=key+"_tokens" if key in ("input","output") else key
                        self.assertEqual(row[key],None if partial else job[source])
                        if partial:
                            self.assertEqual(row["partial"][key],job[source])
                self.assertEqual(rejected_run(port, source=origin(port)), 403)
                self.assertEqual(rejected_run(port, nonce=nonce), 403)
                self.assertEqual(rejected_run(port, nonce=nonce, source=origin(LIVE_PORT)), 403)
                self.assertTrue(self.state(request(port))["jobs"] == jobs, "拒绝后执行记录变化")
                self.assertEqual(request(port, Origin=origin(LIVE_PORT))[0], 403)
                auth = {"Origin": origin(port), "X-Continuum": nonce}
                for headers in (
                    {"Origin": origin(port)},
                    {"X-Continuum": nonce},
                    dict(auth, Origin=origin(LIVE_PORT)),
                ):
                    self.assertEqual(request(port, command, **headers)[0], 403)
                attributed = dict(command, source=Path(__file__).name)
                self.assertEqual(request(port, attributed, **auth)[0], 404)
                issued = next(e for e in before["events"] if e["project_id"] == project["id"]
                              and e["kind"] == "assignment.create")
                dispatch = {"action": issued["kind"], "project_id": project["id"],
                            "task_id": issued["task_id"], "assignment_id": issued["assignment_id"]}
                self.assertEqual(request(port, dispatch, **auth)[0], 404)
                self.assertTrue(store.snapshot(db) == before, "权限拒绝后库快照变化")

                previous = next(e for e in before["events"] if e["project_id"] == project["id"]
                                and e["kind"] == "task.transition")
                stale = {"action": previous["kind"], "project_id": project["id"],
                         "task_id": previous["task_id"], "status": previous["status"],
                         "expected_version": previous["version"] - 1}
                self.assertEqual(request(port, stale, **auth)[0], 404)
                with self.assertRaises(store.StoreError) as refusal:
                    store.apply(db, dict(stale, source=Path(__file__).name))
                self.assertEqual(refusal.exception.code, "conflict")
                self.assertTrue(store.snapshot(db) == before, "旧版本写入改变了库快照")

                # A same-origin browser cannot write tasks. Exercise idempotency
                # at the ledger boundary now used by the original conversation.
                for status, _, data in concurrent_requests(port, command, **auth):
                    self.assertEqual(status, 404)
                self.assertEqual(store.snapshot(db), before)
                with ThreadPoolExecutor(max_workers=4) as pool:
                    responses = list(pool.map(lambda _: store.apply(db, attributed), range(4)))
                self.assertTrue(all(v == responses[0] for v in responses), "并发回执不一致")
                after = store.snapshot(db)
                self.assertEqual(len(after["events"]), len(before["events"]) + 1)
                event = after["events"][-1]
                self.assertEqual(event["evidence"], command["evidence"])
                self.assertEqual(event["request_id"], command["request_id"])
                self.assertTrue(event == responses[0]["event"], "回执与落库不一致")

            with isolated_service(db) as port:
                state = self.state(request(port))
                self.assertTrue(state["nonce"] != nonce, "重启未轮换 nonce")
                # The backup contains trash, while the viewer keeps it separate.
                hidden = {p["id"] for p in after["projects"] if p["status"]=="trashed"}
                self.assertEqual({p["id"] for p in state["trash"]}, hidden)
                for key in ("projects","tasks","events"):
                    field = "id" if key=="projects" else "project_id"
                    visible = [row for row in after[key] if row[field] not in hidden]
                    self.assertEqual(len(state[key]),len(visible))
                    for actual, saved in zip(state[key], visible):
                        self.assertEqual({field:actual[field] for field in saved},saved)
                        if key=="events":
                            self.assertEqual(actual,saved)
                self.assertEqual(store.snapshot(db), after)
                self.assertTrue(state["jobs"] == jobs, "重启回读的执行记录不一致")
                headers = {"Origin": origin(port), "X-Continuum": nonce}
                self.assertEqual(request(port, command, **headers)[0], 403)
                headers["X-Continuum"] = state["nonce"]
                self.assertEqual(request(port, command, **headers)[0], 404)
                self.assertTrue(event == store.apply(db, attributed)["event"], "重启重放回执不一致")
                conflict = dict(attributed, evidence=f"验收备份重启，事件数 {len(after['events'])}")
                with self.assertRaises(store.StoreError) as refusal:
                    store.apply(db, conflict)
                self.assertEqual(refusal.exception.code, "conflict")
                self.assertTrue(store.snapshot(db) == after, "重启重放或冲突后库快照变化")
            with read_only(db) as conn:
                count = conn.execute("SELECT count(*) FROM events WHERE request_id = ?",
                                     (command["request_id"],)).fetchone()[0]
                self.assertEqual(count, 1)
                self.assertEqual(conn.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
                self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
