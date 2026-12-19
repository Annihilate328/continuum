"""One loopback workspace per machine port. Never enrol a project or log in on launch."""
import argparse
import hashlib
import http.client
import json
import os
from pathlib import Path
import sys
import uuid

if sys.version_info < (3,11):
    raise SystemExit('Continuum requires Python 3.11 or newer.')

import maintenance
import server
import workspaces as ws

ADDRESS='http://127.0.0.1:18769/'


def probe():
    conn=http.client.HTTPConnection('127.0.0.1',18769,timeout=2)
    try:
        conn.request('GET','/api/identity')
        response=conn.getresponse()
        return 'same' if response.status==200 and json.loads(response.read(4096))==maintenance.identity() else 'occupied'
    except ConnectionRefusedError:
        return 'free'
    except (http.client.HTTPException,OSError,ValueError):
        return 'occupied'
    finally:
        conn.close()


def check():
    files=server.FILES | server.PROJECT_UI | server.GOAL_UI
    missing=[f for f,_ in files.values() if not (server.HERE/f).is_file()]
    if missing:
        raise ValueError('控制台缺少本地资源。请从原始交付包恢复到单独目录。')
    print('Python '+sys.version.split()[0]+' · SQLite '+maintenance.sqlite3.sqlite_version+
          ' · '+str(len(files))+' 个控制台资源')
    manifest=ws.ROOT/'CONTINUUM-MANIFEST.json'
    if manifest.is_file():
        package=json.loads(ws.read(manifest))
        if set(package)!={'files','format'} or package['format']!='continuum-runtime-1' or not package['files']:
            raise ValueError('便携清单格式不符。')
        for key, expected in package['files'].items():
            allowed=(key in ('desktop/icons.js','README.md','start.cmd')
                     or (key.startswith('desktop/live/') and key.count('/')==2 and
                         key.split('/')[-1] not in ('.','..') and not key.split('/')[-1].startswith('.')
                         and '\\' not in key and ':' not in key and
                         Path(key).suffix in ('.py','.cmd','.js','.css','.html','.md')))
            if not allowed:
                raise ValueError('便携清单超出程序范围。')
            path=ws.ROOT/key
            ws.directory(path.parent)
            ws.safe(path)
            if hashlib.sha256(path.read_bytes()).hexdigest()!=expected:
                raise ValueError('便携程序与交付清单不符，请保留当前目录并从原包解压。')
        needed={'desktop/icons.js' if key=='../icons.js' else 'desktop/live/'+key for key,_ in files.values()}
        if not needed.issubset(package['files']):
            raise ValueError('清单缺少必要控制台资源。')
        print('已核对 '+str(len(package['files']))+' 个便携文件。')
    if server.DB.exists():
        with maintenance.closing(maintenance._read(server.DB)) as db:
            numbers=maintenance._check(db)
        print('数据库通过核对 · '+str(numbers['projects'])+' 个项目')
    else:
        print('新工作区。登记项目后创建管理记录。')


def browse(url):
    if sys.platform=='win32':
        try:
            os.startfile(url)
        except OSError:
            print('请使用上方本机链接打开控制台。')


def main():
    cli=argparse.ArgumentParser(description='Continuum 本机工作区')
    mode=cli.add_mutually_exclusive_group()
    mode.add_argument('--check',action='store_true',help='只检查程序、数据库和端口，不启动服务')
    mode.add_argument('--backup',action='store_true',help='在停服时备份本机管理库')
    mode.add_argument('--recover-copy',nargs=2,metavar=('ID','SHA256'),help='核验并恢复独立副本')
    mode.add_argument('--restore-missing',nargs=2,metavar=('ID','SHA256'),help='仅恢复至没有数据库和执行配置的空白目录')
    cli.add_argument('--no-browser',action='store_true',help='不打开浏览器')
    args=cli.parse_args()
    if args.recover_copy:
        print(maintenance.recover(*args.recover_copy)['target'])
        return
    state=probe()
    if args.check:
        check()
        print(dict(same='当前工作区已在运行 · '+ADDRESS,occupied='端口 18769 已由其他服务使用。',free='本机服务可启动。')[state])
        return 2 if state=='occupied' else 0
    if args.backup or args.restore_missing:
        if state!='free':
            raise ValueError('离线备份或恢复前请关闭本机服务。运行中可在控制台创建备份。')
        if args.backup:
            result=maintenance.backup(str(uuid.uuid4()))
            print(result['id'],result['sha256'])
        else:
            print(maintenance.recover(*args.restore_missing,missing=True)['target'])
        return
    if state=='same':
        print('此工作区已在运行，继续使用原窗口。 '+ADDRESS)
        return
    if state!='free':
        raise ValueError('本机端口 18769 已占用，未启动第二个服务。请核对已运行的工作区。')
    check()
    server.run_local(on_ready=None if args.no_browser else browse)


if __name__=='__main__':
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        pass
    except (OSError,ValueError,KeyError,TypeError,maintenance.sqlite3.Error) as exc:
        print('Continuum · '+(str(exc) if isinstance(exc,ValueError) and not isinstance(exc,json.JSONDecodeError)
                             else '无法核对本机环境，请保留原件并检查端口、文件、权限和备份。'),file=sys.stderr)
        sys.exit(1)
