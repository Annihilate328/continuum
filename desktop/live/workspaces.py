"""Per-attempt project copies and Windows write-boundary checks for local development."""
import hashlib
import os
import tempfile
import re
import stat
import sys
from dataclasses import dataclass
from pathlib import Path

from oversight import require

ROOT=Path(__file__).resolve().parents[2]
VERSION = '1.5'
PORT = 18776
BINDING = b'trial-1.5-r4-'
MANAGED = ROOT.name.casefold() == 'continuum.app'
DATA = (ROOT.parent if MANAGED else ROOT) / 'records'
SCRATCH = DATA / 'live/work'
PROBE='desktop/live/jobs.py'
MAX_BYTES=1024*1024


def digest(raw):
    return None if raw is None else hashlib.sha256(raw).hexdigest()


def safe(path,*,directory=False,limit=MAX_BYTES):
    info=path.lstat()
    require(not stat.S_ISLNK(info.st_mode) and
            not getattr(info,'st_file_attributes',0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
            '工作副本不允许符号链接或重解析点')
    if directory:
        require(stat.S_ISDIR(info.st_mode),'需要普通目录')
    else:
        require(stat.S_ISREG(info.st_mode) and info.st_nlink==1 and 0<info.st_size<=limit,
                '需要大小在限制内的非空普通文件，禁止硬链接')
    return info


def binding(slot, records):
    """A trial never adopts the unprefixed binding of a stable installation."""
    safe(slot, directory=True)
    safe(records, directory=True)
    for part in (slot, records):
        safe(part / '.binding', limit=len(BINDING)+32)
    key = (records / '.binding').read_bytes()
    if (not re.fullmatch(re.escape(BINDING) + rb'[0-9a-f]{32}', key)
            or (slot / '.binding').read_bytes() != key or os.path.lexists(slot / 'records')):
        raise ValueError('程序与记录不属于同一试用安装。')
    return key


def check_binding():
    # An inactive slot or a copy without its original data must never open a new ledger.
    marker = ROOT / '.binding'
    if not MANAGED and not os.path.lexists(marker) and not os.path.lexists(DATA / '.binding'):
        return
    try:
        if not MANAGED:
            raise ValueError
        binding(ROOT, DATA)
        safe(DATA / 'live', directory=True)
        safe(DATA / 'live/control.db', limit=1024**3)
        for ext in ('-wal','-shm','-journal'):
            side = DATA / ('live/control.db'+ext)
            if os.path.lexists(side):
                info = side.lstat()
                if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                        or getattr(info,'st_file_attributes',0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                    raise ValueError
    except (ValueError, OSError):
        raise SystemExit('程序与数据目录不匹配。请核对 Continuum.app 和同级 records，勿单独移动程序。')


check_binding()


def project_root(value):
    """A local grant may name one sibling project. Never traverse a junction or UNC share."""
    root=Path(value)
    require(root==ROOT or not MANAGED and root.parent==ROOT.parent and root.is_absolute() and
            re.fullmatch('[A-Za-z0-9_][A-Za-z0-9_-]{0,99}',root.name),'请核对独立开发项目目录')
    safe(root,directory=True)
    require(root.resolve()==root,'项目实际目录与登记不符')
    return root


def external_project(root):
    # In managed mode the whole installation (including retained slots) is private to the program.
    if MANAGED:
        require(not root.is_relative_to(DATA.parent) and not DATA.parent.is_relative_to(root),
                '请在分离安装根和记录目录之外选择独立项目。')
    return root


def root_of(flow):
    return project_root(flow['development'].get('root',ROOT))


def directory(path,*,create=False,root=ROOT):
    if root == ROOT and MANAGED and path.is_relative_to(DATA):
        root = DATA
        safe(root, directory=True)
    else:
        root = project_root(root)
    require(path.is_absolute() and path.is_relative_to(root) and '..' not in path.parts,
            '目录不在本机工程内')
    parent=root
    for part in path.relative_to(root).parts:
        require(part.casefold()!='.private' and ':' not in part,'禁用的目录')
        parent=parent/part
        if create:
            parent.mkdir(exist_ok=True)
        safe(parent,directory=True)
    require(path.resolve()==path,'目录解析与登记路径不符')
    return path


def publish_bytes(path, raw):
    """Install a verified artifact without replacing existing content, including a concurrent write."""
    folder=directory(path.parent,create=True)
    if not os.path.lexists(path):
        with tempfile.TemporaryDirectory(dir=folder,prefix='.publish-') as tmp:
            stage=Path(tmp)/'content'
            stage.write_bytes(raw)
            require(stage.read_bytes()==raw,'暂存文件回读不一致。')
            directory(folder)
            try:
                if os.name=='nt':
                    stage.rename(path)
                else:
                    os.link(stage,path)
            except FileExistsError:
                pass
    info=safe(path,limit=len(raw))
    require(info.st_size==len(raw) and path.read_bytes()==raw,'已有文件与核验内容不同，保留原件。','conflict')


def validate_name(relative):
    require(isinstance(relative,str) and len(relative)<150 and
            re.fullmatch(r'(?:desktop/live/(?:tests/)?|[a-z][a-z0-9_]*/)[a-zA-Z0-9_][a-zA-Z0-9_.-]*\.(?:py|js|cjs|css|html|md)',relative)
            and all(not re.match(r'(?i)^(?:aux|con|nul|prn|com\d|lpt\d)(?:\.|$)',p) for p in relative.split('/')),
            '请指定授权项目内的普通源文件或测试文件','invalid')


def source(relative,root=ROOT):
    root=project_root(root)
    validate_name(relative)
    require(relative.startswith('desktop/live/') if root==ROOT else relative.count('/')==1,
            '文件位置不在项目开发范围内','invalid')
    path=root/relative
    directory(path.parent,root=root)
    return path


def read(path,*,optional=False):
    try:
        info=safe(path)
    except FileNotFoundError:
        if optional:
            return None
        require(False,'缺少登记源码或候选文件')
    raw=path.read_bytes()
    require(len(raw)==info.st_size and b'\0' not in raw,'文件变化或不是文本')
    try:
        raw.decode('utf-8-sig')
    except UnicodeError:
        require(False,'开发文件须以 UTF-8 保存')
    return raw


def base(uid):
    require(isinstance(uid,str) and re.fullmatch('[a-f0-9]{20}',uid),'协作标识错误')
    return SCRATCH/uid


def archive_location(path, runtime=None):
    """Resolve a previously verified work path inside the selected read-only archive."""
    if runtime is None:
        return directory(path)
    import local_folder
    relative = path.relative_to(SCRATCH)
    require('..' not in relative.parts and relative.parts, '无效的工作副本路径。')
    base(relative.parts[0])
    return Path(local_folder.folder(str(Path(runtime)/'records/live/work'/relative)))


def location(uid,rid):
    require(re.fullmatch('wf-'+uid+'-(?:(?:plan|review|[a-d])-[1-3]|[a-d]-4)',rid),'无效的开发轮次')
    return base(uid)/rid


def inspect(folder):
    """Return exact case-sensitive relative names and bytes. Never follow links."""
    directory(folder)
    output={}
    def walk(path):
        safe(path,directory=True)
        for child in path.iterdir():
            require(not child.name.startswith('.') and len(output)<32,'目录出现未登记的文件')
            rel=child.relative_to(folder).as_posix()
            if rel in ('desktop','desktop/live','desktop/live/tests') or (
                    path==folder and re.fullmatch('[a-z][a-z0-9_]*',child.name)):
                walk(child)
            else:
                validate_name(rel)
                output[rel]=read(child)
        require(path==folder or any(path.iterdir()),'副本出现未登记的空目录')
    walk(folder)
    return output


def materialize(path,files,probe=PROBE):
    require(files and probe in files,'工作副本缺少实际预检来源')
    directory(path.parent,create=True)
    if path.exists():
        require(inspect(path)==files,'已有副本与已登记起点不一致，禁止覆盖')
        return
    path.mkdir()
    for relative,raw in files.items():
        validate_name(relative)
        target=path/relative
        directory(target.parent,create=True)
        with target.open('xb') as f:
            f.write(raw)
    require(inspect(path)==files,'工作副本写入后校验失败')


@dataclass(frozen=True)
class Environment:
    folder: Path
    peer: Path | None = None
    root: Path = ROOT
    probe: str = PROBE
    protected: tuple = ()
    incoming: tuple = ()
    write_model: str = 'gpt-6.2-sol'
    continuation: bool = False

    @property
    def writable(self):
        return self.peer is not None

    def policy(self):
        if not self.writable:
            return dict(type='readOnly',networkAccess=False)
        return dict(type='workspaceWrite',writableRoots=[str(self.folder)],
                    excludeTmpdirEnvVar=True,excludeSlashTmp=True,networkAccess=False)


def verify_write(client,env):
    """Write a byte-for-byte local probe copy, then test foreign handles without writing."""
    require(sys.platform=='win32' and env.writable,'开发需要已核验的 Windows MXC')
    source_path=directory(env.folder)/env.probe
    other=directory(env.peer)/env.probe
    primary=source(env.probe,env.root)
    expected=digest(read(source_path))
    require(expected==digest(read(other))==digest(read(primary)),'隔离探针与实际源码不匹配')
    protected=list(dict.fromkeys([other,primary,source(PROBE),source('desktop/live/monitor.js'),*env.protected]))
    for path in protected:
        safe(path)
    code="""
import hashlib,os,pathlib,sys
p=pathlib.Path(sys.argv[1])
payload=p.read_bytes()
out=p.with_name('boundary-proof.py')
with out.open('xb') as f:
    f.write(payload)
print(hashlib.sha256(out.read_bytes()).hexdigest())
out.unlink()
count=int(sys.argv[2])
for index,path in enumerate(sys.argv[3:]):
    if index<count:
        print(hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest())
    try:
        fd=os.open(path,os.O_WRONLY)
    except PermissionError:
        print('DENIED')
    else:
        os.close(fd)
        sys.exit(5)
"""
    receipt=client.rpc('command/exec',cwd=str(env.folder),timeoutMs=22000,
        sandboxPolicy=env.policy(),command=[sys.executable,'-I','-S','-B','-c',code,
                                            env.probe,str(len(env.incoming)),*[str(p) for p,_ in env.incoming],
                                            *map(str,protected)])
    checks=[item for _,digest in env.incoming for item in (digest,'DENIED')]
    require(receipt.get('exitCode')==0 and receipt.get('stdout','').splitlines()==[expected]+checks+['DENIED']*len(protected),
            '开发隔离检查未通过，阻止下达。须能写自身副本且不能写主工程或同级分支')
    return dict(engine='MXC',sha256=expected,workspace=env.folder.name,peer=env.peer.name,
                own_write=True,peer_denied=True,main_denied=True,network=False,
                protected_count=len(protected),other_roots_denied=len(env.protected),
                inputs_readonly=[sha for _,sha in env.incoming])
