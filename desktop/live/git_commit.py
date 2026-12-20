"""One confirmation, one immutable selection, one new local branch. Never touch the user's index."""
import os
from pathlib import Path
import re
import secrets
import subprocess
import tempfile
import time

import git_inventory as inv
from git_inventory import require
import git_workspace as git
import jobs
import orchestrator
import oversight
import source_manifest
import store
import workspaces as ws

SOURCE = '本机管理台 · Git 确认'
LIFETIME = 600


def idle(server, project):
    require(server.db.resolve()==ws.ROOT/'records/live/control.db' and server.server_port==18769 and
            server.access.get('project_id')==project, "该项目未开通本机 Git 写入。")
    with jobs._transaction(server.db) as conn:
        data=orchestrator.data_in(conn)
        require(not any(row['status'] in oversight.ACTIVE or row['status']=='unknown' for row in jobs.read(conn))
                and all(row['phase'] in orchestrator.END for row in data['flows'])
                and not any(row['state']=='waiting' for row in data['queue'])
                and not any(not r['reply'] for r in oversight.requests(data['events'])),
                "存在在途、待处理或状态不明的回合，完成核对后再试。")
        require(store._require(conn,'projects',id=project)['status']=='active'
                and not oversight.global_hold(data['events'])['paused'], "项目或工作区已暂停。")


def issue(server, kind, selection, summary):
    moment=time.monotonic()
    active={k:v for k,v in getattr(server,'git_choices',{}).items() if v[0]>moment}
    require(len(active)<64,"未过期的预览过多，请稍后再试。")
    token=secrets.token_urlsafe(32)
    signature=inv.fingerprint(summary)
    active[token]=(moment+LIFETIME, kind, selection, signature)
    server.git_choices=active
    return dict(preview=summary,signature=signature,ticket=token,ttl=LIFETIME)


def consume(server, kind, cmd):
    require(set(cmd)=={'action','ticket','signature','confirm'} and
            all(type(v) is str for v in cmd.values()), "请重新核对确认信息。")
    entry=getattr(server,'git_choices',{}).pop(cmd['ticket'],None)
    require(entry and entry[1]==kind and time.monotonic()<entry[0] and
            secrets.compare_digest(entry[3],cmd['signature']),"预览已改变、过期或已使用，请重新核对。")
    return entry[2],entry[3]


def discard(server, kind, cmd):
    # Cancellation never enters the write path. Repeated closes are harmless.
    require(set(cmd)=={'action','ticket','signature'} and all(type(v) is str for v in cmd.values())
            and re.fullmatch(r'[0-9a-f]{64}',cmd['signature']), "无法识别待取消的预览。")
    active=getattr(server,'git_choices',{})
    entry=active.get(cmd['ticket'])
    if entry and entry[1]==kind and secrets.compare_digest(entry[3],cmd['signature']):
        del active[cmd['ticket']]
        return dict(discarded=True)
    return dict(discarded=False)


def audit(server, project, task, kind, evidence):
    return store.apply(server.db,dict(action='event.record',kind=kind,project_id=project,
                       task_id=task,source=SOURCE,evidence=evidence))['event']['id']


def identity(repo):
    # Only the two existing identity fields. Never use the system-inferred account name.
    found={}
    for field in ('name','email'):
        value=repo.text('config','--local','--no-includes','--get','user.'+field,allowed=(0,1))
        if not value:
            env=git.command_env()
            env.pop('GIT_CONFIG_GLOBAL',None)
            for key in ('HOME','USERPROFILE','HOMEDRIVE','HOMEPATH','XDG_CONFIG_HOME'):
                if key in os.environ:
                    env[key]=os.environ[key]
            proc=subprocess.run([repo.exe,'--no-pager','config','--global','--no-includes','--get','user.'+field],
                                env=env,cwd=Path(repo.exe).parent,timeout=5,
                                creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),
                                stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
            if not proc.returncode:
                value=proc.stdout.decode('utf-8').strip()
        require(value and len(value)<=210 and not re.search(r'[<>\x00-\x1f]',value)
                and (field!='email' or re.fullmatch(r'[^@\s]+@[^@\s]+',value)),
                "没有可直接使用的 Git 姓名或邮箱，未改动配置。请先决定作者身份。")
        found['GIT_AUTHOR_'+field.upper()]=value
        found['GIT_COMMITTER_'+field.upper()]=value
    return found


