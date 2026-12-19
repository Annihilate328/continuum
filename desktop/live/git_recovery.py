"""Durable per-target Git receipts. A readback never sends or retries a push."""
from contextlib import closing

import git_commit as commit
import git_inventory as inv
from git_inventory import require
import git_targets as targets
import git_workspace as git
import push_outcome
import store
import workspaces as ws

START = {'git.push.intent','git.push.stopped'}
ACK = {'git.push.submitted','git.push.uncertain'}
CODES = {'verified','included','absent','changed','unknown'}
CHECKS = {'git.push.'+v for v in CODES}
TIME = ('operator','at','signature','reason')


def records(db, project):
    with closing(store._connect(db, readonly=True)) as conn:
        rows=conn.execute("SELECT * FROM events WHERE project_id=? AND kind LIKE 'git.%' ORDER BY id",(project,))
        return [store._event(row) for row in rows if row['source']==commit.SOURCE]


def group_key(target):
    return inv.fingerprint([target['key'],target['address'],target['pin']])


def timeline(events, active=None):
    """Projection for the portal. No filesystem, network or credential lookup."""
    index={}
    retired=set()
    for event in events:
        kind=event['kind']
        if not kind.startswith('git.push.') or event['source']!=commit.SOURCE:
            continue
        data=event['evidence']
        if kind=='git.push.retired':
            retired.update(data['pins'])
            continue
        if kind in START:
            t=data['target']
            stopped=kind=='git.push.stopped'
            index[event['id']]=dict(id=event['id'],project=event['project_id'],task=event['task_id'],
                event=data['event'],key=group_key(t),target=t,ref=data['ref'],sha=data['sha'],
                signature=data['signature'],source=data['source'],before=data['previous'],base=data['base'],
                at=data['at'],operator=data['operator'],stopped=stopped,reason=data.get('reason',''),
                response=None,checks=[],status='failed' if stopped else 'pending',retry=False)
            continue
        if kind not in ACK and kind not in CHECKS:
            continue
        row=index.get(data.get('intent'))
        if not row or row['project']!=event['project_id'] or row['task']!=event['task_id']:
            continue
        item=dict(id=event['id'],at=data['at'])
        if kind in ACK:
            row['response']=dict(item,state=data['state'])
        elif data.get('signature')==row['signature']:
            row['checks'].append(dict(item,code=kind.split('.')[-1],observed=data['observed'],
                                      operator=data['operator'],note=data['note']))
    for row in index.values():
        row['retired']=row['target']['pin'] in retired
        row['first']=next((r for r in row['checks'] if r['code'] in ('verified','included')),None)
        if row['id']==active:
            row['status']='sending'
        elif row['checks']:
            code=row['checks'][-1]['code']
            row['status']={'absent':'failed','unknown':('failed' if row['stopped'] else 'pending')}.get(code,code)
            row['retry']=code=='absent' and not row['retired'] and not row['first']
    return list(index.values())


def unresolved(events, selected, ref, sha):
    return any(r['ref']==ref and r['key']==group_key(selected) and
               ((r['first'] and r['sha']==sha) or (r['status'] not in ('verified','included') and not r['retry']))
               for r in timeline(events))


def observe(repo, item, auth):
    dest=item['target']
    actual,url=targets.destination(repo,item['project'],dest['key'],dest['pin'],auth)
    require(actual==dest, '原仓库已改变。')
    heads=targets.heads(repo,actual,url,auth,len(item['sha']))
    ref=item['ref']
    require(not any(k!=ref and k.casefold()==ref.casefold() for k in heads),'分支名称存在歧义。')
    observed=heads.get(ref)
    contains=None
    if observed and observed!=item['sha']:
        try:
            contains=repo.text('merge-base',item['sha'],observed,allowed=(0,1))==item['sha']
        except git.Unavailable:
            # Do not fetch absent remote objects or infer ancestry.
            contains=None
    return observed,contains,heads


def check(server, project, number, signature, auth, *, automatic=False):
    require(type(project) is str and type(number) is int and type(signature) is str and type(auth) is bool,
            '选择一条有效的推送记录。')
    require(server.db.resolve()==ws.ROOT/'records/live/control.db' and server.server_port==18769
            and server.access.get('project_id')==project,'此工作区未开通目标核验。')
    events=records(server.db,project)
    rows=timeline(events)
    item=next((r for r in rows if r['id']==number),None)
    require(item and item['signature']==signature and not item['retired'],'推送记录不存在、目标已回收或确认范围已更新。')
    require(not (item['target']['local'] and auth),'本机核验不能选择网络凭据。')
    original=next(e['evidence'] for e in events if e['id']==number)
    require(inv.fingerprint({k:v for k,v in original.items() if k not in TIME})==signature
            and original['project']==project and original['task']==item['task'],'原始推送凭据无法核对。')
    require(not any(r['id']>number and all(r[k]==item[k] for k in ('key','ref','sha')) for r in rows),
            '已有后续记录，请从最新一次操作中核验。')
    prior=any(r['first'] and all(r[k]==item[k] for k in ('key','ref','sha')) for r in rows)
    observed=contains=None
    heads={}
    readable=False
    try:
        repo=inv.repository(server.db,project)
        observed,contains,heads=observe(repo,item,auth)
        readable=True
    except (OSError,ValueError,store.StoreError):
        pass
    code=push_outcome.classify(item['sha'],item['before'],observed,readable,contains,prior)
    if code=='absent' and heads.get(original['base_ref'])!=item['base']:
        code='changed'
    notes={
        'unknown':'目标暂不可读。检查接收端或访问权，恢复后先核验。',
        'verified':'完整目标引用与提交一致。',
        'included':'目标已前进，本地提交关系可证明目标包含本次提交。',
        'changed':'当前目标与原范围不符，或缺少证明所需的历史。请先核查，勿覆盖。',
        'absent':'目标仍在原基准，没有收到本次更新。需要再次推送时须重新预览和确认。'
    }
    require(code in CODES,'无法核对目标回执。')
    value=dict(intent=number,signature=signature,observed=observed,at=git.now(),
               note=notes[code],operator='发送后回读' if automatic else '本机逐次核验')
    event=commit.audit(server,project,item['task'],'git.push.'+code,value)
    return dict(value,event=event,code=code)
