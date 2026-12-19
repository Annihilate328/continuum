"""One short-lived Windows confirmation dialog. No listening socket or saved choices."""
import json
import math
import os
import sys
import threading
import time


def prompt(request):
    import tkinter as tk
    from tkinter import ttk

    class LocalDialog(tk.Tk):
        # No personal Tk profiles or per-project startup files.
        def readprofile(self, *args):
            pass

    root=LocalDialog()
    root.withdraw()
    root.title('Continuum  ·  Codex 单次权限请求')
    root.configure(bg='#f3f6fc')
    root.columnconfigure(0,weight=1)
    root.rowconfigure(2,weight=1)
    root.geometry(f'{min(760,root.winfo_screenwidth()-60)}x{min(540,root.winfo_screenheight()-92)}')
    root.minsize(420,320)
    details=request['details']
    command=details['kind']=='command'
    deadline=request['until']
    disconnected=threading.Event()
    def check_parent():
        try:
            os.read(sys.stdin.fileno(),1)
        finally:
            disconnected.set()
    threading.Thread(target=check_parent,daemon=True).start()
    heading='允许执行这一条命令？' if command else '允许本次文件变更？'
    title=tk.Label(root,text=heading,bg='#f3f6fc',fg='#122451',font=('Microsoft YaHei UI',15,'bold'),anchor='w')
    title.grid(row=0,column=0,sticky='ew',padx=20,pady=(14,4))
    warning=('命令可能超出当前沙箱，请核对完整命令和工作目录。' if command else
             '请核对每一个文件及变更类型。此处不授予目录权限。')
    tk.Label(root,text=warning+'  只对本次有效。',anchor='w',justify='left',wraplength=650,
             bg='#f3f6fc',fg='#8C4700').grid(row=1,column=0,sticky='ew',padx=20,pady=(0,12))
    frame=ttk.Frame(root)
    frame.grid(row=2,column=0,sticky='nswe',padx=20)
    bar=ttk.Scrollbar(frame)
    bar.pack(side='right',fill='y')
    body=tk.Text(frame,wrap='char',width=1,height=1,background='#ffffff',foreground='#182e51',
                 padx=14,pady=12,borderwidth=0,yscrollcommand=bar.set,font=('Consolas',11))
    bar.configure(command=body.yview)
    body.pack(side='left',fill='both',expand=True)
    summary=[f"项目   {request['project']}    ·    任务   {request['task']}",
             f"请求   #{request['ref']}    ·    {request['digest'][:12]}",
             '工作目录',details['cwd'],'']
    if command:
        summary.extend(['完整命令',details['command']])
    else:
        summary.extend(('新增   ' if v['action']=='add' else '修改   ')+v['path'] for v in details['files'])
    body.insert('1.0','\n'.join(summary))
    body.configure(state='disabled')
    clock=tk.Label(root,bg='#f3f6fc',fg='#42557a',anchor='w')
    clock.grid(row=3,column=0,sticky='ew',padx=20,pady=(8,0))
    buttons=tk.Frame(root,bg='#f3f6fc')
    buttons.grid(row=4,column=0,sticky='ew',padx=20,pady=(10,17))
    ttk.Button(buttons,text='暂不处理',command=root.quit).pack(side='left')
    answer=None
    armed_at=time.monotonic()+0.75
    # No default Yes, key shortcut, action in a URL or answer supplied by the caller.
    def choose(value):
        nonlocal answer
        if (not answer and not disconnected.is_set() and armed_at<=time.monotonic()<deadline
                and (value=='decline' or (request['can_accept'] and body.yview()[1]>=0.999))):
            answer=value
            root.quit()
    yes=ttk.Button(buttons,text='仅同意这一次',command=lambda:choose('accept'),state='disabled',takefocus=False)
    no=ttk.Button(buttons,text='拒绝本次',command=lambda:choose('decline'),state='disabled',takefocus=False)
    yes.pack(side='right',ipadx=9)
    no.pack(side='right',padx=10,ipadx=9)
    def tick():
        now=time.monotonic()
        if disconnected.is_set() or now>=deadline:
            root.quit()
            return
        visible=body.yview()[1]>=0.999
        hint=('当前已暂停，仅可拒绝' if not request['can_accept'] else
              '请滚动查看全部内容' if not visible else '关闭或超时均不批准')
        clock.configure(text=f'剩余 {math.ceil(deadline-now)} 秒   ·   {hint}')
        yes.configure(state='normal' if now>=armed_at and visible and request['can_accept'] else 'disabled')
        no.configure(state='normal' if now>=armed_at else 'disabled')
        root.after(200,tick)
    root.bind('<Escape>',lambda _:root.quit())
    root.protocol('WM_DELETE_WINDOW',root.quit)
    root.deiconify()
    root.lift()
    root.after(0,tick)
    try:
        root.mainloop()
    finally:
        root.destroy()
    return answer if time.monotonic()<deadline and not disconnected.is_set() else None


def main():
    if os.name!='nt' or not sys.flags.isolated or sys.stdin.isatty() or sys.stdout.isatty():
        return 1
    # The parent retains this anonymous pipe until the callback is withdrawn or expires.
    raw=sys.stdin.buffer.readline(65536)
    if not raw.endswith(b'\n'):
        return 1
    request=json.loads(raw)
    if not 0<request['until']-time.monotonic()<=180:
        return 1
    answer=prompt(request)
    print(json.dumps(dict(digest=request['digest'],ref=request['ref'],decision=answer)),flush=True)
    return 0


if __name__=='__main__':
    sys.exit(main())
