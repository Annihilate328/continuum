"""Local worktree inventory, evidence binding and selective Git review for this application."""
from contextlib import closing
import difflib
import hashlib
import json
import re

import change_scope
import git_changes
import git_batch
import git_workspace as git
import quality
import source_manifest
import store
import workspaces as ws

PRIVATE = re.compile(rb'(?i)(?:[a-z]:[\\/](?:users|continuum)[\\/]|(?:sk-|gh[pousr]_|github_pat_)[A-Za-z0-9_-]{18,}|'
                     rb'-----BEGIN [A-Z ]*PRIVATE KEY-----|[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}|'
                     rb'https?://[^/\s]{1,160}:[^/\s]{1,160}@|(?:password|api[_-]?key|access[_-]?token)\s*[:=]\s*["\x27][^"\x27]{8,}["\x27])')
PROTECTED = re.compile(r'(?i)(?:^|[./_-])(?:private|keys?|credentials?|secrets?|passwords?|keystore|token|\.env)(?:$|[./_-])')
PUBLIC = ('.gitignore','.gitattributes','README.md','skills','tests','tools','desktop')
DENY = (':(exclude,icase,glob)**/.private', ':(exclude,icase,glob)**/.private/**',
        ':(exclude,icase,glob)**/node_modules/**', ':(exclude,icase,glob)**/__pycache__/**',
        ':(exclude,glob)**/.*/**', ':(exclude,icase,glob)**/records/**', ':(exclude,icase,glob)**/backups/**',
        ':(exclude,icase,glob)**/*.db', ':(exclude,icase,glob)**/*.db-*', ':(exclude,icase,glob)**/*.zip')


def require(condition, message):
    if not condition:
        raise store.StoreError('blocked', message)


def digest(body):
    return hashlib.sha256(body).hexdigest()


def fingerprint(value):
    return digest(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',',':')).encode())


def repository(db, project):
    root = git.project_root(db, project)
    require(root == ws.ROOT, "此项目尚未开通变更审查。只读的仓库概况仍可使用。")
    repo = git.Repository(root)
    require(not any(k.lower().startswith(('filter.', 'diff.', 'core.attributesfile', 'core.excludesfile',
                'core.sparsecheckout', 'core.fsmonitor', 'extensions.partialclone')) for k in repo.settings),
            "存在自定义过滤器或特殊工作树配置，请在 Git 中核对。")
    require(not any((repo.meta / k).exists() for k in ('index.lock','MERGE_HEAD','rebase-apply','rebase-merge',
            'CHERRY_PICK_HEAD','REVERT_HEAD','sequencer','BISECT_LOG')), "Git 有在途操作，请先核对。")
    return repo


def payload_names():
    # The runtime list is an explicit source boundary, not permission to publish the entire tree.
    import portable
    names = {'desktop/live/'+k+'.py' for k in portable.MODULES}
    for value,_ in portable.WEB.values():
        if value=='../icons.js':
            names.add('desktop/icons.js')
        elif re.fullmatch(r'[a-z][a-z0-9_]*\.(?:js|css|html)',value):
            names.add('desktop/live/'+value)
    return names | {'desktop/live/start.cmd','desktop/live/LOCAL.md','desktop/live/portable.py',
                    'desktop/live/verify_source.py','.gitignore'}


def safe_name(path):
    return (isinstance(path,str) and len(path)<220 and '..' not in path and
            not PROTECTED.search(path) and '.private' not in path.casefold()
            and not re.search(r'[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069:|\\]',path)
            and (path in ('.gitattributes','.gitignore') or all(not v.startswith('.') for v in path.split('/')))
            and all(part not in ('','.','..') and part==part.rstrip(' .') for part in path.split('/')))


def safe_body(raw):
    require(len(raw)<=ws.MAX_BYTES and b'\x00' not in raw and not PRIVATE.search(raw),
            "包含本机标识、疑似凭据、二进制或超长内容，不能在此提交。")
    raw.decode('utf-8')
    return raw


def current(path, names):
    require(safe_name(path) and path in names, "超出可查看的程序文件范围。")
    src = ws.ROOT / path
    ws.directory(src.parent)
    return safe_body(ws.read(src))


def local_data_rule(repo, head, body):
    """Only the single anchored ignore rule can accompany the program."""
    if not head:
        return False
    old=previous(repo,'.gitignore',head)
    rule=b'/records/live/\n'
    return (bool(old) and old.endswith(b'\n') and rule.rstrip() not in old.splitlines()
            and source_manifest.normalize(body)==old+rule)


