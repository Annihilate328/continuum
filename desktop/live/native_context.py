"""Read the watched lead's latest context metadata. This never performs a handoff."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
from functools import lru_cache
import json
import os
import re
import sqlite3
import sys

import agent_models
import native_team
import store
import workspaces as ws

# As in dialogue_relay, the portable runtime ships helpers beside this module.
if not (ws.ROOT / 'CONTINUUM-MANIFEST.json').is_file():
    scripts = str(ws.directory(ws.ROOT / 'skills/continuum/scripts'))
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
import context_meter as meter


# Match only host envelope headers, never a substring in a message or tool output.
# Both timestamp-first and type-first envelopes are used by local host versions.
_STAMP = rb'(?:"timestamp"\s*:\s*"[^"\r\n]{0,96}"\s*,\s*)?'
_STAMP += rb'(?:"ordinal"\s*:\s*[0-9]{1,20}\s*,\s*)?'
_HEADER = re.compile(rb'^\s*\{\s*' + _STAMP + rb'"type"\s*:\s*"(compacted|event_msg)"\s*(?:,\s*|(?=\}))')
_EVENT = re.compile(_STAMP + rb'"payload"\s*:\s*\{\s*"type"\s*:\s*"'
                    rb'(token_count|context_compacted|thread_rolled_back|task_started|turn_started)"')
_MESSAGES = {
    'off': '此项目已关闭上下文监测。',
    'unavailable': '等待当前主控的有效上下文读数。',
    'ok': '上下文未达提醒阈值。',
    'warn': '上下文已达提醒阈值，建议准备交接记录。',
    'critical': '建议更换主控。请先核对进度，再决定是否交接。',
}


def _policy(db, project):
    with closing(store._connect(db, readonly=True)) as conn:
        rows = conn.execute('SELECT * FROM events WHERE project_id=? AND kind=? AND source=? '
                            'ORDER BY id DESC LIMIT 1',
                            (project, agent_models.CONTEXT, agent_models.SOURCE))
        choice = agent_models.selection([store._event(r) for r in rows], project, agent_models.CONTEXT)
    # Only an explicit saved choice overrides the watch's default advisory mode.
    return choice['context'] if choice['revision'] else None


def _locate(db, project, owner):
    # Called only by a grant-bound watch. Recheck the lead before looking at any meter.
    import native_watch as watch
    if not watch.uuid(owner):
        raise ValueError
    root = watch.project(db, project)[0]
    with closing(watch.state_reader(watch.state_file())) as conn:
        row = conn.execute("""SELECT cwd,rollout_path FROM threads WHERE id=? AND archived=0
                              AND (agent_path IS NULL OR agent_path='/root')
                              AND NOT EXISTS (SELECT 1 FROM thread_spawn_edges WHERE child_thread_id=?)""",
                           (owner, owner)).fetchone()
    if not row or watch.root_key(row[0]) != root or not isinstance(row[1], str):
        raise ValueError
    return meter._locate(owner, row[1])


def _fingerprint(meta):
    # Windows lstat and fstat can disagree on ctime for the same appended file.
    if meta.st_nlink != 1:
        raise ValueError
    return meta.st_dev, meta.st_ino, meta.st_size, meta.st_mtime_ns


def _unique(items):
    obj = dict(items)
    if len(obj) != len(items):
        raise ValueError
    return obj


def _points(stream):
    """Newest first. Only host meter envelopes, up to the next reset boundary."""
    for line in meter._tail(stream):
        header = _HEADER.match(line)
        if not header:
            continue
        if header[1] == b'compacted':
            return
        event = _EVENT.match(line, header.end())
        if not event:
            continue
        if event[1] != b'token_count' or len(line) > 64 * 1024:
            return
        try:
            record = json.loads(line.decode('utf-8'), object_pairs_hook=_unique)
            info = record['payload']['info']
            used = meter._count(info['last_token_usage'])
            window = info['model_context_window']
            at = meter._observed(record['timestamp']).astimezone(timezone.utc)
            if (type(window) is not int or not 0 <= used <= window or not 0 < window <= 2**53-1
                    or at > datetime.now(timezone.utc) + timedelta(minutes=1)):
                return
        except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
            return
        yield used, window, at


@lru_cache(maxsize=64)
def _reading(path, fingerprint, since=None):
    # One bounded scan, no transcript or sample history retained in the cache.
    with path.open('rb') as stream:
        if _fingerprint(os.fstat(stream.fileno())) != fingerprint:
            raise ValueError
        stream.seek(-1, os.SEEK_END)
        if stream.read(1) != b'\n':
            raise ValueError
        points = _points(stream)
        current = next(points,None)
        if not current:
            return None
        used, window, at = current
        rate = None
        if since is not None:
            last, stamp = used, at
            for older, capacity, when in points:
                span = (at-when).total_seconds()
                if (capacity!=window or older>last or when>=stamp or span>180
                        or when.timestamp()*1000<since):
                    break
                last, stamp = older, when
                if span>=30:
                    rate = round((used-older)*60/span)
        if _fingerprint(os.fstat(stream.fileno())) != fingerprint:
            raise ValueError
        return used, window, at, rate


def _advice(used, window, rate, work, agents):
    """Advisory stages only. Overlapping ledger and host counts are never added."""
    ready = bool(work and work['ready']==work['tasks']>0 and not work['pending'] and not agents)
    reasons = []
    if rate and (used + 3*rate)*100 >= window*95:
        reasons.append('近期增长较快')
    if work and (work['remaining']>=2 or work['tasks']-work['ready']>=2):
        reasons.append('还有多项工作')
    if max(agents,work['pending'] if work else 0)>=2:
        reasons.append('多项协作尚待回收')
    early = bool(reasons) and not ready
    warn, switch = (85,90) if early else (90,95)
    level = used*100//window
    reason = '、'.join(reasons)
    if level>=95:
        stage, action, message = 'urgent','critical','窗口余量不超过 5%，强烈建议保存进度并更换主控，暂缓新大型任务。'
    elif level>=switch:
        stage, action, message = 'switch','critical',reason+'，建议在下一个安全节点更换主控。'
    elif level>=warn:
        if ready:
            message = '登记任务已具备结案条件，建议先收尾，再考虑更换主控。'
        elif early:
            message = reason+'，建议准备交接记录。'
        else:
            message = '已达 90%，请保存进度，选择合适的收尾或交接节点。'
        stage, action = 'prepare','warn'
    elif level>=80:
        stage, action, message = 'checkpoint','ok','请核对进度记录，当前可继续。'
    else:
        stage, action, message = 'normal','ok','按当前进度继续。'
    return dict(stage=stage,action=action,message=message,threshold=warn,criticalThreshold=switch)


def sample(db, project, owner, *, since=None, nodes=()):
    """One decision for the UI and Skill. This cannot grant permission to transfer."""
    result = dict(action='unavailable',used=None,window=None,percent=None,at=None,
                  threshold=90,criticalThreshold=95,message=_MESSAGES['unavailable'])
    try:
        policy = _policy(db, project)
        result['policy'] = 'fixed' if policy else 'adaptive'
        if policy:
            result.update(threshold=policy['warn'],criticalThreshold=policy['at'])
            if policy['mode']=='off':
                return dict(result,action='off',message=_MESSAGES['off'])
        path, meta = _locate(db, project, owner)
        reading = _reading(path,_fingerprint(meta),None if policy else since)
        if reading is None:
            return result
        used, window, at, rate = reading
        result.update(used=used,window=window,percent=100*used/window,at=at.isoformat().replace('+00:00','Z'))
        if policy:
            action = ('critical' if used*100>=window*policy['at'] else
                      'warn' if used*100>=window*policy['warn'] else 'ok')
            return dict(result,action=action,message=_MESSAGES[action])
        if (datetime.now(timezone.utc)-at).total_seconds()>180:
            rate = None
        work = native_team.workload(db,project,owner)
        agents = sum(n['kind']=='agent' and n['status'] in ('executing','observed') for n in nodes)
        result.update(growthPerMinute=rate,workload=work,activeAgents=agents)
        return dict(result,**_advice(used,window,rate,work,agents))
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError,
            RuntimeError, sqlite3.Error):
        return result
