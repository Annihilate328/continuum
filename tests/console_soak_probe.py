"""Disposable, offline console observation probe. Importing starts nothing."""
from contextlib import contextmanager
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import urllib.request

_LIVE = Path(__file__).resolve().parents[1] / "desktop" / "live"
_LIMIT = 2_000_000


def _request(port):
    # Explicitly bypass environment proxies and never follow a remote URL.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    with opener.open(f"http://127.0.0.1:{port}/api/observe?operations=1", timeout=5) as response:
        if response.status != 200:
            raise ValueError("status")
        body = response.read(_LIMIT + 1)
    if len(body) > _LIMIT:
        raise ValueError("size")
    return body


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _validate(view, *, ledger, workspace, nonce, ident):
    """Validate the synthetic fixture; never return payload text or identifiers."""
    issues = set()
    counts = dict(projects=0, agents=0, transfers=0, tokens=0, alerts=0)
    try:
        if (view.get("workspace") != workspace or view.get("nonce") != nonce
                or view.get("ledger") != str(ledger) or view.get("demo") is not True
                or view.get("readonly") is not True or view.get("canControl") is not False):
            issues.add("identity")
        projects = view["projects"]
        counts["projects"] = len(projects)
        expected = {
            "DEMO-P-1": ("产品文档中心", "执行", "auto", 634, "executing", [18000, 3100, 7200]),
            "DEMO-P-2": ("数据质量巡检", "完成", "ask", 712, "completed", [12500, 2400, 4100]),
            "DEMO-P-3": ("桌面客户端", "诊断", "notice", 781, "approval", [6400, 800, 1200]),
        }
        seen = set()
        all_threads = set()
        all_owners = set()
        for project in projects:
            pid = project["id"]
            if pid not in expected or pid in seen:
                issues.add("projects")
                continue
            seen.add(pid)
            name, label, mode, used, status, usage = expected[pid]
            if project["name"] != name or project.get("linked") or project.get("unavailable"):
                issues.add("projects")
            if project.get("contextPolicy") != dict(mode=mode, warn=75, at=80):
                issues.add("reading")
            ops = project["ops"]
            if len(ops) != 1 or ops[0]["id"] != "DEMO-T-" + pid[-1]:
                issues.add("scope")
                continue
            op = ops[0]
            owner = ident(name + ":lead:" + ("2" if pid == "DEMO-P-1" else "0"))
            if op.get("owner") != owner or owner in all_owners:
                issues.add("owner")
            all_owners.add(owner)
            if op.get("status") != status:
                issues.add("status")
            reading = op["monitoring"]["lastReading"]
            if (reading.get("used"), reading.get("window"), reading.get("threshold"),
                reading.get("owner")) != (used, 1000, 80, owner):
                issues.add("reading")
            agents = op["agents"]
            counts["agents"] += sum(a.get("role") != "turn" for a in agents)
            roles = [(a.get("role"), a.get("status")) for a in agents]
            expected_roles = {
                "DEMO-P-1": [("work", "accepted"), ("test", "rejected"), ("test", "active"), ("turn", "running")],
                "DEMO-P-2": [("research", "accepted"), ("review", "accepted"), ("turn", "completed")],
                "DEMO-P-3": [("diagnosis", "accepted"), ("turn", "failed")],
            }[pid]
            if roles != expected_roles:
                issues.add("agents")
            tags = {"DEMO-P-1": ["work", "first-test", "retest"],
                    "DEMO-P-2": ["research", "review"],
                    "DEMO-P-3": ["diagnosis"]}[pid]
            for index, a in enumerate(agents):
                thread = a.get("thread")
                if a.get("role") == "turn":
                    expected_thread = ident("job-thread:" + str(int(pid[-1])-1))
                elif index < len(tags):
                    expected_thread = ident(name + ":worker:" + tags[index])
                    if a.get("id") != ident(name + ":a:" + tags[index]):
                        issues.add("agents")
                else:
                    expected_thread = None
                if thread != expected_thread:
                    issues.add("agents")
                if not thread or thread in all_threads:
                    issues.add("agents")
                all_threads.add(thread)
            transfers = op["transfers"]
            counts["transfers"] += sum(t.get("stage") == "accepted" for t in transfers)
            if pid == "DEMO-P-1":
                targets = [ident(name + ":lead:" + str(i)) for i in (0, 1, 2)]
                if ([(t.get("stage"), t.get("source"), t.get("remaining"), t.get("percent"),
                      t.get("task")) for t in transfers] !=
                    [(stage, targets[i], 2-i, pct, op["id"])
                     for i, pct in enumerate((82.7, 86.3)) for stage in ("frozen", "accepted")]
                    or [t.get("target") for t in transfers] != [None, targets[1], None, targets[2]]):
                    issues.add("transfer")
            elif transfers:
                issues.add("transfer")
            rows = op["usage"]
            if len(rows) != 1:
                issues.add("tokens")
            else:
                row = rows[0]
                total = row.get("total")
                if ([row.get(k) for k in ("input", "output", "cached")] != usage
                        or total != usage[0] + usage[1] or not row.get("hasTurn")
                        or row.get("id") != ident("job:" + str(int(pid[-1])-1))
                        or row.get("model") != ("gpt-6.3-astra" if pid == "DEMO-P-1" else "gpt-6.2-sol")
                        or row.get("thread") != next((a.get("thread") for a in agents if a.get("role") == "turn"), None)):
                    issues.add("tokens")
                if type(total) is int and total >= 0:
                    counts["tokens"] += total
            alerts = op["alerts"]
            counts["alerts"] += len(alerts)
            if [a.get("kind") for a in alerts] != (["execution", "approval", "blocked", "review"] if pid == "DEMO-P-3" else []):
                issues.add("alerts")
        if seen != set(expected) or len(projects) != 3 or view.get("trash"):
            issues.add("projects")
    except (KeyError, TypeError, ValueError, AttributeError, IndexError):
        issues.add("shape")
    return counts, sorted(issues)