def source_index(repo, head, names, rows):
    # A missing/unsafe path is never treated as an unchanged file.
    try:
        raw={name:current(name,names) for name in sorted(names)}
        require(source_manifest.normalize(raw['.gitignore']).endswith(b'/records/live/\n'),
                "请核对运行数据隔离规则。")
        for row in rows:
            if row['path'] in names and row['selectable']:
                require(row['current']==digest(raw[row['path']]),"文件已经变化。")
        rest=names-{r['path'] for r in rows}
        require(head,"请先核对本机提交。")
        if rest:
            tracked=repo.run('ls-tree','-z',head,'--',*sorted(rest))
            found=set()
            for item in tracked.split(b'\x00'):
                if not item:
                    continue
                meta,_,file=item.partition(b'\t')
                key=file.decode('utf-8')
                require(key in rest,"源码路径不一致。")
                value=source_manifest.normalize(raw[key])
                digest_name='sha256' if len(head)==64 else 'sha1'
                blob=hashlib.new(digest_name,b'blob '+str(len(value)).encode()+b'\0'+value).hexdigest()
                require(meta==b'100644 blob '+blob.encode(),"已跟踪源码与基准不一致。")
                found.add(key)
            require(found==rest,"存在未列入 Git 的必要文件。")
        result=source_manifest.index(raw)
        return dict(paths=[r['path'] for r in result['files']],sha256=result['sha256'],bytes=result['bytes'])
    except (ValueError,OSError):
        return None


def evidence(db, project, receipt):
    if receipt is None:
        return {},None
    require(type(receipt) is int and 0<receipt<2**53, "请选择有效的交付编号。")
    with closing(store._connect(db, readonly=True)) as conn:
        def lookup(kind):
            return [store._event(row) for row in conn.execute(
                'SELECT * FROM events WHERE project_id=? AND kind=? ORDER BY id',(project,kind))]
        goal = next((row for row in lookup('goal.delivered') if row['id']==receipt),None)
        require(goal and goal['source'] in ('Continuum · 单次自动执行','本机管理台 · 协作决定'), "未找到本项目的交付凭据。")
        data = goal['evidence']
        reviews = [e for e in lookup('roadmap.verified') if e['id']>receipt and
                   e['evidence'].get('receipt')==receipt and e['evidence'].get('workflow')==data['workflow']
                   and e['evidence'].get('sha256')==data['sha256'] and e['source']==e['task_id']+' · 主控核实']
        require(len(reviews)<=1,"交付凭据存在重复关联。")
        review = reviews[0] if reviews else None
        versions = [e for e in lookup('quality.version') if review and e['source']==quality.SOURCE and
                    e['evidence'].get('receipt')==review['id'] and e['evidence'].get('workflow')==data['workflow']
                    and e['task_id']==review['task_id'] and e['id']>review['id']]
    require(len(versions)<=1,"版本关联不唯一。")
    expected = {f['path']:f['after'] for f in data['files']}
    require(expected and len(expected)==len(data['files'])==len(data['checks'])
            and expected=={c['path']:c['sha256'] for c in data['checks']}, "交付文件无法对应分支检查。")
    info=dict(id=receipt,task=review['task_id'] if review else goal['task_id'],execution=goal['task_id'],
              review=review and review['id'],version=None,tests=[],checked=len(data['checks']))
    if versions:
        v=versions[0]
        result=quality.inspect(db,v['id'])
        require(all(result[k] for k in ('reviewed','verified','backup')), "请先核对版本记录。")
        full={'desktop/live/'+f['path']:f['after'] for f in result['files']}
        require(all(full.get(p)==sig for p,sig in expected.items()),"验收版本与分支文件不符。")
        expected=full
        info.update(version=v['id'],tests=v['evidence']['tests'])
    return expected,info

def pins(repo):
    files = {}
    for name in ('config','HEAD','index'):
        f=repo.meta / name
        if git._plain(f,optional=True):
            files[name]=digest(f.read_bytes())
    branch,head=repo.head()
    return dict(head=head,branch=branch,meta=files)


def status(repo):
    # Positive roots avoid local ledgers, chat state, hooks and build outputs.
    output=repo.run('status','--porcelain=v1','-z','--untracked-files=all',
                    '--ignore-submodules=all','--',*PUBLIC,*DENY,timeout=15)
    require(len(output)<=4*1024*1024,"变更太多，先在本机 Git 中核对。")
    return git_changes.parse_status(output)


