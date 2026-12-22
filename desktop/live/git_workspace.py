"""Bounded local Git inspection. Never discover through a registered folder's parent."""
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import re
import stat
import subprocess

import local_folder
import remote_display
import store
import tracking_state


class Unavailable(ValueError):
    """Messages may be shown to the operator. Never interpolate Git output."""


def now():
    return datetime.now(timezone.utc).isoformat()


def project_root(db, project_id, *, viewer=False):
    if not isinstance(project_id, str) or not project_id:
        raise Unavailable("请从已登记项目进入。")
    with closing(store._connect(db, readonly=True)) as connection:
        if viewer and project_id.startswith('LINK-'):
            import project_links
            link = next(iter(project_links.entries(connection, project_id)), None)
            if link:
                with project_links.source(db, link['root'], link['runtime'], link):
                    return Path(local_folder.folder(link['root']))
        row = store._require(connection, 'projects', id=project_id)
        if row['status'] == 'trashed':
            raise Unavailable('项目在回收站，请先恢复项目。')
        return Path(local_folder.folder(row['root']))


def _plain(item, directory=False, optional=False):
    try:
        meta = item.lstat()
    except FileNotFoundError:
        if optional:
            return False
        raise Unavailable("仓库元数据不完整。") from None
    if (not (stat.S_ISDIR if directory else stat.S_ISREG)(meta.st_mode)
            or getattr(meta, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise Unavailable("仅支持项目内的普通 Git 工作树。链接和外部工作树需单独核对。")
    return True


def _exe(root):
    for where in os.get_exec_path():
        folder = Path(where.strip('"'))
        if not folder.is_absolute() or '.private' in str(folder).casefold() or folder.is_relative_to(root):
            continue
        if os.name == 'nt' and not re.fullmatch('[a-zA-Z]:', folder.drive):
            continue
        path = folder / ('git.exe' if os.name == 'nt' else 'git')
        if path.is_file() and not path.resolve().is_relative_to(root):
            return str(path)
    raise Unavailable("未找到可用的本机 Git，可以继续记录任务。")


def command_env():
    keys = ('SYSTEMROOT', 'WINDIR', 'COMSPEC', 'TEMP', 'TMP', 'PATH', 'PATHEXT')
    env = {k:os.environ[k] for k in keys if k in os.environ}
    env.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull,
               GIT_OPTIONAL_LOCKS='0', GIT_NO_LAZY_FETCH='1', GIT_NO_REPLACE_OBJECTS='1',
               GIT_TERMINAL_PROMPT='0', GIT_ATTR_NOSYSTEM='1', GIT_PROTOCOL_FROM_USER='0',
               GIT_ALLOW_PROTOCOL='', GCM_INTERACTIVE='Never', LC_ALL='C')
    return env


def valid_ref(ref):
    return (isinstance(ref, str) and re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9._/-]{0,200}', ref)
            and not any(t in ref.casefold() for t in ('..', '.private', '//', '/.', 'ghp_', 'github_pat_'))
            and all(not part.endswith(('.', '.lock')) for part in ref.split('/')) and not ref.endswith('/'))


def oid(value):
    return bool(re.fullmatch(r'(?:[0-9a-f]{40}|[0-9a-f]{64})', value))


SCOPE = ('--', '.', ':(exclude,icase,glob)**/.private', ':(exclude,icase,glob)**/.private/**')
PAGE = 30


