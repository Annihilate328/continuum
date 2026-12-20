"""Read-only stream. Keep a bounded history of digests, never a second event log."""
from collections import deque
from datetime import datetime, timezone
import hashlib
import json
import secrets
import sqlite3
import time

import state_channels
import state_positions

def stamp(value):
    encoding = json.dumps(value, ensure_ascii=True, separators=(',', ':'), allow_nan=False)
    return hashlib.sha256(encoding.encode()).digest()

def compact(snapshot):
    # A result is fetched only when its owning view is opened. This projection
    # never mutates the model used for accounting or the legacy state endpoint.
    rows = []
    for job in snapshot['jobs']:
        if job.get('result') and job.get('status') in ('completed', 'failed'):
            job = {**job, 'result':None, 'result_ref':stamp(job['result']).hex()}
        rows.append(job)
    return {**snapshot, 'jobs':rows}

def pieces(value):
    if isinstance(value,list):
        return None, value
    if isinstance(value,dict) and isinstance(value.get('rows'),list):
        return {k:v for k,v in value.items() if k!='rows'}, value['rows']
    return value, None

def describe(state):
    result={}
    for name,value in state.items():
        if name=='read_at':
            continue
        header,rows=pieces(value)
        result[name]=(stamp(header),tuple(map(stamp,rows)) if rows is not None else None)
    return result

def changes(state, previous, current):
    """Send the newest value for each dirty field, or just its changed rows."""
    dirty=[k for k in current if previous[k]!=current[k]]
    groups=state_channels.channels(dirty)
    fields={}
    for key in dirty:
        value=state[key]
        old,new=previous[key][1],current[key][1]
        if old is None or new is None:
            fields[key]={'value':value}
            continue
        header,rows=pieces(value)
        indexes=state_positions.changed(old,new)
        item=dict(size=len(new),base_size=len(old),items=[[i,rows[i]] for i in indexes])
        if header is not None:
            item['header']=header
        fields[key]=item
    return dict(channels=groups,fields=fields)

def _attr(path):
    try:
        f=path.stat()
    except FileNotFoundError:
        return None
    return f.st_dev,f.st_ino,f.st_mtime_ns,f.st_size

class Stream:
    """Accessed only under the local server's existing reentrant read/write gate."""
    def __init__(self, projection=None):
        self.projection=projection
        self.db=None
        self.identity=None
        self.frames=deque(maxlen=4)
        self.last=None
        self.expiry=0

    def close(self):
        if self.db is not None:
            self.db.close()
        self.last=self.db=self.identity=None
        self.frames.clear()

    def watch(self,server,ready):
        path=server.db
        attr=_attr(path)
        identity=(str(path),attr[:2] if attr else None)
        if identity!=self.identity:
            self.close()
            self.identity=identity
        version=0
        if attr:
            if self.db is None:
                self.db=sqlite3.connect(path.absolute().as_uri()+'?mode=ro',uri=True,
                    timeout=1,check_same_thread=False,isolation_level=None)
                self.db.execute('PRAGMA query_only=ON')
            version=self.db.execute('PRAGMA data_version').fetchone()[0]
        return (version,attr,_attr(path.with_name(path.name+'-wal')),_attr(path.with_name('usage.json')),
                server.nonce,server.metering,ready,tuple(sorted(server.permits)),tuple(sorted(server.standby)),
                bool(server.callbacks),bool(getattr(server,'active_push',None)),bool(getattr(server,'checking_commit',False)),
                tuple(sorted(server.continuation_errors)),server.access.get('project_id'))

    @staticmethod
    def idle(server,data):
        return not (server.metering or server.callbacks or getattr(server,'active_push',None)
                    or getattr(server,'checking_commit',False) or data.get('development_permits')
                    or data.get('budget',{}).get('fresh') or data.get('host_actions')
                    or any(not r.get('reply') for r in data['approvals'])
                    or any(j['status'] not in ('failed','completed') for j in data['jobs'])
                    or any(r['state']=='waiting' for r in data['queue'])
                    or any(f['phase'] not in ('accepted','stopped') for f in data['flows']))

    def sample(self,server,read,ready,base=None):
        before=self.watch(server,ready)
        latest=self.frames[-1][0] if self.frames else None
        if base and latest==base and self.last==before and time.monotonic()<self.expiry:
            return dict(type='same',version=latest,read_at=datetime.now(timezone.utc).isoformat())
        prior=next((fields for key,fields in self.frames if key==base),None)
        if base and prior is None:
            return dict(type='reset')
        complete=read()
        data=compact(self.projection(complete) if self.projection else complete)
        after=self.watch(server,ready)
        current=describe(data)
        if not self.frames or self.frames[-1][1]!=current:
            self.frames.append((secrets.token_hex(16),current))
        version=self.frames[-1][0]
        # A commit crossing snapshot construction forces another read. SQLite's
        # data_version detects changes to jobs even with no event append.
        self.last=before if before==after and self.idle(server,complete) else None
        self.expiry=time.monotonic()+25
        if not base:
            return dict(type='full',version=version,state=data)
        if base==version:
            return dict(type='same',version=version,read_at=data['read_at'])
        if prior.keys()!=current.keys() or prior['nonce']!=current['nonce'] or prior['workspace_tag']!=current['workspace_tag']:
            return dict(type='reset')
        return dict(type='change',base=base,version=version,read_at=data['read_at'],**changes(data,prior,current))
