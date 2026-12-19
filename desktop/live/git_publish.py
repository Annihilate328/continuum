"""Prepare and confirm one exact Git update. No implicit publish on delivery or commit."""
import re
import threading

import git_commit as commit
import git_recovery as recovery
from git_recovery import records
import git_inventory as inv
from git_inventory import require
import git_targets as targets
import git_workspace as git
import push_scope
import store

BRANCH = re.compile(r'codex/[a-z0-9][a-z0-9._/-]{1,90}')
FIELDS = ('project','receipt','source','parent','workspace','branch','message','files','staged')


def branch_ok(value):
    return isinstance(value,str) and BRANCH.fullmatch(value) and git.valid_ref(value)


def confirmed(events):
    intents = {row['id']:row for row in events if row['kind']=='git.commit.intent'}
    results = []
    for row in events:
        if row['kind']!='git.committed':
            continue
        e = row['evidence']
        intent = intents.get(e.get('intent'))
        if not intent or intent['id']>=row['id'] or intent['task_id']!=row['task_id']:
            continue
        expected = {k:e[k] for k in FIELDS}
        if (not branch_ok(e['branch']) or e['project']!=row['project_id'] or
                not git.oid(e['commit']) or inv.fingerprint(expected)!=e['signature'] or
                intent['evidence']!={k:v for k,v in e.items() if k not in ('intent','verified_at')}):
            continue
        results.append(row)
    return results


def menu(db,project):
    repo=inv.repository(db,project)
    sources=[]
    for e in reversed(confirmed(records(db,project))):
        v=e['evidence']
        sources.append(dict(id=e['id'],branch=v['branch'],sha=v['commit'],message=v['message'],
                            files=len(v['files']),task=e['task_id'],delivery=(v['receipt'] or {}).get('id')))
    return dict(project=project,sources=sources,targets=targets.options(repo,project),
                workspace=inv.fingerprint(inv.pins(repo)),captured=git.now())


def source(repo, rows, number):
    require(type(number) is int, '请从本机提交记录中选择来源。')
    entry=next((r for r in rows if r['id']==number),None)
    require(entry,'未找到可核对的本机提交回执。')
    e=entry['evidence']
    require(repo.reference('refs/heads/'+e['branch'])==e['commit'], '来源分支已移动或不存在。请重新选择提交。')
    return entry


def read_range(repo,rows,base,tip):
    require(git.oid(base) and git.oid(tip),'基准或提交编号不完整。')
    if base==tip:
        return dict(code='same',commits=[],files=[])
    try:
        ancestor=repo.text('merge-base',base,tip,allowed=(0,1))
    except git.Unavailable:
        raise store.StoreError('blocked','缺少远端提交的本地对象。请先单独核对或取得拉取授权。') from None
    if ancestor==tip:
        return dict(code='included',commits=[],files=[])
    require(ancestor==base,'分支已分叉或没有共同基准。请先人工核对，不能强制覆盖。')
    ids=repo.text('rev-list','--reverse','--topo-order','--max-count=101',base+'..'+tip,'--').splitlines()
    require(0<len(ids)<=100 and all(git.oid(v) for v in ids),'待推提交过多或历史不完整，请先收窄范围。')
    receipts = [dict(sha=r['evidence']['commit'],parent=r['evidence']['parent'],id=r['id'],
                     files=[f['path'] for f in r['evidence']['files']]) for r in rows]
    by_sha={v['sha']:v for v in receipts}
    allowed=inv.payload_names()
    changes=[]
    for sha in ids:
        parents=repo.text('show','-s','--format=%P',sha).split()
        # Unrecognized commits are listed by hash only. Never open their contents.
        paths=[]
        if sha in by_sha and len(parents)==1 and parents[0]==by_sha[sha]['parent']:
            paths=commit.changed_paths(repo,parents[0],sha)
        changes.append(dict(sha=sha,parents=parents,files=paths))
    checked=push_scope.trace(base,tip,changes,receipts)
    if checked['code']!='ready':
        return dict(code=checked['code'],commits=[dict(sha=sha) for sha in ids],files=[])
    keyed={e['id']:e['evidence'] for e in rows}
    view=[]
    for change,number in zip(changes,checked['ids'],strict=True):
        v=keyed[number]
        sha=v['commit']
        require(sha==change['sha'] and repo.text('rev-parse',sha+'^{tree}')==v['tree']
                and repo.text('show','-s','--format=%B',sha)==v['message'],'实际版本与本机回执不一致。')
        for f in v['files']:
            path=f['path']
            require(path in allowed and inv.safe_name(path) and inv.digest(inv.previous(repo,path,sha))==f['blob'],
                    '提交包含未获准的文件或实际内容与回执不一致。')
        view.append(dict(sha=sha,receipt=number,message=v['message'],files=v['files']))
    files=commit.changed_paths(repo,base,tip)
    require(set(files)<=set(p for row in changes for p in row['files']), '存在额外变更，请先核对。')
    return dict(code='ready',commits=view,files=files)


def local_scope(db,project,number):
    """No connection. This range is explicitly relative to the original local parent."""
    repo=inv.repository(db,project)
    rows=confirmed(records(db,project))
    e=source(repo,rows,number)['evidence']
    detail=read_range(repo,rows,e['parent'],e['commit'])
    return dict(detail,source=e['branch'],base=e['parent'],sha=e['commit'],project=project,
                captured=git.now(),event=number)