class Repository:
    def __init__(self, root, *, viewer=False):
        self.viewer = viewer
        self.root = root
        self.meta = root / '.git'
        self.exe = _exe(root)
        _plain(self.meta, True)
        _plain(self.meta / 'config')
        _plain(self.meta / 'HEAD')
        for folder in ('objects', 'refs', 'refs/heads', 'refs/remotes', 'objects/info', 'objects/pack'):
            _plain(self.meta / folder, True, True)
        for path in ('packed-refs', 'index', 'shallow'):
            _plain(self.meta / path, optional=True)
        for entry in ('commondir', 'objects/info/alternates', 'objects/info/http-alternates', 'config.worktree'):
            if _plain(self.meta / entry, optional=True):
                raise Unavailable("仓库引用了额外目录或工作树配置，请先核对读取范围。")
        # Inspect only the file in the designated root. Do not follow includes.
        if (self.meta / 'config').stat().st_size > 512 * 1024:
            raise Unavailable("Git 本地配置过大，已停止读取。")
        scope = ('config', '--file', str(self.meta / 'config'), '--no-includes', '--null')
        # Detect unsupported settings by key only. Do not request header, credential or user values.
        data = self.run(*scope, '--name-only', '--list', config=True)
        self.settings = {}
        for key in data.split(b'\0'):
            if not key:
                continue
            name = key.decode('utf-8')
            lower = name.lower()
            if lower.startswith(('include.', 'includeif.', 'url.', 'extensions.worktreeconfig',
                                 'core.worktree', 'core.alternaterefscommand', 'core.gitproxy')):
                raise Unavailable("本地仓库包含外部路径或地址重写规则，请先在 Git 中核对。")
            if lower.startswith(('remote.', 'branch.', 'core.', 'extensions.', 'filter.', 'diff.', 'commit.', 'gpg.')):
                self.settings.setdefault(name, [])
            for prefix in ('http.', 'credential.', 'protocol.', 'transfer.', 'push.', 'receive.', 'submodule.'):
                if lower.startswith(prefix):
                    self.settings[prefix] = []
        visible = r'^(remote[.].+[.](fetch|url|pushurl)|branch[.].+[.](remote|merge)|core[.]bare|commit[.]gpgsign)$'
        for row in self.run(*scope, '--get-regexp', visible, config=True, allowed=(0,1)).split(b'\0'):
            if not row:
                continue
            raw, _, value = row.partition(b'\n')
            name = raw.decode('utf-8')
            if name not in self.settings:
                raise Unavailable("Git 配置在读取期间改变，请刷新。")
            text = value.decode('utf-8')
            if name.startswith('remote.') and name.endswith(('.url','.pushurl')) and not remote_display.public_remote(text):
                text = ''
            self.settings[name].append(text)
        if self.settings.get('core.bare', ['false'])[-1].lower() in ('true','1','yes','on'):
            raise Unavailable("当前目录不是普通 Git 工作树。")

    def run(self, *args, config=False, allowed=(0,), data=None, extra=None, timeout=6):
        env = command_env()
        if extra:
            env.update(extra)
        command = [self.exe, '--no-pager', '--no-optional-locks', '--no-replace-objects',
                   '-c', 'core.fsmonitor=false', '-c', 'core.hooksPath='+os.devnull,
                   '-c', 'maintenance.auto=false', '-c', 'gc.auto=0',
                   '-c', 'core.untrackedCache=false', '-c', 'submodule.recurse=false',
                   '-c', 'credential.helper=']
        if not config:
            command += ['--git-dir='+str(self.meta), '--work-tree='+str(self.root)]
        try:
            result = subprocess.run([*command,*args], input=data, stdin=subprocess.DEVNULL if data is None else None,
                                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env,
                                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                                    cwd=Path(self.exe).parent if config else self.root, timeout=timeout)
        except (OSError, subprocess.TimeoutExpired):
            raise Unavailable("Git 未按时返回，需重新核对当前状态。") from None
        if result.returncode not in allowed:
            raise Unavailable("Git 未能核对当前记录，请检查仓库状态与访问范围。")
        return result.stdout

    def text(self, *args, **kwargs):
        return self.run(*args, **kwargs).decode('utf-8').rstrip('\r\n')

    def readable(self, ref):
        # Allow multilingual display names without changing the write-side ref policy.
        if self.viewer:
            ref = ''.join('x' if not c.isascii() and c.isalnum() else c for c in ref)
        return valid_ref(ref)

    def reference(self, name):
        if not self.readable(name):
            raise Unavailable("分支名称不在可核对范围内。")
        current = self.meta
        for segment in name.split('/')[:-1]:
            current = current / segment
            if not _plain(current, True, True):
                break
        else:
            _plain(self.meta / name, optional=True)
        value = self.text('rev-parse', '--verify', '--quiet', name+'^{commit}', allowed=(0,1))
        if value and not oid(value):
            raise Unavailable("本地提交摘要异常。")
        return value or None

    def head(self):
        raw = (self.meta / 'HEAD').read_text(encoding='utf-8').strip()
        if oid(raw):
            return None, self.reference('HEAD')
        if not raw.startswith('ref: refs/heads/') or not self.readable(raw[16:]):
            raise Unavailable("当前分支引用不受支持。")
        return raw[16:], self.reference(raw[5:])

    def names(self):
        return sorted({key[7:].rsplit('.', 1)[0] for key in self.settings
                       if key.startswith('remote.') and key.count('.') >= 2})

    def urls(self, name):
        fetch = self.settings.get('remote.'+name+'.url', [])
        return fetch, self.settings.get('remote.'+name+'.pushurl', fetch)

    def fetch_address(self, name):
        urls, _ = self.urls(name)
        if len(urls) == 1 and urls[0].startswith('https://') and '..' not in urls[0] and '.private' not in urls[0].lower():
            return remote_display.public_remote(urls[0])

    def branches(self, result, details):
        fmt = '%(refname)%00%(objectname)%00%(symref)'
        if details:
            fmt += '%00%(committerdate:iso-strict)%00%(upstream)%00%(upstream:track,nobracket)%00%(subject)'
        roots = ('refs/heads', 'refs/remotes')
        order = ('--sort=-committerdate',) if details else ()
        raw = self.text('for-each-ref', *order, '--format='+fmt, *roots)
        heads = []
        for line in raw.split('\n') if raw else ():
            ref, commit, alias, *meta = line.split('\0')
            if alias or not self.readable(ref) or not oid(commit):
                continue
            local = ref.startswith('refs/heads/')
            name = ref.split('/', 2)[2]
            row = dict(ref=ref, name=name, local=local, id=commit, current=local and name==result['branch'])
            if details:
                at, upstream, track, subject = meta
                row.update(at=at, subject=subject[:180], track=track,
                           upstream=upstream.split('/', 2)[-1] if self.readable(upstream) else None)
            heads.append(row)
        count = sum(row['local'] for row in heads)
        result.update(local=count, remote=len(heads)-count)
        if details:
            result['branches'] = sorted(heads, key=lambda r:not r['current'])
            if result['head'] and not (self.meta/'shallow').exists():
                merged = set(self.text('for-each-ref', '--merged='+result['head'],
                                       '--format=%(refname)', *roots).splitlines())
                for row in heads:
                    row['unique'] = row['ref'] not in merged

    def history(self, result, ref, offset, commit):
        head = result['head']
        if ref:
            head = next((r['id'] for r in result['branches'] if r['ref']==ref), None)
            if not head:
                raise Unavailable('分支已变化，请重新选择分支。')
        if not head:
            return
        raw = self.text('log', '-'+str(PAGE+1), '--skip='+str(offset), '-z', '--no-show-signature',
                        '--format=%H%x00%cI%x00%s', head, '--').removesuffix('\0').split('\0')
        rows = [dict(id=h,at=t,subject=s[:180]) for h,t,s in zip(*[iter(raw)]*3)]
        result.update(commits=rows[:PAGE], more=len(rows)>PAGE, offset=offset)
        if commit:
            if not any(c['id']==commit for c in rows[:PAGE]):
                raise Unavailable('提交列表已变化，请刷新后重选。')
            body = self.text('show', '--no-patch', '--no-show-signature', '--format=%B', commit, '--')
            paths = self.run('diff-tree','--root','--first-parent','-m','-r','--no-commit-id',
                             '--name-status','--no-renames','-z',commit,*SCOPE).decode().split('\0')
            result['detail'] = dict(body=body[:12000], changes=list(zip(paths[::2],paths[1::2]))[:300],
                                    limited=len(body)>12000 or len(paths)>601)

    def patch(self, result, token):
        import git_inventory as inventory
        row = next((f for f in result.get('files', []) if f.get('token')==token), None)
        if not row:
            raise Unavailable('文件状态已变化，请刷新后重新选择。')
        name = row['name']
        if not inventory.safe_name(name) or row['conflict'] or row.get('original') and not inventory.safe_name(row['original']):
            raise Unavailable('此路径或冲突文件不提供内容预览，请在本地核对。')
        path = self.root
        for part in name.split('/')[:-1]:
            path = path/part
            if not _plain(path, True, True):
                break
        path = self.root/name
        if _plain(path, optional=True) and (path.stat().st_size > 1024*1024 or path.stat().st_nlink!=1):
            raise Unavailable('大文件或链接不提供预览。')
        if row['status']=='??':
            raw = path.read_bytes()
        else:
            flags = ('--no-ext-diff','--no-textconv','--ignore-submodules=all','--no-color',
                     '--no-renames','--no-relative')
            paths = ('--', ':(literal)'+name)
            staged = paths
            if row.get('original'):
                flags = (*flags, '--find-renames')
                staged = (*paths, ':(literal)'+row['original'])
            raw = b''
            if row['status'][0]!=' ':
                raw += '已暂存\n'.encode()+self.run('diff','--cached',*flags,*staged)
            if row['status'][1]!=' ':
                raw += '未暂存\n'.encode()+self.run('diff',*flags,*paths)
        try:
            text = inventory.safe_body(raw).decode()
            result['patch'] = text[:50000]
            result['limited'] = len(text)>50000
        except (store.StoreError, UnicodeError):
            raise Unavailable('大文件、二进制或可能包含敏感信息的内容不提供预览。') from None

    def summary(self, result, *, viewer=False, details=False, brief=False):
        """Aggregate locally. Only the explicit viewer detail request includes relative names."""
        from git_changes import parse_status
        head = result['head']
        try:
            if head and not (brief or details):
                raw = self.text('log', '-1', '-z', '--no-show-signature',
                                '--format=%H%x00%cI%x00%s', head, '--').removesuffix('\0').split('\0')
                commits = [dict(id=h, at=t, subject=s[:180]) for h,t,s in zip(*[iter(raw)]*3)]
                if commits and commits[0]['id'] == head:
                    result['subject'] = commits[0]['subject']
                    if viewer:
                        result['commits'] = commits
            if any(k.lower().startswith(('filter.', 'diff.', 'core.attributesfile', 'core.excludesfile',
                    'core.sparsecheckout', 'core.fsmonitor', 'extensions.partialclone')) for k in self.settings):
                return
            rows = parse_status(self.run('status', '--porcelain=v1', '-z', '--renames' if viewer else '--no-renames',
                                '--untracked-files=all', '--ignore-submodules=all', *SCOPE, timeout=4))
            if self.head() != (result['branch'], head):
                return
            result['changed'] = len(rows)
            if not viewer or brief:
                return
            counts = dict(staged=0, unstaged=0, untracked=0, conflicts=0)
            for row in rows:
                if row['conflict']:
                    counts['conflicts'] += 1
                elif row['x'] == '?':
                    counts['untracked'] += 1
                else:
                    counts['staged'] += row['staged']
                    counts['unstaged'] += row['y'] != ' '
            result['counts'] = counts
            if details:
                result['files'] = [dict(name=r['path'], conflict=r['conflict'], status=r['x']+r['y'],
                                        original=r['original'], token=hashlib.sha256(
                                            (str(head)+'\0'+r['x']+r['y']+r['path']).encode()).hexdigest())
                                   for r in rows[:300]]
            if not head or counts['conflicts'] or len(rows) > 300:
                return
            diff = self.run('diff', '--numstat', '-z', '--find-renames', '--no-ext-diff', '--no-textconv',
                            '--ignore-submodules=all', head, *SCOPE, timeout=4)
            stats = {}
            parts = iter(diff.decode('utf-8').split('\0'))
            for line in parts:
                if line:
                    added, removed, path = line.split('\t', 2)
                    if not path:
                        next(parts, None)
                        path = next(parts, None)
                    if path and added.isdecimal() and removed.isdecimal():
                        stats[path] = [int(added), int(removed)]
            if self.head() == (result['branch'], head):
                result['lines'] = [sum(v[i] for v in stats.values()) for i in (0,1)]
                for item in result.get('files', []):
                    item['lines'] = stats.get(item['name'])
        except (Unavailable, ValueError, UnicodeError):
            pass  # A missing count must never be displayed as a clean tree.

    def inspect(self):
        branch, head = self.head()
        prefix = 'branch.'+str(branch)+'.'
        remote = self.settings.get(prefix+'remote', [None])[-1] if branch else None
        merge = self.settings.get(prefix+'merge', [None])[-1] if remote else None
        name = merge[11:] if merge and merge.startswith('refs/heads/') and self.readable(merge[11:]) else None
        safe = lambda value: bool(valid_ref(value) and '/' not in value)
        upstream = remote+'/'+name if safe(remote) and name else None
        recorded = None
        remotes = []
        for key in self.names():
            if not safe(key):
                remotes.append(dict(name=None, fetch=None, push=None, recorded=None))
                continue
            fetch, push = self.urls(key)
            target = name if remote == key else branch
            # Only compare a configured, standard refspec. Other layouts are left unknown.
            spec = self.settings.get('remote.'+key+'.fetch', [])
            standard = any(value.lstrip('+') == 'refs/heads/*:refs/remotes/'+key+'/*' for value in spec)
            rid = self.reference('refs/remotes/'+key+'/'+target) if target and standard else None
            if remote == key and upstream:
                recorded = rid
            remotes.append(dict(name=key, fetch=remote_display.public_remote(fetch[0]) if len(fetch)==1 else None,
                                push=remote_display.public_remote(push[0]) if len(push)==1 else None,
                                destinations=len(push), recorded=rid, ref=target, tracking=bool(upstream and key==remote)))
        counts = None
        if head and recorded and recorded!=head:
            try:
                counts = self.text('rev-list', '--left-right', '--count', head+'...'+recorded, '--')
            except Unavailable:
                pass
        rel = tracking_state.relation(head, upstream, recorded, counts)
        if self.head() != (branch, head):
            raise Unavailable("核对时分支发生变化，请重新读取。")
        return dict(state='repository', branch=branch, head=head, upstream=upstream, tracking=rel,
                    remotes=remotes, checked=None)


