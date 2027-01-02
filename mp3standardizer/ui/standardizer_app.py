# -*- coding: utf-8 -*-
"""Name standardization window (Tkinter). Uses mp3standardizer.core.standardize.

Both programs use this window: the full one passes library_factory=MixxxLibrary,
the standalone renamer runs it without a library.
"""
import gc
import os
import queue
import threading
import traceback

from .. import __version__
from ..core import product
from ..core.library import NullLibrary
from ..core.session import RunInterrupted
from ..core.settings import load_settings, save_settings
from ..core.standardize import process_folder
from ..i18n import tr
from . import dialogs as messagebox
from . import single_instance, theme
from .conflict_dialog import show_conflict_dialog
from .export import export_report, read_report
from .language import LanguageSelector
from .resume import ask_to_resume, ask_to_stop
from .update_dialog import maybe_show_update


def run_gui(initial_folder='', library_factory=NullLibrary, check_updates=False):
    """Show the window; it is opened again after the language is changed."""
    instance = single_instance.start([initial_folder])
    if instance is None:
        return
    state = {'folder': initial_folder, 'check_updates': check_updates, 'offer_resume': True,
             'instance': instance}
    try:
        while _run_window(state, library_factory):
            gc.collect()  # Tk objects of a closed window must not be freed later by a worker thread
            state.update(check_updates=False, offer_resume=False)
    finally:
        instance.close()


