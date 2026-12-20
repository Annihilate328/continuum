"""Cross-project occupancy from complete admissions. No message or host ID is exported."""
from datetime import datetime,timedelta,timezone

EPOCH=datetime(1970,1,1,tzinfo=timezone.utc)


def micros(value):
    when=datetime.fromisoformat(value)
    if when.tzinfo is None:
        raise ValueError('缺少时区')
    return (when-EPOCH)//timedelta(microseconds=1)


def project_rows(queue,jobs):
    by_id={j['request_id']:j for j in jobs}
    rows=[]
    seen=set()
    for q in queue:
        if q['state']!='admitted':
            continue
        job=by_id.get(q['request_id'])
        if not job or job['project_id']!=q['project_id'] or job['task_id']!=q['task_id']:
            raise ValueError('队号或项目归属不符')
        if q['request_id'] in seen:
            raise ValueError('队号重复放行')
        seen.add(q['request_id'])
        proof=job.get('receipts',{}).get('finished') or {}
        if job['status']!='completed' or proof.get('reconciled') or not proof.get('process_closed'):
            continue
        if not all(type(job.get(k)) is int and job[k]>=0 for k in ('used','cached','input_tokens','output_tokens')):
            continue
        if job['input_tokens']+job['output_tokens']!=job['used']:
            raise ValueError('用量不一致')
        begin,actual,finish=map(micros,(q['queued_at'],q['admitted_at'],proof['at']))
        if not 0<=begin<=actual<finish:
            raise ValueError('时间顺序无效')
        rows.append(dict(seq=q['seq'],project=q['project_id'],queued_us=begin,admit_us=actual,finish_us=finish,
                         used=job['used'],cached=job['cached']))
    return rows


def summary(data,runs):
    from share_evidence import summarize
    admitted=sum(q['state']=='admitted' for q in data['queue'])
    try:
        rows=project_rows(data['queue'],runs)
        if not rows:
            return dict(known=0,excluded=admitted)
        return dict(known=len(rows),excluded=admitted-len(rows),**summarize(rows))
    except (KeyError, TypeError, ValueError, OverflowError):
        return dict(unverified=True)
