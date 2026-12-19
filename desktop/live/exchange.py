"""Publish the two accepted projects' real execution receipts and independent report.

Only the local operator invokes this module. It never starts a Codex task. No service
route can add destinations, select executable files or launch the inspector.
"""
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import development
import jobs
import orchestrator
import resources
import workspaces as ws
from oversight import require


def evidence(server,sender,receiver):
    """Use just the two selected workflow memberships, including any actual revisions."""
    from receipt_export import build_receipts
    with jobs._transaction(server.db) as db:
        f,dest=resources.target(db,server,sender,receiver,'receipts.json')
        other=orchestrator.current(db,receiver)
        selected=set()
        for flow in (f,other):
            require(not development.conflicts(flow,after=True),'集成后源文件已经变化，停止凭据发布')
            development.proposal(db,flow)
            for node in flow['nodes'].values():
                selected.update(node['jobs'])
        rows=[r for r in jobs.read(db) if r['request_id'] in selected]
        require(len(rows)==len(selected),'所选协作的宿主回执不全')
        require(all(r['receipts'].get('sending') for r in rows),'缺少真实派发凭据')
        doc=build_receipts(rows)
    return dest,doc


def inspect_file(path):
    """Installed inspector only. Its stdout is the second report, never an instruction."""
    command=[sys.executable,'-E','-B','-S','-X','utf8','-m','inspector.report',str(path)]
    response=subprocess.run(command,cwd=path.parent.parent,capture_output=True,timeout=30,
                            stdin=subprocess.DEVNULL,check=False)
    require(response.returncode==0 and not response.stderr and response.stdout.strip(),
            '独立核验未成功，不发布报告')
    return response.stdout.decode('utf8').replace('\r\n','\n').encode('utf8')


def publish_pair(server,sender,receiver):
    from receipt_export import render_summary
    dest,doc=evidence(server,sender,receiver)
    content=(json.dumps(doc,ensure_ascii=False,indent=2)+'\n').encode('utf8')
    def acquire(uid,name,payload):
        return resources.claim(server,uid,receiver,name,payload)
    def commit(row,uid,name,payload):
        require(row['state']=='held',row['reason'])
        return resources.publish(server,row['id'],uid,receiver,name,payload)
    if not dest.exists():
        row=acquire(sender,dest.name,content)
        commit(row,sender,dest.name,content)
    require(ws.read(dest)==content,'已有执行凭据与本次不一致，拒绝覆盖')
    shared='execution.md'
    overview=render_summary(doc).encode('utf8')
    with ThreadPoolExecutor(max_workers=1) as pool:
        # Each producer has its own actual content. The summary owns the report
        # while the independent audit is calculated and asks for the same output.
        def independent():
            audit=inspect_file(dest)
            return audit,acquire(receiver,shared,audit)
        first=acquire(sender,shared,overview)
        require(first['state']=='held',first['reason'])
        audit,second=pool.submit(independent).result()
        require(second['state']=='blocked' and second['owner']==first['id'] and overview!=audit,
                '同名写入未可靠隔离，保留现场')
        summary_path=commit(first,sender,shared,overview)
    stale=acquire(receiver,shared,audit)
    require(stale['state']=='blocked' and not stale['owner'] and ws.read(summary_path)==overview,
            '已发布报告未得到保护')
    alt=acquire(receiver,'audit.md',audit)
    audit_path=commit(alt,receiver,'audit.md',audit)
    require(ws.read(audit_path)==audit and ws.read(summary_path)==overview,'发布后回读失败')
    return dict(receipts=dest,summary=summary_path,audit=audit_path)


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('sender')
    parser.add_argument('receiver')
    args=parser.parse_args()
    db=ws.ROOT/'records/live/control.db'
    local=SimpleNamespace(db=db,access=json.loads(ws.read(db.with_name('access.json'))))
    for kind,path in publish_pair(local,args.sender,args.receiver).items():
        print(kind,path,ws.digest(ws.read(path)))
