"""Explicit Git destinations. Never use implicit refspecs or inherited remote names."""
from pathlib import Path
import json
import os
import re

import git_workspace as git
from git_inventory import require, digest, fingerprint
import push_refs
import remote_display
import store
import workspaces as ws

ROOT = ws.ROOT / 'records/live/git-targets'
LABEL = re.compile(r'[A-Za-z][A-Za-z0-9_-]{0,39}')


def local_registry(project):
    try:
        ws.directory(ROOT)
        raw = ws.read(ROOT / 'receivers.json', optional=True)
    except FileNotFoundError:
        return {}
    if raw is None:
        return {}
    data = json.loads(raw)
    require(data.get('project') == project and isinstance(data.get('targets'), dict),
            '请核对本机接收端的登记范围。')
    targets = data['targets']
    require(len(targets) <= 12 and all(LABEL.fullmatch(k) and isinstance(v,str)
            and re.fullmatch(r'[0-9a-f]{64}', v) for k,v in targets.items()), '本机接收端记录异常。')
    return targets


def local_pin(repo, path):
    """A dedicated bare repository with an immutable identity and no executable hooks."""
    ws.directory(path)
    for d in ('objects', 'refs', 'refs/heads', 'objects/info', 'objects/pack'):
        git._plain(path / d, True, optional=d not in ('objects','refs'))
    for f in ('HEAD','config'):
        ws.safe(path / f)
    git._plain(path / 'packed-refs', optional=True)
    for name in ('commondir','objects/info/alternates','objects/info/http-alternates','config.worktree',
                 'hooks','info/grafts','shallow'):
        require(not os.path.lexists(path / name), '本机接收端配置不支持安全推送。')
    config = repo.run('config','--file',str(path / 'config'),'--no-includes','--null','--list',config=True)
    allowed = {b'core.repositoryformatversion',b'core.filemode',b'core.bare',b'core.ignorecase',
               b'core.symlinks',b'extensions.objectformat',b'remote.origin.url',b'remote.origin.fetch'}
    require(b'core.bare\ntrue' in config.split(b'\0') and
            all(row.partition(b'\n')[0].lower() in allowed for row in config.split(b'\0') if row),
            '本机目标必须是独立且配置已核对的裸仓库。')
    # No junctions, links or outside storage in the receiving repository.
    def reject(error):
        raise error
    for parent, dirs, files in os.walk(path, onerror=reject):
        for value in dirs + files:
            require('.private' not in value.casefold(), '接收端存在保留目录。')
            git._plain(Path(parent) / value, value in dirs)
    meta = path.stat()
    return fingerprint([path.as_posix(),meta.st_dev,meta.st_ino,digest(config)])


def options(repo, project):
    rows = []
    for name in repo.names():
        if not LABEL.fullmatch(name) or not git.valid_ref(name):
            continue
        _,urls = repo.urls(name)
        url = urls[0] if len(urls)==1 else ''
        address = remote_display.public_remote(url)
        if not address or '.private' in address.lower() or '..' in address or not url.startswith('https://'):
            continue
        rows.append(dict(key='remote/'+name,name=name,address=address,local=False,
                         pin=fingerprint([name,url])))
    for name, pin in local_registry(project).items():
        rows.append(dict(key='local/'+name,name=name,address='records/live/git-targets/'+name+'.git',
                         local=True,pin=pin))
    return rows


def destination(repo, project, key, pin, auth):
    require(isinstance(key,str) and type(auth) is bool and isinstance(pin,str), '请选择明确的仓库。')
    selected=next((r for r in options(repo, project) if r['key']==key),None)
    require(selected and selected['pin']==pin, '推送目标已变化，重新读取本地配置后核对。')
    require(not any(k.lower().startswith(('http.','credential.','protocol.','transfer.','push.',
                 'receive.','core.hookspath','core.sshcommand','core.askpass','submodule.','remote.pushdefault'))
                 for k in repo.settings), '仓库有额外的连接或推送规则，需先在 Git 中核对。')
    require(not git._plain(repo.meta / 'hooks/pre-push', optional=True), '存在项目推送钩子，请先单独核对。')
    if selected['local']:
        require(not auth,'本机接收端不使用网络凭据。')
        path=ROOT/(selected['name']+'.git')
        require(local_pin(repo,path)==pin,'本机接收端已替换或配置有变化，请重新登记。')
        return selected, path.as_posix()
    return selected, repo.urls(selected['name'])[1][0]