def selection(db, cmd):
    require(set(cmd)=={'action','project','receipt','files','branch','message','workspace'}, "确认范围不完整。")
    p,branch,message=cmd['project'],cmd['branch'],cmd['message']
    require(isinstance(branch,str) and re.fullmatch(r'codex/[a-z0-9][a-z0-9._/-]{1,90}',branch)
            and git.valid_ref(branch), "输入新的 codex/ 分支名，使用小写英文、数字和短横线。")
    require(isinstance(message,str) and message.strip()==message and 1<=len(message)<=140
            and all(c.isprintable() for c in message) and not inv.PRIVATE.search(message.encode()),
            "填写一行简短、不含敏感内容的提交说明。")
    files=cmd['files']
    require(type(files) is dict and 1<=len(files)<=240 and all(type(k) is str and type(v) is str for k,v in files.items()),
            "请逐项选择要提交的文件。")
    inventory=inv.inventory(db,p,cmd['receipt'])
    require(inventory['workspace']==cmd['workspace'] and inventory['branch'] and inventory['head']
            and not inventory['conflicts'], "工作区、分支或暂存区已改变，或存在未解决冲突。")
    repo=inv.repository(db,p)
    require(not repo.reference('refs/heads/'+branch) and not repo.text('for-each-ref','--format=%(refname)','refs/heads/'+branch),
            "分支已存在，请选择新分支。")
    require(repo.text('check-ref-format','--branch',branch)==branch, "目标分支名无效。")
    require(repo.settings.get('commit.gpgsign',['false'])[-1].lower() not in ('true','1','yes','on'),
            "当前仓库要求签名，请先核对签名方式。")
    choices={r['path']:r for r in inventory['rows'] if r['selectable']}
    blobs={}
    manifest=[]
    permitted=inv.payload_names()
    for path,sha in sorted(files.items()):
        require(path in choices and choices[path]['current']==sha, "所选内容、归属或暂存状态已改变，请重新核对。")
        record=choices[path]
        body=inv.current(path,permitted)
        require(inv.digest(body)==sha, "文件已变化，未提交。")
        if path=='.gitignore':
            require(inv.local_data_rule(repo,inventory['head'],body),"仅可添加本机运行数据的忽略规则。")
        canonical=source_manifest.normalize(body)
        old=inv.previous(repo,path,inventory['head']) if record['x']!='?' else b''
        require(canonical!=old, "该文件没有可提交的内容差异。")
        blobs[path]=canonical
        manifest.append(dict(path=path,current=sha,blob=inv.digest(canonical),bytes=len(canonical),
                             normalized=body!=canonical,category=record['category']))
    summary=dict(project=p,receipt=inventory['receipt'],source=inventory['branch'],parent=inventory['head'],
                 workspace=cmd['workspace'],branch=branch,message=message,files=manifest,staged=inventory['staged'])
    return repo,summary,blobs

def changed_paths(repo,parent,tree):
    raw=repo.run('diff-tree','--no-ext-diff','--no-textconv','--no-renames','--no-commit-id','--name-only',
                 '--ignore-submodules=none','-r','-z',parent,tree,'--')
    return sorted(path.decode('utf-8') for path in raw.split(b'\0') if path)


def stage_objects(repo, temp, blobs, *, write):
    """Give Git only approved bytes, never unverified worktree paths or filters."""
    base=ws.directory(Path(temp))
    require(base.parent==ws.ROOT/'records/live' and base.name.startswith('git-index-'),
            '只允许在本次独立索引目录核对。')
    paths=[]
    args=['hash-object','--no-filters','--stdin-paths']
    if write:
        args.insert(1,'-w')
    for i,body in enumerate(blobs.values()):
        file=base/('source-'+str(i))
        with file.open('xb') as stream:
            stream.write(body)
        require(ws.read(file)==body,'独立副本与确认内容不符。')
        paths.append(file.relative_to(ws.ROOT).as_posix())
    output=repo.run(*args,data=('\n'.join(paths)+'\n').encode('ascii'),timeout=25)
    values=output.decode('ascii').splitlines()
    require(len(values)==len(blobs) and all(git.oid(v) for v in values),'请核对实际文件对象数量和编号。')
    return dict(zip(blobs,values,strict=True))


