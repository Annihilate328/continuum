import json, re
from pathlib import Path
from datetime import datetime, timezone

def measure(folder, since, role, tid, until=None):
    row = dict(role=role,id=tid)
    files = list(folder.glob('rollout-*-'+tid+'.jsonl'))
    if len(files)!=1 or files[0].is_symlink():
        return row
    base = prev = None
    with files[0].open('rb') as f:
        for line in f:
            m = re.match(rb'^\{"timestamp":"([^"]+)",(?:\"\w+\":\d+,)?"type":"event_msg","payload":\{"type":"token_count","info":\{"total_token_usage":(\{[^{}]+\}),"last_token_usage":(\{[^{}]+\})',line)
            if not m:
                continue
            stamp = m[1].decode()
            if until and stamp>until:
                break
            if stamp<since:
                continue
            def values(raw):
                d=json.loads(raw)
                return [d['input_tokens']-d['cached_input_tokens'],d['cached_input_tokens'],d['output_tokens']]
            now=values(m[2])
            if prev and any(x<y for x,y in zip(now,prev)):
                return row
            if not base:
                base=[x-y for x,y in zip(now,values(m[3]))]
                row['first']=stamp
            latest=stamp
            prev=now
    if prev:
        i,c,o=[x-y for x,y in zip(prev,base)]
        row.update(input=i,cached=c,output=o,used=i+o,at=latest)
    return row

def refresh(db, config):
    folder = Path.home()/'.codex/sessions'/config['day']
    if not re.fullmatch(r'\d{4}/\d{2}/\d{2}',config['day']) or len(config['threads'])!=4:
        raise ValueError()
    rows = []
    for role, tid in config['threads']:
        if not re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}',tid):
            raise ValueError()
        rows.append(measure(folder,config['since'],role,tid))
    data = dict(rows=rows,limit=config['limit'],checked=datetime.now(timezone.utc).isoformat())
    if all('used' in r for r in rows):
        for key in ('used','cached','input','output'):
            data[key]=sum(r[key] for r in rows)
    if any('used' not in row for row in rows):
        raise ValueError('缺少线程计量')
    existing = db.with_name('usage.json')
    if existing.is_file():
        previous = json.loads(existing.read_text('utf8'))
        # The user can change the budget without resetting the measured round.
        if set(r['id'] for r in previous['rows']) != set(r['id'] for r in rows):
            raise ValueError('核验范围变更')
        for old in previous['rows']:
            current = next(r for r in rows if old['id']==r['id'])
            if any(current[k] < old.get(k,0) for k in ('used','input','output','cached')):
                raise ValueError('计量倒退')
    tmp=db.with_name('usage.tmp')
    tmp.write_text(json.dumps(data),encoding='utf8')
    tmp.replace(db.with_name('usage.json'))
    return data

