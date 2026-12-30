"""Durable per-target Git receipts. A readback never sends or retries a push."""
from git_inventory import fingerprint

SOURCE = '本机管理台 · Git 确认'
START = {'git.push.intent','git.push.stopped'}
ACK = {'git.push.submitted','git.push.uncertain'}
CODES = {'verified','included','absent','changed','unknown'}
CHECKS = {'git.push.'+v for v in CODES}


def group_key(target):
    return fingerprint([target['key'],target['address'],target['pin']])


def timeline(events, active=None):
    """Projection for the portal. No filesystem, network or credential lookup."""
    index={}
    retired=set()
    for event in events:
        kind=event['kind']
        if not kind.startswith('git.push.') or event['source']!=SOURCE:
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