@contextmanager
def probe():
    """Yield sample() for an isolated synthetic server; each call performs a GET."""
    live = _LIVE.resolve()
    added = str(live) not in sys.path
    if added:
        sys.path.insert(0, str(live))
    try:
        import server
        import maintenance
        if Path(server.__file__).resolve().parent != live or Path(maintenance.__file__).resolve().parent != live:
            raise RuntimeError("unexpected console modules")
        spec = importlib.util.spec_from_file_location("_continuum_soak_demo", live / "tests" / "ops_demo.py")
        demo = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(demo)
        with tempfile.TemporaryDirectory(prefix="continuum-soak-") as tmp:
            root = Path(tmp).resolve()
            (root / ".desktop-probe").write_text(str(root), encoding="utf8")
            (root / ".continuum-demo").write_text(str(root), encoding="utf8")
            ledger = demo.build(root / "records/live/control.db", root)
            with server.make_server(ledger, 0) as service:
                if service.server_port == 18769 or service.server_address[0] != "127.0.0.1":
                    raise RuntimeError("unexpected bind")
                service.review_only = True
                thread = threading.Thread(target=service.serve_forever, daemon=True)
                thread.start()
                try:
                    workspace = maintenance.identity()["workspace"]
                    def sample():
                        start = time.perf_counter_ns()
                        size = 0
                        counts = dict(projects=0, agents=0, transfers=0, tokens=0, alerts=0)
                        try:
                            body = _request(service.server_port)
                            size = len(body)
                            view = json.loads(body)
                            counts, issues = _validate(view, ledger=ledger, workspace=workspace,
                                                       nonce=service.nonce, ident=demo.ident)
                        except Exception:
                            # A failed observation is local to this call. No raw errors escape.
                            issues = ["request"]
                        return dict(ok=not issues, latency_us=(time.perf_counter_ns()-start)//1000,
                                    bytes=size, **counts, issues=issues)
                    yield sample
                finally:
                    service.shutdown()
                    thread.join()
    finally:
        if added:
            sys.path.remove(str(live))
