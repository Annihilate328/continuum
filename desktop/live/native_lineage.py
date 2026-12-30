"""Read-only desktop handoff edges. Never open the ticket store or consult a transcript."""
from contextlib import closing
from datetime import datetime
import json
import re
import sqlite3
from uuid import UUID

import native_team
import store


def _id(value):
    if not isinstance(value, str):
        return False
    try:
        parsed = UUID(value)
        return str(parsed) == value and parsed.int != 0
    except ValueError:
        return False


def _ms(stamp):
    at = datetime.fromisoformat(stamp.replace('Z', '+00:00'))
    if at.utcoffset() is None:
        raise ValueError()
    return int(at.timestamp()*1000)


# Select only relay metadata. Omit goals, pending work, recovery notes and the ticket itself.
_FIELDS = ('owner', 'source', 'accepted_at', 'stage', 'project', 'task', 'desktop', 'ticket_hash',
           'sha256', 'snapshot', 'checkpoint', 'version', 'remaining', 'threshold')
_PROJECTION = ','.join("'$."+key+"'" for key in _FIELDS)


def _confirmed(db, pid, tid, want, since):
    events = db.execute(f"""SELECT id,kind,recorded_at,json_extract(evidence,{_PROJECTION}),
                            json_type(evidence,'$.server_project')
                            FROM events WHERE project_id=? AND task_id=? AND source=? AND kind IN
                            ('dialogue.native','native.frozen','native.accepted','native.released')
                            ORDER BY id LIMIT 8""", (pid, tid, native_team.SOURCE)).fetchall()
    # One dialogue.native plus at most three freeze/accept pairs in the relay protocol.
    if not events or len(events)>7 or events[0][1]!='dialogue.native':
        return False
    initial = json.loads(events[0][3])[0]
    if not _id(initial) or events[0][4] is not None:
        return False
    owners, tickets = [initial], set()
    previous, binding, result, limit = None, None, False, 3
    for eid,kind,stamp,raw,server in events[1:]:
        if server is not None:
            return False
        fields = json.loads(raw)
        owner, source, accepted, stage, project, task, desktop, ticket, sha, snapshot, name, version, left, at = fields
        if any(type(n) is not int for n in (version,left,at)):
            return False
        if kind=='native.frozen' and previous is None:
            if (owner!=owners[-1] or (project,task)!=(pid,tid) or not _id(desktop)
                    or (source,accepted,stage)!=(None,None,None)
                    or not 0<=left<limit or ticket in tickets
                    or not all(re.fullmatch('[a-f0-9]{64}', h) for h in (ticket,sha,snapshot))
                    or version<1 or not isinstance(name,str) or not name
                    or not 1<=at<=100
                    or binding and (desktop,name,at)!=binding):
                return False
            binding = desktop,name,at
            previous, frozen = fields[4:], _ms(stamp)
            tickets.add(ticket)
            limit = left
        elif kind=='native.released' and previous and eid==events[-1][0]:
            # A cancelled next hop cannot erase an earlier, completed handoff.
            return result and owner==owners[-1] and ticket==previous[3]
        elif kind=='native.accepted' and previous:
            recorded = _ms(stamp)
            if (source!=owners[-1] or not _id(owner) or owner in owners or stage!='frozen'
                    or fields[4:]!=previous or type(accepted) is not int
                    or recorded<frozen or not frozen//1000<=accepted<=recorded//1000):
                return False
            if eid==want:
                result = recorded>=since and accepted>=since//1000
            previous = None
            owners.append(owner)
        else:
            return False
    return result


def _neighbor(path, pid, owner, since, forward):
    try:
        if not _id(owner) or not pid or type(since) is not int or since<0:
            return None
        with closing(store._connect(path, readonly=True)) as db:
            db.execute('PRAGMA trusted_schema=OFF')
            db.execute('PRAGMA busy_timeout=400')
            db.execute('BEGIN')
            def endpoint(value, outgoing):
                key = 'source' if outgoing else 'owner'
                rows = db.execute(f"""SELECT id,task_id,json_extract(evidence,'$.source'),
                                      json_extract(evidence,'$.owner') FROM events
                                      WHERE project_id=? AND source=? AND kind='native.accepted'
                                      AND json_extract(evidence,'$.{key}')=? LIMIT 2""",
                                  (pid,native_team.SOURCE,value)).fetchall()
                return rows[0] if len(rows)==1 else None
            edge = endpoint(owner,forward)
            if edge:
                other = edge[3] if forward else edge[2]
                if endpoint(other,not forward)==edge and _confirmed(db,pid,edge[1],edge[0],since):
                    return other
    except (ValueError, TypeError, AttributeError, OSError, OverflowError, sqlite3.Error):
        pass
    return None


def successor(db_path, pid, owner, since_ms):
    """Only follow an acceptance committed during this watch."""
    return _neighbor(db_path, pid, owner, since_ms, True)


def predecessor(db_path, pid, owner):
    """Return only the direct, unambiguous previous controller."""
    return _neighbor(db_path, pid, owner, 0, False)
