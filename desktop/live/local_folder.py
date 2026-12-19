"""Process-isolated Windows folder chooser. Only the operator's selection is returned."""
import os
from pathlib import Path
import select
import stat
import subprocess
import sys
import threading
import time

PICKER=threading.Lock()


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
    require(cmd=={'action':'choose'} and os.name=='nt' and server.server_port==18769,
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

    ptr,dword=c.c_void_p,c.c_uint32
    ole=c.WinDLL('ole32')
    shell=c.WinDLL('shell32')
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
        check(method(dialog,17,c.c_wchar_p)(dialog,'选择已有项目文件夹'))  # SetTitle
        start=str(Path(__file__).resolve().parents[2])
        check(shell.SHCreateItemFromParsingName(start,None,item_id,c.byref(initial)))
        check(method(dialog,12,ptr)(dialog,initial))  # SetFolder
        status=method(dialog,3,ptr)(dialog,None)  # Show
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
        ole.CoUninitialize()


if __name__=='__main__':
    picked=windows_folder()
    if picked:
        sys.stdout.buffer.write(picked.encode('utf8'))
