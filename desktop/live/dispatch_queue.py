"""Read historical workflow queues and protect backup and shutdown boundaries."""
import json
import jobs
import native_team
import store
from oversight import ACTIVE, pending_files, requests

END = {'accepted','stopped'}


def workflows(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='workflows'").fetchone():
        return []
    return [json.loads(r[0]) for r in db.execute("SELECT document FROM workflows ORDER BY rowid")]


def data_in(db):
    return dict(store.read(db),flows=workflows(db),queue=read(db))


def busy(db, *, switching=False):
    """Shared idle boundary for update, backup and shutdown. Never fetch job bodies."""
    if db.execute("SELECT 1 FROM assignments WHERE status IN ('issued','active','returned') LIMIT 1").fetchone():
        return True
    if jobs._has_jobs(db) and any(r[0] in ACTIVE for r in db.execute('SELECT status FROM jobs')):
        return True
    if read(db, waiting=True) or any(f['phase'] not in END for f in workflows(db)):
        return True
    events = store.read_events(db)
    return (native_team.unsettled(events) or any(not r['reply'] for r in requests(events))
            or (switching and pending_files(db, events)))


def members(f):
    return {f['task_id'],*(n['task_id'] for n in f['nodes'].values())}


def read(db,*,waiting=False):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='dispatch_queue'").fetchone():
        return []
    where=" WHERE state='waiting'" if waiting else ''
    return [dict(row) for row in db.execute('SELECT * FROM dispatch_queue'+where+' ORDER BY seq')]


def journal(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='dispatch_history'").fetchone():
        return []
    return [dict(r) for r in db.execute('SELECT * FROM dispatch_history ORDER BY id')]
