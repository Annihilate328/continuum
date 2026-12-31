"""One loopback workspace per machine port. Never enrol a project or log in on launch."""
import argparse
import hashlib
import http.client
import json
from pathlib import Path
import socket
import subprocess
import sys
import time
import uuid

if sys.version_info < (3,11):
    raise SystemExit('Continuum requires Python 3.11 or newer.')

if __name__ == '__main__' and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import installation
import maintenance
import server
import workspaces as ws

PORT=ws.PORT


def inspect_endpoint(port=PORT, *, timeout=3):
    # On Windows an unused loopback port may take more than two seconds to
    # refuse a connection. Test the same exclusive bind as the actual server.
    # This check never listens and cannot replace the server's final bind.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as check_socket:
        if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
            check_socket.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
        try:
            check_socket.bind(('127.0.0.1',port))
        except OSError:
            pass
        else:
            return 'free',False
    conn=http.client.HTTPConnection('127.0.0.1',port,timeout=timeout)
    try:
        conn.request('GET','/api/identity')
        response=conn.getresponse()
        if response.status == 200:
            actual = json.loads(response.read(4096))
            if actual == maintenance.identity():
                return 'same',False
            if isinstance(actual, dict) and actual.get('service') == 'Continuum':
                return 'occupied', ('workspace' if actual.get('workspace') != maintenance.identity()['workspace']
                                    else 'version')
        return 'occupied',False
    except (http.client.HTTPException,ValueError,RecursionError):
        return 'occupied',False
    except OSError:
        return 'unknown',False
    finally:
        conn.close()


def probe():
    return inspect_endpoint()[0]