def contact(repo, selected, url, auth, args, *, timeout=20, isolated=False):
    env=dict(GIT_ALLOW_PROTOCOL='file' if selected['local'] else 'https',
             GCM_INTERACTIVE='never', GCM_GUI_PROMPT='0', GIT_TERMINAL_PROMPT='0')
    flags=['-c','http.followRedirects=false','-c','http.sslVerify=true',
           '-c','credential.interactive=false','-c','push.followTags=false',
           '-c','push.autoSetupRemote=false','-c','push.gpgSign=false']
    if auth:
        require(not selected['local'], '该目标不使用网络凭据。')
        # Explicitly requested, non-interactive Git Credential Manager. Credentials never pass through the app.
        flags+=['-c','credential.helper=manager']
        for key in ('USERPROFILE','LOCALAPPDATA','APPDATA','HOMEPATH','HOMEDRIVE'):
            if key in os.environ:
                env[key]=os.environ[key]
    return repo.run(*flags,*args,extra=env,timeout=timeout,config=isolated)


def read_remote(repo, address):
    # Use the verified fetch address outside the worktree, ignoring project helpers and rewrites.
    url = 'https://' + address
    raw = contact(repo, {'local':False}, url, True, ['ls-remote','--refs','--heads','--',url],
                  timeout=18, isolated=True)
    if len(raw) > 2*1024*1024:
        raise ValueError()
    rows = {}
    for line in raw.decode('utf-8').splitlines():
        oid, ref = line.split('\t')
        if (not git.oid(oid) or not oid.strip('0') or not ref.startswith('refs/heads/')
                or not repo.readable(ref) or ref in rows):
            raise ValueError()
        rows[ref] = oid
    return dict(at=git.now(), branches=[dict(name=ref[11:], id=oid) for ref, oid in rows.items()])


def refresh_branches(server, cmd):
    from concurrent.futures import ThreadPoolExecutor

    pid = cmd.get('project')
    targets = cmd.get('remotes')
    require(set(cmd)=={'project','remotes'} and isinstance(pid,str) and not pid.startswith('LINK-')
            and isinstance(targets,dict) and targets, '请选择本机项目的远端。')
    repo = git.Repository(git.project_root(server.db, pid), viewer=True)
    for name, address in targets.items():
        require(git.valid_ref(name) and '/' not in name and address and repo.fetch_address(name)==address,
                '远端地址已变化或不受支持，请刷新本机记录。')

    def refresh(item):
        name, address = item
        key = (pid, name, address)
        try:
            result = read_remote(repo, address)
        except (OSError, ValueError):
            result = dict(server.remote_heads.get(key, {}), failed=True)
        server.remote_heads[key] = result

    require(server.remote_lock.acquire(False), '已有远端查询正在进行，请稍后刷新本机记录。')
    try:
        with ThreadPoolExecutor(max_workers=3) as pool:
            list(pool.map(refresh, targets.items()))
    finally:
        server.remote_lock.release()


def heads(repo, selected, url, auth, width):
    try:
        raw=contact(repo, selected, url, auth, ['ls-remote','--refs','--heads','--',url],timeout=18)
        require(len(raw) <= 2*1024*1024, '远端分支数量过多，已停止。')
        return push_refs.parse_heads(raw,width)
    except (git.Unavailable, ValueError):
        raise store.StoreError('blocked', '无法核对分支。请检查接收端、连接或已有访问权。不会自动登录或推送。') from None


def send(repo, selected, url, auth, source, ref):
    require(git.oid(source) and ref.startswith('refs/heads/codex/') and git.valid_ref(ref),
            '请选择已核对的来源和 codex/ 目标分支。')
    require(selected['local'] or auth, '此目标尚未选择使用已有 Git 身份。')
    spec = source + ':' + ref
    # One object and one explicit ref only. No force, tags, branch deletion, upstream edit or implicit remote.
    raw=contact(repo,selected,url,auth,['push','--porcelain','--atomic','--no-follow-tags',
                    '--recurse-submodules=no','--',url,spec],timeout=60)
    updates = [row.split(b'\t') for row in raw.splitlines() if b'\t' in row]
    require(len(updates)==1 and len(updates[0])==3 and updates[0][0] in (b'*',b' ',b'=')
            and updates[0][1].endswith(b':'+ref.encode('ascii')),
            '未取得唯一的目标回执。请先读取目标分支，勿重复推送。')
    return 'same' if updates[0][0]==b'=' else 'sent'