def publish_local(server, repo, summary, blobs, signature):
    before=summary['workspace']
    parent=summary['parent']
    branch='refs/heads/'+summary['branch']
    task=(summary['receipt'] or {}).get('task')
    project=summary['project']
    ident=identity(repo)
    folder=ws.directory(ws.ROOT/'records/live')
    # Separate index built from the verified parent. No checkout, no add, no patch to the user's index.
    with tempfile.TemporaryDirectory(prefix='git-index-',dir=folder) as tmp:
        extra={'GIT_INDEX_FILE':str(Path(tmp)/'index')}
        repo.run('read-tree',parent,extra=extra)
        rows=[]
        for path,value in stage_objects(repo,tmp,blobs,write=True).items():
            rows.append(('100644 '+value+'\t'+path+'\x00').encode())
        repo.run('update-index','-z','--index-info',extra=extra,data=b''.join(rows))
        tree=repo.text('write-tree',extra=extra)
        require(git.oid(tree) and changed_paths(repo,parent,tree)==sorted(blobs),
                "实际写入清单与确认内容不一致，未发布分支。")
        inv.verify_files(repo,tree,summary['files'])
        require(inv.fingerprint(inv.pins(repo))==before,"提交前的 HEAD、索引或配置已改变。")
        commit=repo.text('commit-tree',tree,'-p',parent,'-F','-',data=(summary['message']+'\n').encode('utf-8'),extra=ident)
    require(git.oid(commit) and repo.text('rev-parse',commit+'^{tree}')==tree and repo.text('rev-parse',commit+'^')==parent,
            "未能核实新提交，分支未更新。")
    data=dict(summary,signature=signature,commit=commit,tree=tree,operator='本机逐次确认',at=git.now())
    intent=audit(server,project,task,'git.commit.intent',data)
    permitted=inv.payload_names()
    for selected in summary['files']:
        require(inv.digest(inv.current(selected['path'],permitted))==selected['current'],
                "选中文件在操作期间变化，未发布分支。")
    require(inv.fingerprint(inv.pins(repo))==before,"工作区变化，未发布分支。")
    operations=('start\nverify HEAD '+parent+'\ncreate '+branch+' '+commit+'\nprepare\ncommit\n').encode('ascii')
    try:
        repo.run('update-ref','--stdin',data=operations,extra=ident)
        require(repo.reference(branch)==commit and inv.fingerprint(inv.pins(repo))==before,
                "未能核实新分支或原工作区，请核对原记录。")
    except (ValueError, OSError):
        raise store.StoreError('conflict','分支结果需核对，请查本机提交记录 #'+str(intent)+'，不要重复执行。') from None
    result=audit(server,project,task,'git.committed',dict(data,intent=intent,verified_at=git.now()))
    return dict(event=result,branch=summary['branch'],commit=commit,files=len(blobs),parent=parent)


def command(server,cmd):
    if cmd.get('action')=='preview':
        # Preview is read-only. All pins and the signature are rechecked on confirmation.
        try:
            _,summary,_=selection(server.db,cmd)
        except (git.Unavailable,subprocess.TimeoutExpired):
            raise store.StoreError('blocked','预览暂不可用，请重新核对工作区。') from None
        with server.gate:
            return issue(server,'commit',cmd,summary)
    with server.gate:
        try:
            if cmd.get('action')=='discard':
                return discard(server,'commit',cmd)
            require(cmd.get('action')=='commit',"请选择要核对的本地操作。")
            request,signature=consume(server,'commit',cmd)
            require(cmd['confirm']==request['branch'],"请输入刚才核对的完整新分支名。")
            idle(server,request['project'])
            server.checking_commit=True
            try:
                repo,summary,blobs=selection(server.db,request)
                require(inv.fingerprint(summary)==signature,"提交预览与当前记录不符，未执行。")
                return publish_local(server,repo,summary,blobs,signature)
            finally:
                server.checking_commit=False
        except (git.Unavailable,subprocess.TimeoutExpired):
            raise store.StoreError('blocked','Git 无法核对该操作，请先查看分支与原始记录。') from None
