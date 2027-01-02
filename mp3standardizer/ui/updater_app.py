# -*- coding: utf-8 -*-
"""Mixxx database update window (Tkinter). Uses mp3standardizer.core.updater."""
import os
import queue
import threading
import time
import traceback

from ..core import mixxx as mx
from ..core.updater import *  # noqa: F401,F403
from ..core.updater import integrity_text
from ..i18n import tr
from . import theme


def run_gui():
    import tkinter as tk
    from tkinter import ttk, messagebox, filedialog
    from .. import __version__

    root = tk.Tk()
    theme.apply_theme(root)
    root.title(tr('Update paths in Mixxx from the standardization log · v{version}', version=__version__))
    root.geometry('1100x680')
    root.minsize(900, 580)
    root.columnconfigure(0, weight=1)
    root.rowconfigure(3, weight=1)
    root.rowconfigure(5, weight=1)

    db_path = mx.default_mixxx_db()
    log_path = mx.default_rename_log()
    backup_dir = mx.default_db_backup_dir()
    old_dupes_dir = mx.default_old_dupes_dir()

    top = ttk.Frame(root, padding=10)
    top.grid(row=0, column=0, sticky='ew')
    top.columnconfigure(1, weight=1)
    db_var = tk.StringVar(value=db_path)
    log_var = tk.StringVar(value=log_path)
    ttk.Label(top, text=tr('Mixxx database:')).grid(row=0, column=0, sticky='w')
    ttk.Entry(top, textvariable=db_var).grid(row=0, column=1, sticky='ew', padx=6)
    db_browse_btn = ttk.Button(top, text=tr('Choose…'), width=12)
    db_browse_btn.grid(row=0, column=2, sticky='e')
    ttk.Label(top, text=tr('Log:')).grid(row=1, column=0, sticky='w', pady=(4, 0))
    ttk.Entry(top, textvariable=log_var).grid(row=1, column=1, sticky='ew', padx=6, pady=(4, 0))
    log_browse_btn = ttk.Button(top, text=tr('Choose…'), width=12)
    log_browse_btn.grid(row=1, column=2, sticky='e', pady=(4, 0))

    def pick_db():
        initial = os.path.dirname(db_var.get().strip().strip('"'))
        if not os.path.isdir(initial):
            initial = os.path.dirname(db_path)
        p = filedialog.askopenfilename(
            title=tr('Choose the Mixxx database (mixxxdb.sqlite)'),
            initialdir=initial,
            filetypes=[(tr('Mixxx database'), '*.sqlite'), (tr('All files'), '*.*')])
        if p:
            db_var.set(os.path.normpath(p))

    def pick_log():
        initial = os.path.dirname(log_var.get().strip().strip('"'))
        if not os.path.isdir(initial):
            initial = os.path.dirname(log_path)
        p = filedialog.askopenfilename(
            title=tr('Choose the rename log (rename_log.jsonl)'),
            initialdir=initial,
            filetypes=[(tr('Rename log'), '*.jsonl'), (tr('All files'), '*.*')])
        if p:
            log_var.set(os.path.normpath(p))

    db_browse_btn.configure(command=pick_db)
    log_browse_btn.configure(command=pick_log)

    opts = ttk.LabelFrame(root, text=tr('Settings'), padding=10)
    opts.grid(row=1, column=0, sticky='ew', padx=10)
    move_old_var = tk.BooleanVar(value=False)
    scan_var = tk.BooleanVar(value=True)
    ttk.Checkbutton(opts, text=tr('Move old duplicates to a folder on the desktop'),
                    variable=move_old_var).grid(row=0, column=0, sticky='w')
    ttk.Label(opts, text=old_dupes_dir, style='Muted.TLabel').grid(row=1, column=0, sticky='w', padx=(22, 0))
    ttk.Checkbutton(opts, text=tr('Search the whole library if the file is not in its database '
                                  'folder (slower)'),
                    variable=scan_var).grid(row=2, column=0, sticky='w', pady=(6, 0))

    backup_preview_var = tk.StringVar()
    backup_note_var = tk.StringVar()
    ttk.Separator(opts, orient='horizontal').grid(row=3, column=0, sticky='ew', pady=(8, 6))
    ttk.Label(opts, text=tr('Backup of the existing Mixxx database before applying:')).grid(row=4, column=0, sticky='w')
    ttk.Label(opts, textvariable=backup_preview_var, style='Accent.TLabel',
              wraplength=1040, justify='left').grid(row=5, column=0, sticky='w', padx=(12, 0), pady=(2, 0))
    ttk.Label(opts, textvariable=backup_note_var, style='Muted.TLabel',
              wraplength=1040, justify='left').grid(row=6, column=0, sticky='w', padx=(12, 0))
    ttk.Label(opts, text=tr('Mixxx must be closed. The database is backed up before every update; '
                            'no changes are made without a backup.'),
              style='Muted.TLabel').grid(row=7, column=0, sticky='w', pady=(6, 0))

    def update_backup_preview():
        suggested, _ = backup_path_for(backup_dir)
        backup_preview_var.set(suggested)
        stamp = os.path.splitext(os.path.basename(suggested))[0]
        if stamp.startswith('mixxxdb_'):
            stamp = stamp[len('mixxxdb_'):]
        backup_note_var.set(tr('The file is created automatically BEFORE any database change. It '
                               'is named by the date and time you click “Apply update”; the report '
                               'is saved next to it as update_report_') + stamp + '.txt')

    update_backup_preview()

    btns = ttk.Frame(root, padding=(10, 8))
    btns.grid(row=2, column=0, sticky='ew')
    btns.columnconfigure(2, weight=1)
    check_btn = ttk.Button(btns, text=tr('Check'), width=16)
    check_btn.grid(row=0, column=0, sticky='w')
    apply_btn = ttk.Button(btns, text=tr('Apply update'), width=24, state='disabled',
                           style='Accent.TButton')
    apply_btn.grid(row=0, column=1, sticky='w', padx=8)
    status = tk.StringVar(value=tr('Ready to check'))
    ttk.Label(btns, textvariable=status).grid(row=0, column=3, sticky='e')

    cols = ('status', 'old', 'new', 'title')
    tree = ttk.Treeview(root, columns=cols, show='headings', height=12, selectmode='browse')
    tree.heading('status', text=tr('Status'))
    tree.heading('old', text=tr('Old path'))
    tree.heading('new', text=tr('New path'))
    tree.heading('title', text=tr('Track / details'))
    tree.column('status', width=200, stretch=False)
    tree.column('old', width=340)
    tree.column('new', width=340)
    tree.column('title', width=150)
    tree.grid(row=3, column=0, sticky='nsew', padx=(10, 0), pady=(0, 6))
    tscr = ttk.Scrollbar(root, orient='vertical', command=tree.yview)
    tscr.grid(row=3, column=1, sticky='ns', pady=(0, 6))
    tree.configure(yscrollcommand=tscr.set)

    detail = tk.Text(root, wrap='word', height=12, state='disabled', font=('Segoe UI', 9))
    theme.style_text(detail)
    detail.grid(row=5, column=0, sticky='nsew', padx=(10, 0), pady=(0, 10))
    dscr = ttk.Scrollbar(root, orient='vertical', command=detail.yview)
    dscr.grid(row=5, column=1, sticky='ns', pady=(0, 10))
    detail.configure(yscrollcommand=dscr.set)

    q = queue.Queue()
    state = {'plan': None, 'items': []}

    def set_detail(text):
        detail.configure(state='normal')
        detail.delete('1.0', 'end')
        detail.insert('1.0', text)
        detail.configure(state='disabled')

    def fill_plan(plan):
        state['plan'] = plan
        state['items'] = plan.get('items') or []
        for iid in tree.get_children():
            tree.delete(iid)
        for i, it in enumerate(state['items']):
            title = ''
            if it.get('artist') or it.get('title'):
                title = f"{it.get('artist') or ''} — {it.get('title') or ''}".strip(' —')
            new_show = it.get('new_path', '')
            if it.get('status') == 'delete_merged' and not new_show:
                new_show = tr('free the path (file kept: ') + str(it.get('merged_into', '')) + ')'
            if it.get('status') == 'delete_auto_duplicate':
                new_show = (tr('delete the duplicate; the path goes to loc.id={keep_loc_id}: '
                               '{target_path}',
                               keep_loc_id=it.get('keep_loc_id'), target_path=it.get('target_path', '')))
            tree.insert('', 'end', iid=str(i), values=(
                tr(STATUS_LABEL.get(it.get('status'), str(it.get('status')))),
                it.get('old_path', ''),
                new_show,
                title,
            ))
        set_detail(format_plan(plan, with_details=False))
        c = plan_counts(plan)
        can_apply = (c['update'] + c['metadata'] + c['delete_merged'] + c['delete_auto_duplicate']) > 0
        apply_btn.configure(state='normal' if can_apply else 'disabled')
        status.set(tr('Checked: to update {update}, metadata {metadata}, to delete (merge) '
                      '{delete_merged}, Mixxx duplicates {delete_auto_duplicate}, conflicts '
                      '{conflicts}, not found {not_found}',
                      update=c['update'], metadata=c['metadata'], delete_merged=c['delete_merged'],
                      delete_auto_duplicate=c['delete_auto_duplicate'], conflicts=c['conflicts'],
                      not_found=c['not_found']))
        if not state['items']:
            set_detail(format_plan(plan) + tr('\n\nNo changes: nothing to apply.'))

    def on_select(_event=None):
        sel = tree.selection()
        if not sel:
            return
        try:
            it = state['items'][int(sel[0])]
        except Exception:
            return
        set_detail('\n'.join(format_item(it, with_details=True)))

    def poll():
        try:
            while True:
                item = q.get_nowait()
                if item[0] == 'plan':
                    check_btn.configure(state='normal')
                    fill_plan(item[1])
                    update_backup_preview()
                elif item[0] == 'applied':
                    check_btn.configure(state='normal')
                    apply_btn.configure(state='disabled')
                    update_backup_preview()
                    res = item[1]
                    set_detail(format_apply_result(res))
                    status.set(tr('Done'))
                    msg = (tr('The update has been applied.\n\nPaths updated: {applied}\n'
                              'Metadata only: {metadata_only}\nRecords deleted (merge/Mixxx '
                              'duplicates): {deleted}\nIntegrity check: {integrity}',
                              applied=res['applied'], metadata_only=res['metadata_only'],
                              deleted=res['deleted'], integrity=integrity_text(res.get('integrity'))))
                    if res.get('backup'):
                        msg += tr('\n\nDatabase backup:\n{backup}', backup=res['backup'])
                    if res.get('warnings'):
                        msg += tr('\n\nWarnings: {warnings_count} (details in the window)',
                                  warnings_count=len(res['warnings']))
                    messagebox.showinfo(tr('Update paths in Mixxx'), msg)
                elif item[0] == 'error':
                    check_btn.configure(state='normal')
                    apply_btn.configure(state='normal' if state.get('plan') else 'disabled')
                    status.set(tr('Error'))
                    update_backup_preview()
                    set_detail(item[1])
                    messagebox.showerror(tr('Update paths in Mixxx'), tr('An error occurred; see the '
                                                                     'window for details.'))
        except queue.Empty:
            pass
        root.after(100, poll)

    def start_check():
        db_sel = db_var.get().strip().strip('"')
        log_sel = log_var.get().strip().strip('"')
        if not db_sel or not os.path.isfile(db_sel):
            messagebox.showinfo(tr('Update paths in Mixxx'),
                                tr('Mixxx database not found:\n{db_sel}\n\nChoose the '
                                   'mixxxdb.sqlite file with the “Choose…” button.',
                                   db_sel=db_sel or tr('(path not specified)')))
            return
        if not log_sel or not os.path.isfile(log_sel):
            messagebox.showinfo(tr('Update paths in Mixxx'),
                                tr('Rename log not found:\n{log_sel}\n\nChoose the '
                                   'rename_log.jsonl file with the “Choose…” button.',
                                   log_sel=log_sel or tr('(path not specified)')))
            return
        check_btn.configure(state='disabled')
        apply_btn.configure(state='disabled')
        status.set(tr('Checking…'))
        set_detail(tr('Reading the log and the Mixxx database…'))
        scan = bool(scan_var.get())

        def worker():
            try:
                plan = build_plan(db_path=db_sel, log_path=log_sel, scan_library=scan)
                q.put(('plan', plan))
            except Exception:
                q.put(('error', traceback.format_exc()))

        threading.Thread(target=worker, daemon=True).start()

    def start_apply():
        plan = state.get('plan')
        if not plan:
            return
        if mx.is_mixxx_running() is not False:
            messagebox.showerror(tr('Update paths in Mixxx'), tr('Mixxx is running or its state is '
                                                             'unknown. Close Mixxx and try again.'))
            return
        c = plan_counts(plan)
        ts = time.strftime('%Y%m%d_%H%M%S')
        backup_file, ts = backup_path_for(backup_dir, ts)
        stamp = os.path.splitext(os.path.basename(backup_file))[0]
        if stamp.startswith('mixxxdb_'):
            stamp = stamp[len('mixxxdb_'):]
        backup_preview_var.set(backup_file)
        report_file = os.path.join(backup_dir, f'update_report_{stamp}.txt')
        msg = (tr('Apply the changes to the Mixxx database?\n\n'
                  'Paths to update: {update}\nMetadata only: {metadata}\n'
                  'Records to delete (merge): {delete_merged}\n'
                  'Duplicates created by Mixxx to delete: {delete_auto_duplicate}\n'
                  'Conflicts and records that were not found are not applied.\n\n'
                  'The existing Mixxx database will be backed up first:\n'
                  '{backup_file}\n\nThe report will be saved next to it:\n'
                  '{report_file}\n\nContinue?',
                  update=c['update'], metadata=c['metadata'], delete_merged=c['delete_merged'],
                  delete_auto_duplicate=c['delete_auto_duplicate'], backup_file=backup_file,
                  report_file=report_file))
        if not messagebox.askyesno(tr('Update paths in Mixxx'), msg):
            update_backup_preview()
            return
        check_btn.configure(state='disabled')
        apply_btn.configure(state='disabled')
        status.set(tr('Applying…'))
        move_old = bool(move_old_var.get())

        def worker():
            try:
                res = apply_plan(plan, move_old=move_old, backup_dir=backup_dir, old_dupes_dir=old_dupes_dir,
                                 log=lambda m: None, ts=ts)
                q.put(('applied', res))
            except Exception:
                q.put(('error', traceback.format_exc()))

        threading.Thread(target=worker, daemon=True).start()

    tree.bind('<<TreeviewSelect>>', on_select)
    check_btn.configure(command=start_check)
    apply_btn.configure(command=start_apply)
    root.after(100, poll)
    root.mainloop()