def _run_window(state, library_factory):
    """One life of the window. Returns True if it must be opened again."""
    import tkinter as tk
    from tkinter import ttk, filedialog

    initial_folder = state['folder']
    has_library = bool(library_factory.name)
    window_title = tr('Standardize names') if has_library else product.current().name
    running = {'active': False, 'stop': threading.Event(), 'close': False, 'closed': False, 'reopen': False}
    settings = load_settings()
    if not initial_folder:
        initial_folder = str(settings.get('last_folder') or '')

    def remember_folder(path):
        path = (path or '').strip().strip('"')
        if path:
            settings.update(load_settings(), last_folder=path)
            save_settings(settings)

    root = tk.Tk()
    theme.apply_theme(root)
    root.title(f'{window_title} · v{__version__}')
    root.geometry('900x680')
    root.minsize(760, 520)
    root.columnconfigure(0, weight=1)
    root.rowconfigure(3, weight=1)

    top = ttk.Frame(root, padding=10)
    top.grid(row=0, column=0, sticky='ew')
    top.columnconfigure(1, weight=1)
    ttk.Label(top, text=tr('MP3 folder:')).grid(row=0, column=0, sticky='w')
    folder_var = tk.StringVar(value=initial_folder)
    ttk.Entry(top, textvariable=folder_var).grid(row=0, column=1, sticky='ew', padx=6)

    def browse():
        cur = folder_var.get().strip().strip('"')
        start_dir = cur if os.path.isdir(cur) else (
            settings.get('last_folder') if os.path.isdir(str(settings.get('last_folder') or '')) else os.path.expanduser('~'))
        d = filedialog.askdirectory(title=tr('Choose a folder with MP3 files'), initialdir=start_dir)
        if d:
            d = os.path.normpath(d)
            folder_var.set(d)
            remember_folder(d)
    ttk.Button(top, text=tr('Browse…'), command=browse).grid(row=0, column=2)

    def reopen():
        running['reopen'] = True
        state['folder'] = folder_var.get()
        close()

    language = LanguageSelector(top, reopen)
    language.grid(row=0, column=3, padx=(16, 0))

    opts = ttk.LabelFrame(root, text=tr('Settings'), padding=10)
    opts.grid(row=1, column=0, sticky='ew', padx=10)
    recursive_var = tk.BooleanVar(value=False)
    number_var = tk.BooleanVar(value=False)
    online_var = tk.BooleanVar(value=True)
    preview_var = tk.BooleanVar(value=False)
    ttk.Checkbutton(opts, text=tr('Include subfolders'), variable=recursive_var).grid(row=0, column=0, sticky='w', padx=(0, 20))
    ttk.Checkbutton(opts, text=tr('Number files: 10. …, 20. …, 30. … (by the time they were added)'), variable=number_var).grid(row=0, column=1, sticky='w')
    ttk.Checkbutton(opts, text=tr('Look up album / year / genre / cover in Deezer and iTunes'), variable=online_var).grid(row=1, column=0, columnspan=2, sticky='w', pady=(6, 0))
    translit_var = tk.BooleanVar(value=bool(settings.get('fix_translit', False)))
    ttk.Checkbutton(opts, text=tr('Write Russian names that are in Latin letters in Cyrillic (Gruppa Krovi → Группа Крови)'),
                    variable=translit_var).grid(row=2, column=0, columnspan=2, sticky='w', pady=(6, 0))
    ttk.Checkbutton(opts, text=tr('Preview only (change nothing)'), variable=preview_var).grid(row=3, column=0, columnspan=2, sticky='w', pady=(6, 0))

    skip_var = tk.BooleanVar(value=True)
    ttk.Checkbutton(opts, text=tr('Skip files that an earlier run has already processed'),
                    variable=skip_var).grid(row=4, column=0, columnspan=2, sticky='w', pady=(6, 0))
    prefer_cued_var = tk.BooleanVar(value=bool(settings.get('prefer_cued_conflict', False)))
    prefer_bitrate_var = tk.BooleanVar(value=bool(settings.get('prefer_bitrate_conflict', False)))
    ttk.Label(opts, text=tr('If two files get the same name, keep automatically (the other one is deleted for '
                            'good):')).grid(row=5, column=0, columnspan=2, sticky='w', pady=(12, 0))
    if has_library:
        ttk.Checkbutton(opts, text=tr('the file with more Mixxx cues'), variable=prefer_cued_var).grid(
            row=6, column=0, columnspan=2, sticky='w', padx=(16, 0), pady=(6, 0))
    ttk.Checkbutton(opts, text=(tr('the file with the higher bitrate (if the number of cues is the same)')
                                if has_library else tr('the file with the higher bitrate')),
                    variable=prefer_bitrate_var).grid(row=7, column=0, columnspan=2, sticky='w', padx=(16, 0), pady=(6, 0))

    btns = ttk.Frame(root, padding=(10, 8))
    btns.grid(row=2, column=0, sticky='ew')
    btns.columnconfigure(1, weight=1)
    start_btn = ttk.Button(btns, text=tr('Standardize'), width=22, style='Accent.TButton')
    start_btn.grid(row=0, column=0, sticky='w')
    prog = ttk.Progressbar(btns, mode='determinate')
    prog.grid(row=0, column=1, sticky='ew', padx=10)
    status = tk.StringVar(value=tr('Ready'))
    ttk.Label(btns, textvariable=status).grid(row=0, column=2, sticky='e')
    last = {'report': ''}
    export_btn = ttk.Button(btns, text=tr('Save the report…'), state='disabled', command=lambda: export_report(
        root, tr('Renaming report'), read_report(last['report']) or logbox.get('1.0', 'end')))
    export_btn.grid(row=0, column=3, sticky='e', padx=(10, 0))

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

    def finish():
        running['active'] = False
        start_btn.configure(state='normal')
        export_btn.configure(state='normal')
        language.set_enabled(True)
        if running['close']:
            close()
        return running['closed']

    def poll():
        try:
            while not running['closed']:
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
                    last['report'] = item[1].get('report')
                    if finish():
                        return
                    s = item[1]
                    status.set(tr('Done'))
                    msg = (tr('Done.\n\nProcessed: {updated}\nAlready standard: {skipped}\n'
                              'Need review: {check}\nMerged: {merged}\nErrors: {errors}',
                              updated=s['updated'], skipped=s['skipped'], check=s['check'],
                              merged=s.get('merged', 0), errors=s['errors']))
                    if s.get('later'):
                        msg += '\n\n' + tr('Left for later: {later}. Continue the run to process these files again.', later=s['later'])
                    if s.get('report'):
                        msg += '\n\n' + tr('Report: {report}', report=s['report'])
                    messagebox.showinfo(window_title, msg)
                elif item[0] == 'interrupted':
                    if finish():
                        return
                    status.set(tr('The run is paused'))
                    ui_log(item[1])
                    messagebox.showwarning(window_title, item[1], parent=root)
                    offer_resume()
                elif item[0] == 'error':
                    if finish():
                        return
                    status.set(tr('Error'))
                    ui_log(item[1])
                    messagebox.showerror(window_title, tr('An error occurred; see the log for details.'))
        except queue.Empty:
            pass
        if not running['closed']:
            root.after(100, poll)

    def start():
        folder = folder_var.get().strip().strip('"')
        if not os.path.isdir(folder):
            messagebox.showerror(window_title, tr('Choose an existing folder with MP3 files.'))
            return
        remember_folder(folder)
        settings['prefer_cued_conflict'] = bool(prefer_cued_var.get())
        settings['fix_translit'] = bool(translit_var.get())
        settings['prefer_bitrate_conflict'] = bool(prefer_bitrate_var.get())
        save_settings(settings)
        run(folder, recursive=recursive_var.get(), number=number_var.get(), online=online_var.get(),
            preview=preview_var.get(), skip_processed=skip_var.get(),
            prefer_cued=has_library and prefer_cued_var.get(),
            prefer_bitrate=prefer_bitrate_var.get(), fix_translit=translit_var.get(),
            session_meta={'kind': 'standardize'})

    def offer_resume():
        session = ask_to_resume(root, pipeline=False)
        if session is not None:
            run(session.folder, session=session)

    def run(folder, **options):
        running['active'] = True
        running['stop'].clear()
        language.set_enabled(False)
        export_btn.configure(state='disabled')
        last['report'] = ''
        start_btn.configure(state='disabled')
        logbox.configure(state='normal')
        logbox.delete('1.0', 'end')
        logbox.configure(state='disabled')
        prog.configure(value=0)
        status.set(tr('Working…'))

        def resolve_conflict(ctx):
            holder = {'decision': None}
            ev = threading.Event()
            q.put(('conflict', ctx, holder, ev))
            ev.wait()
            return holder.get('decision') or {'action': 'keep_both'}

        def worker():
            try:
                summary = process_folder(folder, conflict_resolver=resolve_conflict,
                                         library=library_factory(), should_stop=running['stop'].is_set,
                                         conflicts_last=True,
                                         log=lambda m: q.put(('log', m)),
                                         progress=lambda i, t: q.put(('prog', i, t)), **options)
                q.put(('done', summary))
            except RunInterrupted as e:
                q.put(('interrupted', str(e)))
            except SystemExit as e:
                q.put(('error', str(e)))
            except Exception:
                q.put(('error', traceback.format_exc()))

        threading.Thread(target=worker, daemon=True).start()

    def close():
        running['closed'] = True
        root.destroy()

    def on_close():
        if running['active']:
            if not running['stop'].is_set() and ask_to_stop(root):
                running['close'] = True
                running['stop'].set()
                status.set(tr('Stopping after the current file…'))
            return
        cur = folder_var.get().strip().strip('"')
        if cur and os.path.isdir(cur):
            remember_folder(cur)
        close()

    start_btn.configure(command=start)
    root.protocol('WM_DELETE_WINDOW', on_close)
    single_instance.attach(root, state['instance'], lambda: running['active'],
                           lambda path: os.path.isdir(path) and folder_var.set(path))
    root.after(100, poll)
    if state['offer_resume']:
        root.after(200, offer_resume)
    if state['check_updates']:
        root.after(300, lambda: maybe_show_update(root))
    root.mainloop()
    return running['reopen']
