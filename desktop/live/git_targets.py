"""Refresh only the user-selected remote branch listings."""
import os

import git_workspace as git
from git_inventory import require


def contact(repo, url):
    env = dict(GIT_ALLOW_PROTOCOL='https', GCM_INTERACTIVE='never',
               GCM_GUI_PROMPT='0', GIT_TERMINAL_PROMPT='0')
    for key in ('USERPROFILE','LOCALAPPDATA','APPDATA','HOMEPATH','HOMEDRIVE'):
        if key in os.environ:
            env[key] = os.environ[key]
    return repo.run('-c','http.followRedirects=false','-c','http.sslVerify=true',
                    '-c','credential.interactive=false','-c','credential.helper=manager',
                    'ls-remote','--refs','--heads','--',url,extra=env,timeout=18,config=True)


def read_remote(repo, address):
    # Use the verified fetch address outside the worktree, ignoring project helpers and rewrites.
    url = 'https://' + address
    raw = contact(repo, url)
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
