"""Persistent ordering of workflow requests. Waiting here never starts a Codex thread."""
import json
import jobs
import store
from oversight import ACTIVE, requests, require


END = {'accepted','stopped'}


def workflows(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='workflows'").fetchone():
        return []
    return [json.loads(r[0]) for r in db.execute("SELECT document FROM workflows ORDER BY rowid")]


def data_in(db):
    return dict(store.read(db),flows=workflows(db),queue=read(db))


def busy(db):
    """Shared idle boundary for backup and shutdown. Never fetch job bodies."""
    if jobs._has_jobs(db) and any(r[0] in ACTIVE for r in db.execute('SELECT status FROM jobs')):
        return True
    return (bool(read(db, waiting=True)) or any(f['phase'] not in END for f in workflows(db))
            or any(not r['reply'] for r in requests(store.read_events(db))))


def members(f):
    return {f['task_id'],*(n['task_id'] for n in f['nodes'].values())}


def owner(data,pid,tid):
    return next((f for f in reversed(data.get('flows',[])) if f['project_id']==pid
                 and tid in members(f) and f['phase'] not in END),None)


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS dispatch_queue(
        seq INTEGER PRIMARY KEY, workflow TEXT NOT NULL REFERENCES workflows(id),
        request_id TEXT NOT NULL UNIQUE, project_id TEXT NOT NULL, task_id TEXT NOT NULL,
        node TEXT NOT NULL, model TEXT NOT NULL, state TEXT NOT NULL
            CHECK(state IN ('waiting','admitted','withdrawn')),
        reason TEXT NOT NULL, queued_at TEXT NOT NULL, updated_at TEXT NOT NULL, admitted_at TEXT,
        FOREIGN KEY(project_id,task_id) REFERENCES tasks(project_id,id))""")
    db.execute("""CREATE TABLE IF NOT EXISTS dispatch_history(
        id INTEGER PRIMARY KEY, seq INTEGER NOT NULL REFERENCES dispatch_queue(seq),
        at TEXT NOT NULL, state TEXT NOT NULL, reason TEXT NOT NULL)""")


def read(db,*,waiting=False):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='dispatch_queue'").fetchone():
        return []
    where=" WHERE state='waiting'" if waiting else ''
    return [dict(row) for row in db.execute('SELECT * FROM dispatch_queue'+where+' ORDER BY seq')]


def log(db,seq,at,state,reason):
    db.execute('INSERT INTO dispatch_history(seq,at,state,reason) VALUES(?,?,?,?)',
               (seq,at,state,reason))


def enqueue(db,flow,key):
    n=flow['nodes'][key]
    rid=n['jobs'][-1]
    prior=db.execute('SELECT * FROM dispatch_queue WHERE request_id=?',(rid,)).fetchone()
    if prior:
        require(prior['state']=='waiting' and prior['workflow']==flow['id'] and
                prior['node']==key and prior['task_id']==n['task_id'],'调度凭据不匹配，禁止重派')
        return
    at=jobs._now()
    seq=db.execute("""INSERT INTO dispatch_queue
        (seq,workflow,request_id,project_id,task_id,node,model,state,reason,queued_at,updated_at)
        VALUES (?,?,?,?,?,?,?,'waiting','',?,?)""",
        (store.next_record_id(db,'dispatch_queue'),flow['id'],rid,flow['project_id'],n['task_id'],key,n['model'],at,at)).lastrowid
    log(db,seq,at,'waiting','')


def transition(db,row,state,reason=''):
    if (row['state'],row['reason'])==(state,reason):
        return
    at=jobs._now()
    changed=db.execute("""UPDATE dispatch_queue SET state=?,reason=?,updated_at=?,admitted_at=?
        WHERE seq=? AND state='waiting'""",(state,reason,at,at if state=='admitted' else None,row['seq']))
    require(changed.rowcount==1,'队列已变化，禁止重复派发','conflict')
    log(db,row['seq'],at,state,reason)


def admit(db,uid,command):
    """Run inside the exact transaction that reserves the execution slot."""
    entry=db.execute('SELECT * FROM dispatch_queue WHERE request_id=?',(command['request_id'],)).fetchone()
    require(entry and entry['workflow']==uid and entry['state']=='waiting' and
            all(entry[k]==command[k] for k in ('project_id','task_id','model')),'没有匹配的待派发请求')
    transition(db,entry,'admitted')


def retire(db,f):
    for row in db.execute("SELECT * FROM dispatch_queue WHERE workflow=? AND state='waiting'",(f['id'],)).fetchall():
        if f['phase'] in ('blocked','stopped','accepted'):
            transition(db,row,'withdrawn',f['reason'] or '步骤结束')
        elif f['paused']:
            transition(db,row,'waiting','协作已暂停新派发')


def journal(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='dispatch_history'").fetchone():
        return []
    return [dict(r) for r in db.execute('SELECT * FROM dispatch_history ORDER BY id')]
