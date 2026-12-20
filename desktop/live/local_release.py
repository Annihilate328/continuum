"""Build the local program from the explicit runtime inventory. Never serve arbitrary files."""
from contextlib import closing
import hashlib
import io
import json
from pathlib import Path
import re
from zipfile import ZipFile

import maintenance
from oversight import require
import release_scope
import workspaces as ws


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def current_receipt(path):
    with closing(maintenance._read(path)) as db:
        row=db.execute("""SELECT id,evidence FROM events WHERE kind='release.verified'
            AND source='Continuum · 发布核验' ORDER BY id DESC LIMIT 1""").fetchone()
        if not row:
            return None
        proof=json.loads(row[1])
        if (type(proof) is dict and proof.get('type')=='local.program.verified.v1'
                and proof.get('confirmed') is True and type(proof.get('sha256')) is str
                and re.fullmatch('[a-f0-9]{64}',proof['sha256'])):
            return dict(event=row[0],sha256=proof['sha256'])


def verify(raw):
    import portable
    expected={'README.md','start.cmd','desktop/live/start.cmd','desktop/icons.js'}
    expected.update('desktop/live/'+m+'.py' for m in portable.MODULES)
    for filename,_ in portable.WEB.values():
        if filename!='../icons.js':
            require(re.fullmatch(r'[a-z][a-z0-9_]*\.(?:js|css|html)',filename),'程序清单含未知页面资源。')
            expected.add('desktop/live/'+filename)
    with ZipFile(io.BytesIO(raw)) as z:
        names=z.namelist()
        require(len(set(names))==len(names) and set(names)==expected|{portable.MANIFEST},'程序包与预定文件范围不符。')
        body=json.loads(z.read(portable.MANIFEST))
        require(type(body) is dict and set(body)=={'files','format'} and body['format']=='continuum-runtime-1'
                and type(body['files']) is dict,'程序包清单格式不符。')
        checked=release_scope.audit({name:z.read(name) for name in expected},body['files'],expected)
        require(not z.testzip(),'压缩文件校验失败。')
        return checked


def command(server,cmd):
    import portable
    build=cmd['action']=='release.create'
    require(set(cmd)==({'action','sha256'} if build else {'action'}),'核对字段不完整。','invalid')
    require(Path(server.db)==maintenance.DB,'仅限当前工作区。')
    if build:
        maintenance._idle(maintenance.DB)
        require(not (getattr(server,'active_push',None) or server.callbacks or getattr(server,'checking_commit',False)),
                '请等本机操作结束再生成。','conflict')
    raw=portable.build()
    digest=sha(raw)
    checked=verify(raw)
    name='Continuum-Windows-'+digest[:12]+'.zip'
    directory=ws.directory(maintenance.DB.parent)
    target=directory/name
    if build:
        require(digest==cmd['sha256'],'当前文件已变化。请重新检查生成范围。','conflict')
        if not target.exists():
            with target.open('xb') as stream:
                stream.write(raw)
    saved=None
    if target.exists() or target.is_symlink():
        require(maintenance._ordinary(target)<=32*1024*1024,'包文件体积异常，请核实原件。')
        saved=maintenance._hash(target)
    require(not build or saved==digest,'同名文件内容有差异，请保留原件。','conflict')
    proof=current_receipt(server.db)
    return dict(preview=digest,saved=saved,independent=proof and proof['sha256'],event=proof and proof['event'],
                file=name,package_size=len(raw),at=maintenance.stamp(),**checked)
