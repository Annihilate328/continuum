"""Create-only report publication shared by authorized local workflows.

Claims live in the management database, so independent publishers serialize on a
canonical destination even when their source trees are unrelated. A dropped process
leaves a visible claim. Explicit recovery uses the same workflow and payload digest.
"""
import os
from pathlib import Path

import development
import jobs
import store
import workspaces as ws
from oversight import require

FILES=('receipts.json','execution.md','audit.md','schedule.json','priority.md')
REPORTS=('execution.md','audit.md','priority.md')


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS publications(
        id INTEGER PRIMARY KEY, workflow TEXT NOT NULL REFERENCES workflows(id),
        project_id TEXT NOT NULL, task_id TEXT NOT NULL, destination TEXT NOT NULL,
        path_key TEXT NOT NULL, digest TEXT NOT NULL, claimed_at TEXT NOT NULL,
        state TEXT NOT NULL CHECK(state IN ('held','published','blocked')),
        owner INTEGER REFERENCES publications(id), reason TEXT NOT NULL, finished_at TEXT)""")
    db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS exclusive_destination
                  ON publications(path_key) WHERE state='held'""")
    db.execute("""CREATE TABLE IF NOT EXISTS publication_evidence(
        claim_id INTEGER PRIMARY KEY REFERENCES publications(id),body BLOB NOT NULL)""")


def seal(db,claim_id,body):
    """Only retain the exact human-readable outputs, never a path supplied by a page."""
    row=store._require(db,'publications',id=claim_id)
    require(row['state']=='published' and Path(row['destination']).name in REPORTS and
            row['digest']==ws.digest(body) and len(body)<=ws.MAX_BYTES,'仅封存已核对的报告原文')
    db.execute('INSERT OR IGNORE INTO publication_evidence VALUES (?,?)',(claim_id,body))
    require(preview(db,claim_id)['text']==body.decode('utf8'),'报告封存回读失败')


def preview(db,claim_id):
    row=store._require(db,'publications',id=claim_id)
    require(row['state']=='published' and Path(row['destination']).name in REPORTS,
            '没有对应的已发布报告')
    raw=store._require(db,'publication_evidence',claim_id=claim_id)['body']
    require(ws.digest(raw)==row['digest'],'封存摘要不符')
    return dict(id=claim_id,name=Path(row['destination']).name,digest=row['digest'],text=raw.decode('utf8'))


def records(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='publications'").fetchone():
        return []
    sealed=set()
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='publication_evidence'").fetchone():
        sealed={r[0] for r in db.execute('SELECT claim_id FROM publication_evidence')}
    return [dict(r,sealed=r['id'] in sealed) for r in db.execute("""SELECT id,workflow,project_id,task_id,destination,digest,
             claimed_at,state,owner,reason,finished_at FROM publications ORDER BY id""")]


def target(db,server,workflow,receiver,name):
    """No client paths. Each project must have an accepted development flow and live local grant."""
    import orchestrator
    require(name in FILES,'无此报告的写入范围')
    source=orchestrator.current(db,workflow)
    endpoint=orchestrator.current(db,receiver)
    data=orchestrator.data_in(db)
    for f in (source,endpoint):
        development.authorized(server,f,data)
        pid,tid=f['project_id'],f['task_id']
        p=store._require(db,'projects',id=pid)
        task=store._require(db,'tasks',project_id=pid,id=tid)
        require(f['phase']=='accepted' and f['development']['integration']['verified']
                and p['status']=='active' and task['status']=='running'
                and Path(p['root'])==ws.root_of(f),'报告仅限已集成、尚未结案且未暂停的授权任务')
    root=ws.root_of(endpoint)
    require(root!=ws.ROOT and (name=='execution.md' or
             (name in ('audit.md','priority.md') and workflow==receiver) or
             (name in ('receipts.json','schedule.json') and ws.root_of(source)==ws.ROOT)),'报告用途或归属不匹配')
    folder=ws.directory(root/'evidence',root=root)
    if name in ('schedule.json','priority.md'):
        ws.base(receiver)  # validate the server-generated workflow identifier
        folder=ws.directory(folder/receiver,root=root)
    dest=folder/name
    return source,dest


def claim(server,workflow,receiver,name,body):
    require(type(body) is bytes and 0<len(body)<=ws.MAX_BYTES and b'\0' not in body,
            '报告必须是非空的小型文本')
    body.decode('utf8')
    with jobs._transaction(server.db,write=True) as db:
        install(db)
        f,path=target(db,server,workflow,receiver,name)
        key=os.path.normcase(str(path))
        owner=db.execute("SELECT id FROM publications WHERE path_key=? AND state='held'",(key,)).fetchone()
        reason='另一任务持有该目标，未写入' if owner else (
               '目标已经存在，禁止覆盖' if os.path.lexists(path) else '')
        now=jobs._now()
        cur=db.execute("""INSERT INTO publications(id,workflow,project_id,task_id,destination,path_key,
                digest,claimed_at,state,owner,reason,finished_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                (store.next_record_id(db,'publications'),workflow,f['project_id'],f['task_id'],str(path),key,ws.digest(body),now,
                 'blocked' if reason else 'held',owner[0] if owner else None,reason,now if reason else None))
        return dict(db.execute('SELECT * FROM publications WHERE id=?',(cur.lastrowid,)).fetchone())


def publish(server,claim_id,workflow,receiver,name,body):
    """Flush a private file, then move without replacement on the validated Windows volume."""
    require(os.name=='nt','发布需要 Windows 同卷的防覆盖重命名')
    with jobs._transaction(server.db,write=True) as db:
        row=store._require(db,'publications',id=claim_id)
        f,path=target(db,server,workflow,receiver,name)
        require(row['state']=='held' and row['workflow']==f['id'] and
                row['destination']==str(path) and row['digest']==ws.digest(body),'未获得此版本的写入权')
        staged=path.with_name('publish-'+str(claim_id)+'-'+row['digest']+'.tmp')
        if os.path.lexists(path):
            require(not os.path.lexists(staged) and ws.digest(ws.read(path))==row['digest'],
                    '占用期间出现其他写入，保留现场','conflict')
        else:
            if not os.path.lexists(staged):
                with staged.open('xb') as out:
                    out.write(body)
                    out.flush()
                    os.fsync(out.fileno())
            require(ws.digest(ws.read(staged))==row['digest'],'暂存件已变化，保留现场','conflict')
            staged.rename(path)
        require(ws.digest(ws.read(path))==row['digest'],'报告回读与申请摘要不一致','conflict')
        db.execute("UPDATE publications SET state='published',finished_at=? WHERE id=? AND state='held'",
                   (jobs._now(),claim_id))
        if name in REPORTS:
            seal(db,claim_id,body)
        return path