def start_background(isolated_port=None):
    """A child of this explicit launch only. No login, autostart or installation."""
    print('正在启动本机查看服务，请稍候…',flush=True)
    options = ['--isolated-port', str(isolated_port)] if isolated_port else []
    process=subprocess.Popen([sys.executable,'-I','-B','-X','utf8',str(Path(__file__).resolve()),'--serve',*options],
        cwd=ws.ROOT,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    until=time.monotonic()+30
    while time.monotonic()<until:
        time.sleep(.15)
        state,_=inspect_endpoint(isolated_port or PORT, timeout=1)
        if state=='same':
            return
        if state=='occupied' or process.poll() is not None:
            break
    raise ValueError('还不能确认本机服务已就绪。请运行 start.cmd --check 核对状态，勿重复下达任务。')


def check():
    if ws.MANAGED or (ws.ROOT / installation.INDEX).exists():
        installation.package(ws.ROOT)
    files=server.FILES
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


def main():
    cli=argparse.ArgumentParser(description='Continuum 本机工作区')
    mode=cli.add_mutually_exclusive_group()
    mode.add_argument('--check',action='store_true',help='只检查程序、数据库和端口，不启动服务')
    mode.add_argument('--desktop',action='store_true',help='为独立窗口核验并复用本机服务')
    cli.add_argument('--isolated-port',type=int,help=argparse.SUPPRESS)
    mode.add_argument('--serve',action='store_true',help=argparse.SUPPRESS)
    mode.add_argument('--backup',action='store_true',help='停服备份，未变化时复用最近核验的副本')
    mode.add_argument('--backup-new',action='store_true',help='即使内容相同也另存独立备份')
    mode.add_argument('--recover-copy',nargs=2,metavar=('ID','SHA256'),help='核验并恢复独立副本')
    mode.add_argument('--restore-missing',nargs=2,metavar=('ID','SHA256'),help='仅恢复至没有数据库和执行配置的空白目录')
    mode.add_argument('--doctor',action='store_true',help='核对版本、工作区、Skill 与服务')
    cli.add_argument('--skill',help='实际 Skill 入口文件，供 --doctor 核对')
    cli.add_argument('--workspace',help='实际包含 records 的文件夹，供 --doctor 核对')
    mode.add_argument('--install',metavar='HOME',help='从独立一体包全新安装')
    mode.add_argument('--upgrade',metavar='HOME',help='升级正式安装，保留原记录')
    mode.add_argument('--migrate',nargs=3,metavar=('HOME','BACKUP_DIR','SHA256'),help='用已验证备份创建新安装')
    mode.add_argument('--rollback',nargs=2,metavar=('HOME','SAVED'),help='恢复同一安装的兼容程序，保留记录')
    mode.add_argument('--continuity',action='store_true',help='只读核对中断状态')
    mode.add_argument('--resume-native',nargs=3,metavar=('PROJECT','TASK','VERSION'),help='按原主控与任务版本恢复暂停登记')
    args=cli.parse_args()
    if (args.skill or args.workspace) and not args.doctor:
        cli.error('请配合 --doctor 核对')
    if args.install or args.upgrade or args.migrate or args.rollback:
        if args.isolated_port is not None:
            cli.error('安装不可指定端口')
        if args.install or args.upgrade:
            result = installation.deploy(args.install or args.upgrade, upgrade=bool(args.upgrade))
        elif args.migrate:
            result = installation.deploy(args.migrate[0], backup=args.migrate[1:])
        else:
            result = installation.deploy(args.rollback[0], previous=args.rollback[1])
        print(json.dumps(result, ensure_ascii=False))
        return
    if args.continuity or args.resume_native:
        import continuity
        if not server.DB.exists():
            raise ValueError('未找到管理库。请先核对程序和工作区。')
        ws.directory(server.DB.parent)
        if args.continuity:
            result = continuity.report(server.DB)
        else:
            project, task, version = args.resume_native
            result = continuity.resume(server.DB, project, task, int(version))
        print(json.dumps(result, ensure_ascii=False))
        return
    if args.isolated_port is not None:
        if (args.isolated_port in (PORT, 18775, 18776) or not 1024 < args.isolated_port <= 65535
                or server.DB.with_name('access.json').exists()
                or not (ws.ROOT / '.desktop-probe').is_file()
                or (ws.ROOT / '.desktop-probe').read_text('utf8') != str(ws.ROOT)
                or args.check or args.backup or args.backup_new or args.restore_missing or args.recover_copy
                or not (args.desktop or args.serve)):
            raise ValueError('仅可使用独立的无执行配置测试副本。')
    if args.recover_copy:
        print(maintenance.recover(*args.recover_copy)['target'])
        return
    port = args.isolated_port or PORT
    state,mismatch=inspect_endpoint(port)
    reason={'occupied':f'端口 {port} 上是其他工作区、旧版本或其他服务。请先核对原窗口，未启动第二个服务。',
            'unknown':f'端口 {port} 暂不能绑定，服务身份也未确认。请检查本机端口或稍后再试。'}
    if state=='occupied' and mismatch in ('version','workspace'):
        reason[state] = ("端口指向其他工作区。" if mismatch=="workspace" else "服务版本不同。")+"请核实在途任务，空闲后在原窗口停止查看服务。"
    if args.doctor:
        detail = installation.diagnose(state, args.skill, args.workspace)
        if state=='occupied' and mismatch in ('version','workspace'):
            detail.update(mismatch=mismatch,issues=[*detail["issues"],reason[state]])
        print(json.dumps(detail, ensure_ascii=False, indent=2))
        check()
        return 2 if detail['issues'] else 0
    if args.desktop:
        if state in reason:
            raise ValueError(reason[state])
        check()
        if state == 'free':
            start_background(args.isolated_port)
        if inspect_endpoint(port)[0] != 'same':
            raise ValueError('未能核实工作区与查看服务版本。')
        print(json.dumps(dict(maintenance.identity(), port=port, started=state=='free')))
        return
    if args.check:
        check()
        for key,label,_,text in maintenance.tools(probe=True):
            if key in ('git', 'node', 'codex'):
                print(label+' · '+text)
        print('本次检查未执行 Git 或 Codex。请在原对话提出任务，查看页只用于核对进度与调控。')
        print(dict(same='当前工作区已在运行。',free='本机服务可启动。',**reason)[state])
        return 2 if state in reason else 0
    if args.backup or args.backup_new or args.restore_missing:
        if state!='free':
            raise ValueError('离线备份或恢复前请先停止查看服务。')
        if args.backup or args.backup_new:
            result=maintenance.backup(str(uuid.uuid4()),fresh=args.backup_new)
            print('已复用备份' if result['reused'] else '已创建备份',result['checked'],file=sys.stderr)
            print(result['id'],result['sha256'])
        else:
            print(maintenance.recover(*args.restore_missing,missing=True)['target'])
        return
    if not args.serve:
        check()
        print('请双击 Continuum.exe 打开桌面工作台。')
        return
    if state=='same':
        return
    if state!='free':
        raise ValueError(reason[state])
    check()
    server.run_local(isolated=bool(args.isolated_port), port=port)

if __name__=='__main__':
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        pass
    except (OSError,ValueError,KeyError,TypeError,maintenance.sqlite3.Error) as exc:
        print('Continuum · '+(str(exc) if isinstance(exc,ValueError) and not isinstance(exc,json.JSONDecodeError)
                             else '无法核对本机环境，请保留原件并检查端口、文件、权限和备份。'),file=sys.stderr)
        sys.exit(1)
