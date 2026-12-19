"""Map immutable branch deliveries and separate review rounds to the console."""
import json
import re

import development as dev
import jobs
import store
import workspaces as ws
from adaptive import workers
from oversight import require


def records(db,f):
    """Return verified deliveries only. A retry in flight has no delivered version."""
    d=f['development']
    known={j['request_id']:j for j in jobs.read(db)}
    reviews={}
    dev.remember_review(f)
    for record in d.get('reviews',[]):
        rid=record['job']
        view=dev.version_pair(f,record)
        report=dev.review_artifacts(db,view,known[rid])
        for key in workers(f):
            # A single unchanged sibling can be checked in more than one joint review.
            # Its entry shows the last applicable verdict. All review IDs remain on the node.
            value=report[key]
            reviews[record['pair'][key]]=dict(id=rid,verdict=value['verdict'],reason=value['reason'])
    output=[]
    for key in workers(f):
        if key not in f['nodes']:
            continue
        for ordinal,rid in enumerate(f['nodes'][key]['jobs'],start=1):
            entries=d['attempts'].get(rid)
            if not entries:
                continue
            job=known[rid]
            require(job['project_id']==f['project_id'] and job['task_id']==f['nodes'][key]['task_id'],
                    '交付回执与分支归属不符')
            dev.writer_result(job,f,key)
            dev.comparisons(db,rid)
            output.append(dict(id=rid,branch=key,attempt=ordinal,files=entries,used=job['used'],
                               cached=job['cached'],review=reviews.get(rid)))
    return output


def relative_changes(db,rid):
    """Find the prior sealed delivery on this exact branch. The client supplies no baseline."""
    require(isinstance(rid,str) and re.fullmatch(r'wf-[a-f0-9]{20}-[a-d]-[1-4]',rid),'缺少分支请求')
    _,uid,key,_=rid.split('-')
    f=json.loads(store._require(db,'workflows',id=uid)['document'])
    items=f.get('development',{}).get('attempts',{})
    require(rid in items,'未找到本次交付')
    sealed=[r for r in f['nodes'][key]['jobs'] if r in items]
    require(rid in sealed and sealed.index(rid)>0,'本支没有更早的交付版本')
    prior=sealed[sealed.index(rid)-1]
    for identity in (prior,rid):
        dev.comparisons(db,identity)
    base=dev.baseline(db,f)
    first,second=[dev.files(db,uid,identity) for identity in (prior,rid)]
    changes=[]
    for name in sorted(first.keys()|second.keys()):
        require(name in f['development']['targets'][key],'文件不在本支范围')
        before,after=first.get(name,base.get(name)),second.get(name,base.get(name))
        if ws.digest(before)!=ws.digest(after):
            changes.append((name,(before or b'').decode('utf-8-sig'),(after or b'').decode('utf-8-sig')))
    return prior,changes