def review(db,cmd):
    require(set(cmd)=={'action','project','event','workspace','target','pin','branch','auth'},
            '请重新读取推送选择。')
    project=cmd['project']
    branch=cmd['branch']
    require(branch_ok(branch),'只可选择 codex/ 下的目标分支。main 等受保护分支不开放直接推送。')
    repo=inv.repository(db,project)
    require(repo.text('check-ref-format','--branch',branch)==branch,'请核对目标分支名。')
    workspace=inv.fingerprint(inv.pins(repo))
    require(workspace==cmd['workspace'],'本地工作区或配置已变，重新读取后核对。')
    events=records(db,project)
    rows=confirmed(events)
    record=source(repo,rows,cmd['event'])
    data=record['evidence']
    sha=data['commit']
    selected,url=targets.destination(repo,project,cmd['target'],cmd['pin'],cmd['auth'])
    heads=targets.heads(repo,selected,url,cmd['auth'],len(sha))
    ref='refs/heads/'+branch
    require(not any(k!=ref and k.casefold()==ref.casefold() for k in heads),'目标存在仅大小写不同的分支。')
    previous=heads.get(ref)
    base_ref=ref if previous else 'refs/heads/'+data['source']
    base=heads.get(base_ref)
    require(base,'新分支缺少可核对的远端基准。请先核对目标仓库的历史。')
    detail=read_range(repo,rows,base,sha)
    if not previous:
        require(detail['code'] not in ('same','included'),'远端基准已包含该提交，无需新建推送分支。')
    if detail['code']=='ready' and recovery.unresolved(events,selected,ref,sha):
        detail['code']='unresolved'
    if detail['code']=='ready' and not selected['local'] and not cmd['auth']:
        detail['code']='identity'
    require(inv.fingerprint(inv.pins(repo))==workspace and
            repo.reference('refs/heads/'+data['branch'])==sha, '期间来源或本地配置已改变。')
    summary=dict(detail,project=project,task=record['task_id'],event=cmd['event'],source=data['branch'],
                 sha=sha,target=selected,ref=ref,previous=previous,base=base,base_ref=base_ref,
                 workspace=workspace,remote_state=inv.fingerprint(heads),auth=cmd['auth'],
                 confirm=selected['name']+'/'+branch)
    return repo,url,summary


def confirm_push(server,cmd):
    with server.gate:
        selection,signature=commit.consume(server,'push',cmd)
        request,prior=selection['request'],selection['preview']
        project=request['project']
        require(inv.fingerprint(prior)==signature and cmd['confirm']==prior['confirm'],
                '仓库、分支或提交范围与预览不符。')
        commit.idle(server,project)
    try:
        repo,url,summary=review(server.db,request)
        require(summary['code']=='ready' and inv.fingerprint(summary)==signature,
                '来源、提交范围或目标状态已改变。')
        key=summary['target']
        with server.gate:
            commit.idle(server,project)
            fresh=inv.repository(server.db,project)
            require(inv.fingerprint(inv.pins(fresh))==summary['workspace']
                    and fresh.reference('refs/heads/'+summary['source'])==summary['sha']
                    and targets.destination(fresh,project,key['key'],key['pin'],summary['auth'])==(key,url)
                    and not recovery.unresolved(records(server.db,project),key,summary['ref'],summary['sha']),
                    '提交或接收端有变化。')
    except (OSError,ValueError,store.StoreError):
        reason='发送前无法再次确认原目标或提交范围，未发送。请先核验目标。'
        stop=commit.audit(server,project,prior['task'],'git.push.stopped',
                          dict(prior,signature=signature,at=git.now(),operator='本机逐次确认',reason=reason))
        return dict(state='stopped',event=stop,intent=stop,ref=prior['ref'],sha=prior['sha'],
                    target=prior['target'],reason=reason)
    with server.gate:
        commit.idle(server,project)
        intent=commit.audit(server,project,summary['task'],'git.push.intent',
                            dict(summary,signature=signature,at=git.now(),operator='本机逐次确认'))
        server.active_push=intent
    try:
        try:
            state=targets.send(repo,key,url,summary['auth'],summary['sha'],summary['ref'])
        except (ValueError,OSError,store.StoreError):
            state='unknown'
        event=commit.audit(server,project,summary['task'],'git.push.'+('uncertain' if state=='unknown' else 'submitted'),
                           dict(intent=intent,at=git.now(),state=state))
        check=recovery.check(server,project,intent,signature,summary['auth'],automatic=True)
        return dict(state=state,event=event,intent=intent,ref=summary['ref'],sha=summary['sha'],target=key,check=check)
    finally:
        with server.gate:
            server.active_push=None


_sending = threading.Lock()


def command(server,cmd):
    # Never hold the state / dispatch lock during transport. Keep the home page and approvals responsive.
    action=cmd.get('action')
    if action=='discard':
        with server.gate:
            return commit.discard(server,'push',cmd)
    try:
        if action=='preview':
            with server.gate:
                commit.idle(server,cmd.get('project'))
            _,_,summary=review(server.db,cmd)
            with server.gate:
                result=commit.issue(server,'push',dict(request=cmd,preview=summary),summary) if summary['code']=='ready' else dict(preview=summary)
            return dict(result,checked=git.now())
        require(action in ('push','verify'),'请选择明确的推送或核验操作。')
        require(_sending.acquire(blocking=False),'另有推送正在核对，请等待原回执。')
        try:
            if action=='verify':
                require(set(cmd)=={'action','project','intent','signature','auth'},'请选择原始推送凭据。')
                return recovery.check(server,cmd['project'],cmd['intent'],cmd['signature'],cmd['auth'])
            return confirm_push(server,cmd)
        finally:
            _sending.release()
    except (git.Unavailable,OSError):
        raise store.StoreError('blocked','无法核对本地仓库或接收端。请刷新本地提交与目标回执，再决定下一步。') from None
