"""Process-isolated Windows folder chooser. Only the operator's selection is returned."""
import os
from contextlib import closing
from pathlib import Path
import secrets
import select
import stat
import subprocess
import sys
import threading
import time

PICKER=threading.Lock()


def register(path, cmd):
    """Register a directory or change its display name. No project work is started."""
    import store
    from oversight import require
    add = cmd.get('action') == 'add'
    fields = {'action','root','name'}
    if add and 'initial' in cmd:
        fields.add('initial')
        initial = cmd['initial']
        require(type(initial) is dict and initial.keys() - {'context'} in ({'models','repair'},{'dispatch','repair'}),
                '请核对初始设置。')
    require(set(cmd) == (fields if add else
            {'action','project_id','created_at','previous','name'}) and type(cmd['name']) is str,
            '请核对项目名称和目录。')
    root = folder(cmd['root'].strip()) if add and isinstance(cmd['root'], str) else None
    if root:
        import workspaces
        workspaces.external_project(Path(root))
    name = cmd['name'].strip() or (Path(root).name if root else '')
    require(0 < len(name) <= 100 and all(c.isprintable() for c in name), '项目名称需为 1 到 100 个可见字符。')
    with closing(store._connect(path)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        store._schema(db, initialize=add)
        source = '本机 · 项目管理'
        if add:
            require(root, '请选择项目文件夹。')
            row = db.execute('SELECT id,status FROM projects WHERE root_key=?', (store._path_key(root),)).fetchone()
            if row:
                require(row['status'] != 'trashed', '该目录已在回收站，请先恢复原项目。', 'conflict')
                return dict(project=row['id'], existing=True)
            pid = 'P-' + secrets.token_hex(6)
            store.apply_in(db, dict(action='project.create', project_id=pid, source=source, root=root, name=name))
            if 'initial' in cmd:
                import agent_models
                project = store._require(db, 'projects', id=pid)
                base = dict(project_id=pid, created_at=project['created_at'])
                for key in ('models','context'):
                    if key not in initial:
                        continue
                    agent_models.apply_preference(db, dict(base, revision=0, **{key:initial[key]}))
                import retry_policy
                for spec in (agent_models.DISPATCH, retry_policy.REPAIR):
                    key = spec[0]
                    if initial.get(key) is not None:
                        revision = retry_policy.current_settings(db, pid, spec)['revision']
                        retry_policy.update(db, pid, dict(base, scope='project', revision=revision,
                                                          **{key: initial[key]}), spec)
        else:
            pid = store._text(cmd, 'project_id')
            row = store._require(db, 'projects', id=pid)
            require(cmd['action'] == 'rename' and row['status'] != 'trashed' and row['name'] == cmd['previous']
                    and row['created_at'] == cmd['created_at'], '项目已变化，请刷新后再试。', 'conflict')
            if name != row['name']:
                # An alias is independent of the execution scope and its version.
                db.execute('UPDATE projects SET name=? WHERE id=?', (name,pid))
                store.apply_in(db, dict(action='event.record', kind='project.display', source=source,
                                        project_id=pid, evidence=dict(name=name, previous=row['name'])))
        return dict(project=pid)


def destination(path, cmd):
    """Browser supplies record identifiers only. Never execute a file or follow a supplied path."""
    from base64 import b64encode
    import creation as work
    import creation_files as files
    import creation_render as render
    import jobs
    import dispatch_queue
    import project_links
    from oversight import require
    import store
    keys = {'action','project_id','created_at','receipt'}
    preview = cmd.get('action') == 'view'
    require(set(cmd) == (keys | {'index'} if preview else keys)
            and (preview or cmd['action'] == 'open') and type(cmd['receipt']) is int, '请重新选择项目或成果。')
    with jobs._transaction(path) as db:
        pid = store._text(cmd, 'project_id')
        link = next(iter(project_links.entries(db, pid)), None)
        local = link or store._require(db, 'projects', id=pid)
        require(local['created_at'] == cmd['created_at'] and (link or local['status'] != 'trashed'), '项目已变化。')
        target = Path(folder(local['root']))
        runtime = link['runtime'] if link else None
        if preview or cmd['receipt']:
            if link:
                with project_links.source(path, link['root'], runtime, link) as (origin, project):
                    data, runs = project_links.records(origin, project, results=True)
            else:
                data, runs, project = dispatch_queue.data_in(db), jobs.read(db, project_id=pid), local
            _, identity = files.directory(str(target), empty=False)
            parent = work._source(data, runs, project, cmd['receipt'], identity, runtime=runtime)
            saved = next(e['evidence'] for e in data['events'] if e['id'] == cmd['receipt'])
            target, _ = files.directory(saved['root'], parent['identity'], empty=False)
            if preview:
                i = cmd['index']
                require(type(i) is int and 0 <= i < len(parent['files']), '请重新选择成果。')
                info = parent['files'][i]
                name = info['name']
                with files._pin(target):
                    files.directory(str(target), parent['identity'], empty=False)
                    raw = files.verify_saved(target, [info])[name]
                meta = saved['manifest'][i]
                result = dict(name=name, text=raw.decode('utf8'), note=meta.get('preview_note'))
                if meta.get('picture'):
                    folder_path = work._view_dir(dict(uid=saved.get('file_uid', saved['uid'])))
                    pictures = render.pictures(folder_path, saved['manifest'], runtime=runtime)
                    picture = next(png for n, _, png in pictures if n == i)
                    result['png'] = b64encode(picture).decode('ascii')
                return result
    require(os.name == 'nt', '可复制目录路径到文件管理器。')
    os.startfile(folder(str(target)), 'explore')
    return dict(opened=True)


def folder(root):
    """Validate a single, explicitly selected folder. Never list or read project files."""
    from oversight import require
    import store
    require(isinstance(root,str) and 3<=len(root)<=1024 and '.private' not in root.casefold(),
            '请选择普通本机项目文件夹，不能使用受限路径。','invalid')
    try:
        path=Path(store._root({'root':root}))
    except store.StoreError as exc:
        raise store.StoreError('invalid','请粘贴含盘符的完整本机文件夹路径。') from exc
    require(path.parent!=path,'请选一个项目文件夹，不能登记整个磁盘。','invalid')
    if os.name=='nt':
        import ctypes
        require(path.drive[:1].isascii() and path.drive[:1].isalpha() and
                ctypes.windll.kernel32.GetDriveTypeW(path.anchor) in (2,3,6),
                '只能选择本机磁盘上的文件夹。','invalid')
    try:
        current=Path(path.anchor)
        for part in path.parts[1:]:
            current=current/part
            info=current.lstat()
            if (current==path and stat.S_ISREG(info.st_mode)
                    and not getattr(info,'st_file_attributes',0)&stat.FILE_ATTRIBUTE_REPARSE_POINT):
                error=store.StoreError('invalid','选中的是文件，请改选项目文件夹。')
                error.issue='file'
                raise error
            require(stat.S_ISDIR(info.st_mode) and not stat.S_ISLNK(info.st_mode)
                    and not getattr(info,'st_file_attributes',0)&stat.FILE_ATTRIBUTE_REPARSE_POINT,
                    '请选择真实的文件夹，不能使用文件、快捷方式或目录链接。','invalid')
        actual=path.resolve(strict=True)
        require('.private' not in str(actual).casefold() and actual==path,
                '请使用实际文件夹路径，不能使用短路径或链接。','invalid')
    except OSError as exc:
        raise store.StoreError('invalid','找不到这个文件夹，或当前账户无法访问。请重新选择。') from exc
    return str(path)


def choose(server,cmd,connection):
    from oversight import require
    import store
    import workspaces
    require(cmd=={'action':'choose'} and os.name=='nt' and server.server_port==workspaces.PORT,
            '请在本机控制台选择，或直接粘贴路径。','invalid')
    require(PICKER.acquire(blocking=False),'已有文件夹选择框，请先完成或取消。')
    try:
        # The chooser belongs to this one HTTP request. A cancelled request must
        # release its own dialog, even when the operator navigates away.
        startup=subprocess.STARTUPINFO()
        startup.dwFlags|=subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow=1  # SW_SHOWNORMAL for the interactive dialog only
        with subprocess.Popen([sys.executable,'-I','-S','-B',str(Path(__file__).resolve())],
                              stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                              startupinfo=startup,creationflags=subprocess.CREATE_NO_WINDOW) as child:
            end=time.monotonic()+180
            try:
                while True:
                    if select.select([connection],[],[],0)[0]:
                        return None
                    require(time.monotonic()<end,'选择已超时，请重试或直接粘贴路径。')
                    try:
                        result,_=child.communicate(timeout=.25)
                        break
                    except subprocess.TimeoutExpired:
                        continue
            finally:
                if child.poll() is None:
                    child.kill()
                    child.communicate()
        require(child.returncode==0,'系统选择框不可用，请直接粘贴文件夹路径。')
        value=result.decode('utf8')
        return {'root':folder(value) if value else None}
    except (OSError,UnicodeError) as exc:
        raise store.StoreError('blocked','未完成文件夹选择，请重试或粘贴路径。') from exc
    finally:
        PICKER.release()


def windows_folder():
    """Use one ownerless native IFileOpenDialog, without a hidden GUI parent.

    The stdlib COM bindings below use the Windows SDK ShObjIdl_core.h slots,
    including IUnknown and IModalWindow. No shell command or user input is run.
    """
    import ctypes as c
    from uuid import UUID

    import base64
    import brand_assets

    ptr,dword=c.c_void_p,c.c_uint32
    user=c.WinDLL('user32')
    # The isolated process creates no windows before this point.
    if hasattr(user, 'SetProcessDpiAwarenessContext'):
        user.SetProcessDpiAwarenessContext(ptr(-4))  # PER_MONITOR_AWARE_V2
        user.SetThreadDpiAwarenessContext(ptr(-4))
    else:
        user.SetProcessDPIAware()
    user.GetActiveWindow.restype=ptr
    user.CreateIconFromResourceEx.restype=ptr
    user.SetTimer.restype=c.c_size_t
    png=base64.b64decode(brand_assets.FOLDER_ICON)
    icon=user.CreateIconFromResourceEx(png,len(png),1,0x30000,0,0,0)

    # IFileDialog creates its own top-level window inside Show. Only target
    # the active window of this dedicated picker thread, never another app.
    @c.WINFUNCTYPE(None,ptr,dword,c.c_size_t,dword)
    def brand(_hwnd, _message, timer, _tick):
        window=ptr(user.GetActiveWindow())
        if window:
            for size in (0,1):
                user.SendMessageW(window,0x80,size,ptr(icon))
            user.KillTimer(None,c.c_size_t(timer))

    ole=c.WinDLL('ole32')
    shell=c.WinDLL('shell32')
    shell.SetCurrentProcessExplicitAppUserModelID('Continuum.ProjectFolder')
    ole.CoCreateInstance.argtypes=[ptr,ptr,dword,ptr,c.POINTER(ptr)]
    ole.CoTaskMemFree.argtypes=[ptr]
    shell.SHCreateItemFromParsingName.argtypes=[c.c_wchar_p,ptr,ptr,c.POINTER(ptr)]
    def guid(value):
        return (c.c_ubyte*16).from_buffer_copy(UUID(value).bytes_le)

    def check(status):
        if status<0:
            raise OSError(f'Folder dialog HRESULT 0x{status&0xffffffff:08X}')

    def method(obj,slot,*types):
        table=c.cast(obj,c.POINTER(c.POINTER(ptr))).contents
        return c.WINFUNCTYPE(c.c_int32,ptr,*types)(table[slot])

    clsid=guid('dc1c5a9c-e88a-4dde-a5a1-60f82a20aef7')
    dialog_id=guid('d57c7288-d4ad-4768-be02-9d969532d960')
    item_id=guid('43826d1e-e718-42ee-bc55-a1e261c37bfe')
    dialog,initial,selected,path=ptr(),ptr(),ptr(),ptr()
    check(ole.CoInitializeEx(None,2))  # COINIT_APARTMENTTHREADED
    try:
        check(ole.CoCreateInstance(clsid,None,1,dialog_id,c.byref(dialog)))
        options=dword()
        check(method(dialog,10,ptr)(dialog,c.byref(options)))  # GetOptions
        # Pick existing filesystem folders, retain the process working directory,
        # do not follow shortcuts or add the selection to the recent items list.
        flags=0x20|0x40|0x800|0x8|0x100000|0x2000000
        check(method(dialog,9,dword)(dialog,options.value|flags))  # SetOptions
        check(method(dialog,17,c.c_wchar_p)(dialog,'Continuum · 选择文件夹'))
        check(method(dialog,18,c.c_wchar_p)(dialog,'选择文件夹'))
        # Keep the picker history separate from other Python applications.
        check(method(dialog,24,ptr)(dialog,guid('80ae0d82-35b1-457a-9da8-f30c31c179bf')))
        start=str(Path(__file__).resolve().parents[2])
        check(shell.SHCreateItemFromParsingName(start,None,item_id,c.byref(initial)))
        check(method(dialog,11,ptr)(dialog,initial))
        timer=user.SetTimer(None,0,40,brand) if icon else 0
        try:
            status=method(dialog,3,ptr)(dialog,None)
        finally:
            if timer:
                user.KillTimer(None,c.c_size_t(timer))
        if status&0xffffffff==0x800704c7:  # ERROR_CANCELLED
            return ''
        check(status)
        check(method(dialog,20,ptr)(dialog,c.byref(selected)))  # GetResult
        check(method(selected,5,dword,ptr)(selected,0x80058000,c.byref(path)))  # SIGDN_FILESYSPATH
        return c.wstring_at(path)
    finally:
        if path:
            ole.CoTaskMemFree(path)
        for obj in (selected,initial,dialog):
            if obj:
                method(obj,2)(obj)  # Release
        if icon:
            user.DestroyIcon(ptr(icon))
        ole.CoUninitialize()


if __name__=='__main__':
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    picked=windows_folder()
    if picked:
        sys.stdout.buffer.write(picked.encode('utf8'))
