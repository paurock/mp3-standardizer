# -*- coding: utf-8 -*-
"""Окно стандартизации имён (Tkinter). Использует ядро mp3standardizer.core.standardize."""
import os
import queue
import threading
import traceback

from ..core.standardize import *  # noqa: F401,F403
from ..core.settings import load_settings, save_settings
from . import theme
from .conflict_dialog import show_conflict_dialog


def run_gui(initial_folder=''):
    import queue
    import tkinter as tk
    from tkinter import ttk, filedialog, messagebox
    from .. import __version__

    settings = load_settings()
    if not initial_folder:
        initial_folder = str(settings.get('last_folder') or '')

    def remember_folder(path):
        path = (path or '').strip().strip('"')
        if path:
            settings['last_folder'] = path
            save_settings(settings)

    root = tk.Tk()
    theme.apply_theme(root)
    root.title(f'Стандартизировать имена — стандарт библиотеки · v{__version__}')
    root.geometry('900x680')
    root.minsize(760, 520)
    root.columnconfigure(0, weight=1)
    root.rowconfigure(3, weight=1)

    top = ttk.Frame(root, padding=10)
    top.grid(row=0, column=0, sticky='ew')
    top.columnconfigure(1, weight=1)
    ttk.Label(top, text='Папка с MP3:').grid(row=0, column=0, sticky='w')
    folder_var = tk.StringVar(value=initial_folder)
    ttk.Entry(top, textvariable=folder_var).grid(row=0, column=1, sticky='ew', padx=6)

    def browse():
        cur = folder_var.get().strip().strip('"')
        start_dir = cur if os.path.isdir(cur) else (
            settings.get('last_folder') if os.path.isdir(str(settings.get('last_folder') or '')) else os.path.expanduser('~'))
        d = filedialog.askdirectory(title='Выберите папку с MP3', initialdir=start_dir)
        if d:
            d = os.path.normpath(d)
            folder_var.set(d)
            remember_folder(d)
    ttk.Button(top, text='Обзор…', command=browse).grid(row=0, column=2)

    opts = ttk.LabelFrame(root, text='Настройки', padding=10)
    opts.grid(row=1, column=0, sticky='ew', padx=10)
    recursive_var = tk.BooleanVar(value=False)
    number_var = tk.BooleanVar(value=False)
    online_var = tk.BooleanVar(value=True)
    preview_var = tk.BooleanVar(value=False)
    ttk.Checkbutton(opts, text='Включая подпапки', variable=recursive_var).grid(row=0, column=0, sticky='w', padx=(0, 20))
    ttk.Checkbutton(opts, text='Нумеровать файлы: 10. …, 20. …, 30. … (по времени добавления)', variable=number_var).grid(row=0, column=1, sticky='w')
    ttk.Checkbutton(opts, text='Искать альбом / год / жанр / обложку в Deezer и iTunes', variable=online_var).grid(row=1, column=0, columnspan=2, sticky='w', pady=(6, 0))
    ttk.Checkbutton(opts, text='Только предпросмотр (ничего не менять)', variable=preview_var).grid(row=2, column=0, columnspan=2, sticky='w', pady=(6, 0))

    btns = ttk.Frame(root, padding=(10, 8))
    btns.grid(row=2, column=0, sticky='ew')
    btns.columnconfigure(1, weight=1)
    start_btn = ttk.Button(btns, text='Стандартизировать', width=22, style='Accent.TButton')
    start_btn.grid(row=0, column=0, sticky='w')
    prog = ttk.Progressbar(btns, mode='determinate')
    prog.grid(row=0, column=1, sticky='ew', padx=10)
    status = tk.StringVar(value='Готов к работе')
    ttk.Label(btns, textvariable=status).grid(row=0, column=2, sticky='e')

    logbox = tk.Text(root, wrap='word', height=20, state='disabled', font=('Segoe UI', 9))
    theme.style_text(logbox)
    logbox.grid(row=3, column=0, sticky='nsew', padx=10, pady=(0, 10))
    scr = ttk.Scrollbar(root, orient='vertical', command=logbox.yview)
    scr.grid(row=3, column=1, sticky='ns', pady=(0, 10))
    logbox.configure(yscrollcommand=scr.set)

    q = queue.Queue()

    def ui_log(msg):
        logbox.configure(state='normal')
        logbox.insert('end', str(msg) + '\n')
        logbox.see('end')
        logbox.configure(state='disabled')

    def poll():
        try:
            while True:
                item = q.get_nowait()
                if item[0] == 'log':
                    ui_log(item[1])
                elif item[0] == 'prog':
                    i, total = item[1], item[2]
                    prog.configure(maximum=max(total, 1), value=i)
                    status.set(f'{i} / {total}')
                elif item[0] == 'conflict':
                    ctx2, holder, ev = item[1], item[2], item[3]
                    try:
                        holder['decision'] = show_conflict_dialog(root, ctx2)
                    except Exception:
                        holder['decision'] = {'action': 'keep_both'}
                        ui_log(traceback.format_exc())
                    finally:
                        ev.set()
                elif item[0] == 'done':
                    start_btn.configure(state='normal')
                    s = item[1]
                    status.set('Готово')
                    msg = (f'Готово.\n\nОбработано: {s["updated"]}\nУже по стандарту: {s["skipped"]}\n'
                           f'Требуют проверки: {s["check"]}\nСлито: {s.get("merged", 0)}\n'
                           f'Ошибок: {s["errors"]}')
                    if s.get('backup'):
                        msg += f'\n\nРезервная копия и отчёт:\n{s["backup"]}'
                    messagebox.showinfo('Стандартизировать имена', msg)
                elif item[0] == 'error':
                    start_btn.configure(state='normal')
                    status.set('Ошибка')
                    ui_log(item[1])
                    messagebox.showerror('Стандартизировать имена', 'Произошла ошибка — подробности в логе.')
        except queue.Empty:
            pass
        root.after(100, poll)

    def start():
        folder = folder_var.get().strip().strip('"')
        if not os.path.isdir(folder):
            messagebox.showerror('Стандартизировать имена', 'Выберите существующую папку с MP3.')
            return
        remember_folder(folder)
        start_btn.configure(state='disabled')
        logbox.configure(state='normal')
        logbox.delete('1.0', 'end')
        logbox.configure(state='disabled')
        prog.configure(value=0)
        status.set('Работаю…')
        opts_ = dict(recursive=recursive_var.get(), number=number_var.get(),
                     online=online_var.get(), preview=preview_var.get())

        def resolve_conflict(ctx):
            holder = {'decision': None}
            ev = threading.Event()
            q.put(('conflict', ctx, holder, ev))
            ev.wait()
            return holder.get('decision') or {'action': 'keep_both'}

        def worker():
            try:
                summary = process_folder(folder, **opts_, conflict_resolver=resolve_conflict,
                                         log=lambda m: q.put(('log', m)),
                                         progress=lambda i, t: q.put(('prog', i, t)))
                q.put(('done', summary))
            except SystemExit as e:
                q.put(('error', str(e)))
            except Exception:
                q.put(('error', traceback.format_exc()))

        threading.Thread(target=worker, daemon=True).start()

    def on_close():
        cur = folder_var.get().strip().strip('"')
        if cur and os.path.isdir(cur):
            remember_folder(cur)
        root.destroy()

    start_btn.configure(command=start)
    root.protocol('WM_DELETE_WINDOW', on_close)
    root.after(100, poll)
    root.mainloop()