def inventory(db, project, receipt=None):
    repo=repository(db,project)
    before=pins(repo)
    expected,info=evidence(db, project, receipt)
    choices=payload_names()
    rows=[]
    suppressed=0
    changes=status(repo)
    for row in changes:
        path=row['path']
        if not safe_name(path) or row['original'] and not safe_name(row['original']):
            suppressed+=1
            continue
        row.update(current=None,size=None,allowed=False,delivered=path in expected)
        if path in choices and row['y'] in ('?','M') and not row['original'] and not row['staged'] and not row['conflict']:
            try:
                body=current(path,choices)
                if path=='.gitignore' and not local_data_rule(repo,before['head'],body):
                    raise ValueError('超出允许的忽略规则')
                row.update(current=digest(body),size=len(body),allowed=True)
            except (OSError,ValueError,UnicodeError):
                pass
        rows.append(row)
    categories=change_scope.classify(rows,expected)
    for row,cat in zip(rows,categories):
        row['category']=cat
        row['selectable']=row['allowed'] and cat in ('matched','other')
    source=source_index(repo,before['head'],choices,rows)
    require(pins(repo)==before,"Git 记录正在变化，请重新读取。")
    return dict(project=project,receipt=info,branch=before['branch'],head=before['head'],rows=rows,source=source,
                staged=sum(1 for r in changes if r['staged']),conflicts=sum(1 for r in changes if r['conflict']),
                suppressed=suppressed,workspace=fingerprint(before),captured=git.now(),
                untracked=sum(1 for r in rows if r['x']=='?' and r['path'].startswith('desktop/live/')))


def verify_files(repo, tree, files):
    """Verify the entire approved tree subset, with bounded subprocesses and output."""
    permitted=payload_names()
    require(git.oid(tree) and 1<=len(files)<=240,"请核对提交的文件数量和版本。")
    receipts={}
    for f in files:
        path=f['path']
        require(path in permitted and safe_name(path) and path not in receipts and
                type(f['bytes']) is int and 0<f['bytes']<=ws.MAX_BYTES, "发现未获准或重复的文件。")
        receipts[path]=f
    names=sorted(receipts)
    entries=[]
    # Keep even the Windows command line short at the maximum supported path length.
    for start in range(0,len(names),100):
        batch=names[start:start+100]
        raw=repo.run('ls-tree','-l','-z',tree,'--',*batch)
        found=set()
        for line in raw.split(b'\0'):
            if not line:
                continue
            header,_,key=line.partition(b'\t')
            path=key.decode('utf-8')
            parts=header.decode('ascii').split()
            require(path in batch and path not in found and len(parts)==4
                    and parts[:2]==['100644','blob'] and git.oid(parts[2])
                    and len(parts[2])==len(tree) and parts[3]==str(receipts[path]['bytes']),
                    "提交树中的文件名称、类型或大小与清单不一致。")
            found.add(path)
            entries.append(dict(receipts[path],oid=parts[2]))
        require(found==set(batch),"提交树缺少已确认文件。")
    # Check the actual content, including repeated blobs. Never decode or log payloads.
    for start in range(0,len(entries),32):
        batch=entries[start:start+32]
        query=''.join(f['oid']+'\n' for f in batch).encode('ascii')
        raw=repo.run('cat-file','--batch',data=query,timeout=16)
        try:
            git_batch.validate(raw,batch,len(tree))
        except ValueError:
            raise store.StoreError('blocked','Git 文件对象与确认清单不符。') from None


def previous(repo, path, head):
    entry=repo.run('ls-tree','-z',head,'--',path)
    if not entry:
        return b''
    meta,_,raw=entry.rstrip(b'\x00').partition(b'\t')
    parts=meta.decode('ascii').split()
    require(raw.decode('utf-8')==path and len(parts)==3 and parts[0]=='100644' and parts[1]=='blob'
            and git.oid(parts[2]),"不支持链接、可执行位变化或子模块。")
    require(int(repo.text('cat-file','-s',parts[2]))<=ws.MAX_BYTES,"原文件过大，无法安全展示。")
    return safe_body(repo.run('cat-file','blob',parts[2]))


def diff(db, project, path, sha):
    repo=repository(db,project)
    raw=current(path,payload_names())
    require(sha==digest(raw),"选中文件已变化，请重新读取后核对。")
    _,head=repo.head()
    require(head,"尚未有可核对的基础提交。")
    old=previous(repo,path,head)
    if path=='.gitignore':
        require(local_data_rule(repo,head,raw),"仅可核对本机运行数据的忽略规则。")
    new=source_manifest.normalize(raw)
    delta=list(difflib.unified_diff(old.decode().splitlines(True),new.decode().splitlines(True),
               'a/'+path if old else '/dev/null','b/'+path,n=3))
    return dict(project=project,path=path,sha=sha,content=''.join(delta),
                added=sum(row.startswith('+') for row in delta[2:]),
                deleted=sum(row.startswith('-') for row in delta[2:]),normalized=raw!=new)
