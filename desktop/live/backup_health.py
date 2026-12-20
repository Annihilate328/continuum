"""Compare a verified backup with the job ledger. The browser receives only counts."""
from contextlib import closing
import hashlib
import json
import sqlite3

import backup_delta
import maintenance as local
import oversight


def digest(value):
    raw=json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=True).encode()
    return hashlib.sha256(raw).hexdigest()


def ledger(db):
    # Do not use prompts, progress, results, tool arguments, or session text.
    db.execute('PRAGMA query_only=ON')
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='jobs'").fetchone():
        return {},0
    rows=db.execute("""SELECT request_id,project_id,task_id,model,status,thread_id,turn_id,
        used,cached,input_tokens,output_tokens,created_at,updated_at FROM jobs ORDER BY request_id""")
    entries={}
    unresolved=0
    for row in rows:
        if not row[0] or row[0] in entries:
            raise ValueError('执行编号无法核对。')
        entries[row[0]]=digest(row[1:])
        unresolved+=int(row[4] not in ('completed','failed','queued','starting','running'))
    return entries,unresolved


def flags(server):
    with closing(local._read(local.DB)) as db:
        db.execute('BEGIN')
        entries,unresolved=ledger(db)
        high=db.execute('SELECT COALESCE(MAX(id),0) FROM events').fetchone()[0]
    busy=bool(getattr(server,'active_push',None) or getattr(server,'callbacks',None) or
              getattr(server,'checking_commit',False))
    try:
        local._idle(local.DB)
    except local.store.StoreError:
        busy=True
    return entries,high,unresolved,busy


def diagnose(server):
    status=dict(state='unavailable',busy=True,unresolved=False,authorized=False)
    if server.db!=local.DB or not local.DB.is_file():
        return status
    try:
        live,high,n,busy=flags(server)
        status.update(total=len(live),unknown=n,unresolved=n>0,busy=busy)
        candidates,bad=local._list()
        if bad:
            return dict(status,state='invalid')
        latest=candidates[0] if candidates else None
        saved=None
        if latest:
            path=local._lookup('backups',latest['id'])
            meta=local._verify(path,latest['sha256'])
            with closing(local._read(path/'control.db',frozen=True)) as db:
                saved,_=ledger(db)
            if len(saved)!=meta['counts']['jobs'] or local._hash(path/'control.db')!=meta['sha256']:
                return dict(status,state='invalid')
            status.update(at=meta['at'],id=meta['id'],sha256=meta['sha256'])
        status.update(backup_delta.compare(live,saved),authorized=True)
        status['stamp']=digest([high,live,status])
        return status
    except (OSError,sqlite3.Error,TypeError,ValueError,KeyError,RecursionError):
        return dict(status,state='invalid' if 'total' in status else 'unavailable')


def protect(server,cmd):
    require=oversight.require
    require(set(cmd)=={'action','id','stamp'} and type(cmd['stamp']) is str,
            '请用本次体检提供的操作。','invalid')
    before=diagnose(server)
    require(before.get('stamp')==cmd['stamp'] and before['authorized'] and
            before['state'] in ('absent','behind') and not before['busy'] and not before['unresolved'],
            '条件已变化或有未确认的操作。请重新体检，未重发任务。','conflict')
    # The regular backup path verifies the database, creates only, and checks for live work again.
    value=local.backup(cmd['id'])
    after=diagnose(server)
    require(after['state']=='current' and after['id']==value['id'] and after['sha256']==value['sha256']
            and after['same']==before['total'] and not after['busy'] and not after['unresolved'],
            '备份后仍有差异，请保留已有副本并重新体检。','conflict')
    return dict(backup=value,coverage=after)