def describe(db, project_id, *, viewer=False, details=False, brief=False,
             ref='', offset=0, commit='', file=''):
    at = now()
    try:
        root = project_root(db, project_id, viewer=viewer)
        if not _plain(root / '.git', directory=True, optional=True):
            return dict(project=project_id, state='directory', captured=at,
                        message='项目根目录内没有独立的 Git 工作树。若它是子目录，范围仅限当前文件夹，未查找上级仓库。')
        repo = Repository(root, viewer=viewer)
        result = repo.inspect()
        if viewer and not file:
            repo.branches(result, details)
            if details:
                for remote in result['remotes']:
                    remote['refreshable'] = bool(remote['name'] and repo.fetch_address(remote['name']))
                repo.history(result, ref, offset, commit)
        if not commit:
            repo.summary(result, viewer=viewer, details=viewer and details, brief=brief)
        if file:
            repo.patch(result, file)
        if repo.head() != (result['branch'], result['head']):
            raise Unavailable('当前分支已变化，请刷新。')
        if brief:
            result = {k:result[k] for k in ('state','branch','local','changed') if k in result}
        if file or commit:
            result = {k:result[k] for k in ('state','patch','limited','detail') if k in result}
        return dict(project=project_id, captured=now(), **result)
    except Unavailable as exc:
        return dict(project=project_id, state='blocked', message=str(exc), captured=at)
    except store.StoreError:
        raise
    except (OSError, UnicodeError, ValueError):
        return dict(project=project_id, state='blocked', message='请核对本机项目和 Git 读取范围。', captured=at)
