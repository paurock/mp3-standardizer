# -*- coding: utf-8 -*-
"""Self-update dialog (Tkinter), shared by both programs."""
import os
import queue
import sys
import threading
import tkinter as tk
from tkinter import ttk

from ..core import product
from ..core import selfupdate as su
from ..i18n import tr
from . import dialogs as messagebox
from .window_state import ensure_visible


def maybe_show_update(root):
    """Check for updates in the background and show the dialog if one is available."""
    if not getattr(sys, 'frozen', False):
        return
    state = {'done': False, 'info': None}

    def worker():
        try:
            if su.should_check() and su.auto_check_enabled():
                try:
                    state['info'] = su.check_update(timeout=su.STARTUP_TIMEOUT)
                finally:
                    su.record_check()
        except Exception:
            state['info'] = None
        finally:
            state['done'] = True

    threading.Thread(target=worker, daemon=True).start()

    def poll():
        if not state['done']:
            root.after(400, poll)
            return
        info = state['info']
        if info and info.get('available'):
            try:
                _show_update_dialog(root, info)
            except Exception:
                pass

    root.after(400, poll)


def _show_update_dialog(root, info):
    """\"Update / Later" dialog with download progress and a SHA-256 check."""
    ensure_visible(root)
    dlg = tk.Toplevel(root)
    dlg.title(tr('Update available'))
    try:
        dlg.transient(root)
    except Exception:
        pass
    dlg.resizable(False, False)

    body = ttk.Frame(dlg, padding=16)
    body.pack(fill='both', expand=True)

    cur = info.get('current', '')
    new = info.get('latest', '')
    ttk.Label(body, text=tr('A new version of {program} is available', program=product.current().name),
              font=('Segoe UI', 11, 'bold')).pack(anchor='w')
    ttk.Label(body, text=tr('Current version: {cur}\nNew version: {new}', cur=cur, new=new)).pack(anchor='w', pady=(6, 12))

    prog = ttk.Progressbar(body, mode='determinate', maximum=100, value=0, length=380)
    prog.pack(fill='x', pady=(0, 6))
    status_var = tk.StringVar(value='')
    ttk.Label(body, textvariable=status_var).pack(anchor='w', pady=(0, 12))

    btns = ttk.Frame(body)
    btns.pack(fill='x')
    update_btn = ttk.Button(btns, text=tr('Update'), style='Accent.TButton')
    later_btn = ttk.Button(btns, text=tr('Later'), command=dlg.destroy)
    update_btn.pack(side='right')
    later_btn.pack(side='right', padx=(0, 8))

    q = queue.Queue()

    def poll():
        try:
            while True:
                item = q.get_nowait()
                kind = item[0]
                if kind == 'progress':
                    _, done, total = item
                    if total:
                        prog.configure(mode='determinate', maximum=total, value=done)
                        status_var.set(tr('Downloaded {done}%', done=done * 100 // max(total, 1)))
                    else:
                        status_var.set(tr('Downloaded {done} KB', done=done // 1024))
                elif kind == 'ready':
                    res = item[1]
                    if not dlg.winfo_exists():
                        return
                    status_var.set(tr('Download complete, SHA-256 verified.'))
                    ans = messagebox.askyesno(
                        tr('Update ready'),
                        tr('Update {new} has been downloaded and verified.\n\n'
                           'Restart the application to install it?',
                           new=new),
                        parent=dlg)
                    if not ans:
                        dlg.destroy()
                        return
                    try:
                        updater = su.ensure_updater_exe(info)
                        su.launch_updater(updater, sys.executable, res['path'],
                                          res['sha256'], wait_pid=os.getpid())
                        status_var.set(tr('Restarting…'))
                        dlg.destroy()
                        root.after(150, root.destroy)
                    except Exception as ex:
                        messagebox.showerror(tr('Update error'),
                                             tr('Could not install the update:\n{ex}', ex=ex), parent=dlg)
                        dlg.destroy()
                elif kind == 'error':
                    if dlg.winfo_exists():
                        messagebox.showerror(tr('Update error'),
                                             tr('Could not download the update:\n{value}', value=item[1]), parent=dlg)
                        dlg.destroy()
        except queue.Empty:
            pass
        try:
            if dlg.winfo_exists():
                dlg.after(100, poll)
        except Exception:
            pass

    def start_update():
        update_btn.configure(state='disabled')
        later_btn.configure(state='disabled')
        status_var.set(tr('Downloading the update…'))

        def worker():
            try:
                res = su.prepare_update(info, progress_cb=lambda d, t: q.put(('progress', d, t)))
                su.ensure_updater_exe(info)
                q.put(('ready', res))
            except Exception as ex:
                q.put(('error', str(ex)))

        threading.Thread(target=worker, daemon=True).start()
        dlg.after(100, poll)

    update_btn.configure(command=start_update)
