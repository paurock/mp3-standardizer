# -*- coding: utf-8 -*-
"""Step-by-step pipeline (Tkinter): choose tracks → standardize → Mixxx database → summary.

All business logic is in mp3standardizer.core (standardize, updater, pipeline).
This module holds only the interface and calls the core from a worker thread.
"""
import os
import queue
import threading
import time
import traceback
import tkinter as tk
from tkinter import ttk

from .. import __version__
from ..core import heal
from ..core.eta import RunClock, format_clock, format_duration
from ..core import mixxx as mx
from ..core import updater as up
from ..core.pipeline import (collect_folder_mp3s, collect_selected_mp3s, common_folder,
                             run_pipeline)
from ..core.settings import load_settings, save_settings
from ..core.session import RunInterrupted, unfinished_sessions
from ..i18n import N_, tr
from . import dialogs as messagebox
from . import file_picker, single_instance, theme
from .conflict_dialog import show_conflict_dialog
from .export import export_report, read_report
from .heal_dialog import HealDialog
from .language import LanguageSelector
from .resume import ask_to_stop, database_busy_text, warn_database_busy
from .update_dialog import maybe_show_update

STEPS = (N_('Select tracks'), N_('Track list'), N_('Mixxx database'), N_('Done'))


# --------------------------------------------------------------------------- GUI


class PipelineApp:
    def __init__(self, root, palette=None):
        self.root = root
        self.pal = theme.apply_theme(root, palette)
        self.settings = load_settings()
        self.q = queue.Queue()
        self.prefer_cued_var = tk.BooleanVar(
            value=bool(self.settings.get('prefer_cued_conflict', False)))
        self.prefer_bitrate_var = tk.BooleanVar(
            value=bool(self.settings.get('prefer_bitrate_conflict', False)))
        self.translit_var = tk.BooleanVar(value=bool(self.settings.get('fix_translit', False)))
        self.skip_var = tk.BooleanVar(value=True)
        self.recursive_var = tk.BooleanVar(value=False)
        self.number_var = tk.BooleanVar(value=False)
        self.online_var = tk.BooleanVar(value=True)
        self.db_var = tk.BooleanVar(value=True)
        self.stop_event = threading.Event()
        self.close_requested = False
        self.closed = False
        self.resumable = False
        self.source_type = None          # 'folder' | 'files'
        self.source_folder = ''
        self.selected_files = []
        self.checked = set()
        self.iid_to_path = {}
        self.current_step = 1
        self.running = False
        self.run_log_lines = []
        self.details_visible = False
        self.banner_problem = ''
        self.result = None        # (method, arguments) that shows the end of the last run
        self.database_busy = False
        self.names_report = ''    # report of the finished renaming stage
        self.progress = {}        # the last progress messages of the current run
        self._tick = 0

        self.root.geometry('1020x740')
        self.root.minsize(840, 660)
        self.root.columnconfigure(0, weight=1)

        self._build()
        self.root.protocol('WM_DELETE_WINDOW', self._on_close)
        self.root.after(100, self._poll)

    # ---- interface ----

    def _build(self):
        self.root.title(tr('Standardize MP3 and update Mixxx, step by step · v{version}', version=__version__))
        self._build_header()
        self._build_steps()
        self._build_nav()
        self._show_step(1)

    def _rebuild(self):
        """Redraw the window in another language at any moment, also during a run.

        The step, the source, the options and the progress or the result stay.
        """
        step, details = self.current_step, self.details_visible
        self.details_visible = False
        for child in self.root.winfo_children():
            child.destroy()
        self._build()
        if self.source_type:
            checked = set(self.checked)
            if self.source_type == 'files':
                self.recursive_chk.configure(state='disabled')
            self._show_source()
            self.checked = checked
            for iid in self.iid_to_path:
                self._refresh_row(iid)
            self._update_checked_ui()
        self._refresh_banner(self.banner_problem)
        if self.running:
            self._show_running()
            for show, arguments in self.progress.values():
                show(*arguments)
            if self.stop_event.is_set():
                self._show_stopping()
        elif self.result and step == 4:
            show, arguments = self.result
            show(*arguments)
            if details:
                self._toggle_details()
        self._show_step(step)

    def _build_header(self):
        header = ttk.Frame(self.root, padding=(14, 10, 14, 6))
        header.grid(row=0, column=0, sticky='ew')
        self.step_labels = []
        for i, name in enumerate(STEPS, 1):
            lbl = ttk.Label(header, text=f'{i}. {tr(name)}', style='Step.TLabel')
            lbl.pack(side='left', padx=(0, 20))
            self.step_labels.append(lbl)
        self.language = LanguageSelector(header, self._rebuild)
        self.language.pack(side='right')
        ttk.Separator(self.root, orient='horizontal').grid(row=1, column=0, sticky='new')
        # the step content is below the separator
        self.container = ttk.Frame(self.root, padding=(14, 10, 14, 6))
        self.container.grid(row=2, column=0, sticky='nsew')
        self.root.rowconfigure(2, weight=1)
        self.container.rowconfigure(0, weight=1)
        self.container.columnconfigure(0, weight=1)

    def _make_step_frame(self):
        f = ttk.Frame(self.container, padding=(4, 4))
        f.grid(row=0, column=0, sticky='nsew')
        return f

    def _build_steps(self):
        self._build_step1()
        self._build_step2()
        self._build_step3()
        self._build_step4()

    def _build_step1(self):
        f = self._make_step_frame()
        self.f1 = f
        ttk.Label(f, text=tr('Step 1. What should be processed?'), style='Title.TLabel').pack(anchor='w')
        ttk.Label(
            f,
            text=tr('Click “Choose files or folder…” and select one or more MP3 files, or select '
                    'nothing and click “Select” in the dialog to take the folder that is open '
                    'there. The next step shows the track list, where you can uncheck the tracks '
                    'you do not need.'),
            wraplength=940, justify='left').pack(anchor='w', pady=(6, 12))

        self.banner = ttk.LabelFrame(f, text=tr('Attention'), padding=10)
        self.banner_var = tk.StringVar(value='')
        ttk.Label(self.banner, textvariable=self.banner_var, style='Bold.TLabel', wraplength=900,
                  justify='left').pack(anchor='w', pady=(0, 8))
        self.banner_continue = ttk.Button(self.banner, text=tr('Continue'), style='Accent.TButton',
                                          command=self._continue_run)
        self.banner_heal = ttk.Button(self.banner, text=tr('Check and heal'), style='Accent.TButton',
                                      command=self.open_heal)
        self.banner_forget = ttk.Button(self.banner, text=tr('Start over'), command=self._forget_run)

        row = ttk.Frame(f)
        row.pack(anchor='w', pady=(0, 12))
        self.source_row = row
        ttk.Button(row, text=tr('Choose files or folder…'), style='Accent.TButton',
                   command=self._pick_source).pack(side='left')
        ttk.Button(row, text=tr('Check and heal an interrupted process'),
                   command=self.open_heal).pack(side='left', padx=(10, 0))

        self.source_var = tk.StringVar(value=tr('No source selected'))
        ttk.Label(f, textvariable=self.source_var, wraplength=940, justify='left').pack(anchor='w')
        self.found_var = tk.StringVar(value='')
        ttk.Label(f, textvariable=self.found_var, style='Bold.TLabel').pack(anchor='w', pady=(4, 12))

        opts = ttk.LabelFrame(f, text=tr('Standardization settings'), padding=10)
        opts.pack(fill='x', anchor='w')
        self.recursive_chk = ttk.Checkbutton(
            opts, text=tr('Include subfolders (for the selected folder)'),
            variable=self.recursive_var, command=self._on_recursive_toggle)
        self.recursive_chk.grid(row=0, column=0, sticky='w', padx=(0, 20))
        ttk.Checkbutton(
            opts, text=tr('Number files: 10., 20., 30. … (by the time they were added)'),
            variable=self.number_var).grid(row=0, column=1, sticky='w')
        ttk.Checkbutton(
            opts, text=tr('Look up album / year / genre / cover in Deezer and iTunes'),
            variable=self.online_var).grid(row=1, column=0, columnspan=2, sticky='w', pady=(6, 0))
        ttk.Checkbutton(
            opts, text=tr('Write Russian names that are in Latin letters in Cyrillic (Gruppa Krovi → Группа Крови)'),
            variable=self.translit_var, command=self._save_preferences
        ).grid(row=2, column=0, columnspan=2, sticky='w', pady=(6, 0))
        ttk.Checkbutton(
            opts, text=tr('Skip files that an earlier run has already processed'), variable=self.skip_var
        ).grid(row=3, column=0, columnspan=2, sticky='w', pady=(6, 0))
        ttk.Label(opts, text=tr('If two files get the same name, keep automatically (the other one is deleted for '
                                'good):')).grid(row=4, column=0, columnspan=2, sticky='w', pady=(12, 0))
        ttk.Checkbutton(
            opts, text=tr('the file with more Mixxx cues'),
            variable=self.prefer_cued_var, command=self._save_preferences
        ).grid(row=5, column=0, columnspan=2, sticky='w', padx=(16, 0), pady=(6, 0))
        ttk.Checkbutton(
            opts, text=tr('the file with the higher bitrate (if the number of cues is the same)'),
            variable=self.prefer_bitrate_var, command=self._save_preferences
        ).grid(row=6, column=0, columnspan=2, sticky='w', padx=(16, 0), pady=(6, 0))
        ttk.Label(
            opts, style='Muted.TLabel', wraplength=900, justify='left',
            text=tr('Tracks are numbered in the order the files were added. The audio is never '
                    'changed, only the name, tags and cover.')).grid(
            row=7, column=0, columnspan=2, sticky='w', pady=(8, 0))

    def _build_step2(self):
        f = self._make_step_frame()
        self.f2 = f
        ttk.Label(f, text=tr('Step 2. Selected tracks'), style='Title.TLabel').pack(anchor='w')
        ttk.Label(
            f,
            text=tr('Click a row to check or uncheck it. Only checked tracks will be processed.'),
            wraplength=940, justify='left').pack(anchor='w', pady=(6, 8))

        bar = ttk.Frame(f)
        bar.pack(fill='x', pady=(0, 6))
        ttk.Button(bar, text=tr('Check all'), command=self._check_all).pack(side='left')
        ttk.Button(bar, text=tr('Uncheck all'), command=self._uncheck_all).pack(side='left', padx=(8, 0))
        self.checked_var = tk.StringVar(value='')
        ttk.Label(bar, textvariable=self.checked_var, style='Bold.TLabel').pack(side='right')

        tree_frame = ttk.Frame(f)
        tree_frame.pack(fill='both', expand=True)
        tree_frame.rowconfigure(0, weight=1)
        tree_frame.columnconfigure(0, weight=1)
        self.tree = ttk.Treeview(
            tree_frame, columns=('check', 'name', 'folder'), show='headings',
            selectmode='browse', height=16)
        self.tree.heading('check', text='✓')
        self.tree.heading('name', text=tr('File'))
        self.tree.heading('folder', text=tr('Folder'))
        self.tree.column('check', width=44, minwidth=44, stretch=False, anchor='center')
        self.tree.column('name', width=340, minwidth=160, stretch=True, anchor='w')
        self.tree.column('folder', width=500, minwidth=160, stretch=True, anchor='w')
        self.tree.tag_configure('off', foreground=self.pal['muted'])
        self.tree.grid(row=0, column=0, sticky='nsew')
        vsb = ttk.Scrollbar(tree_frame, orient='vertical', command=self.tree.yview)
        vsb.grid(row=0, column=1, sticky='ns')
        hsb = ttk.Scrollbar(tree_frame, orient='horizontal', command=self.tree.xview)
        hsb.grid(row=1, column=0, sticky='ew')
        self.tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        self.tree.bind('<Button-1>', self._on_tree_click)
        self.tree.bind('<space>', self._on_tree_space)

    def _build_step3(self):
        f = self._make_step_frame()
        self.f3 = f
        ttk.Label(f, text=tr('Step 3. Update the Mixxx database? (optional)'), style='Title.TLabel').pack(anchor='w')
        ttk.Label(
            f,
            text=tr('Names and tags will be standardized. If you like, paths and metadata in the '
                    'Mixxx database can be updated right after that. Cues, hotcues, BPM, beatgrid, '
                    'key, rating, comments, playlists, crates and history are kept. If the box is '
                    'unchecked, the database does not change.'),
            wraplength=940, justify='left').pack(anchor='w', pady=(6, 12))

        self.db_chk = ttk.Checkbutton(
            f, text=tr('Update paths and metadata in the Mixxx database after standardization'),
            variable=self.db_var, command=self._on_db_toggle)
        self.db_chk.pack(anchor='w', pady=(0, 10))

        info = ttk.LabelFrame(f, text=tr('Mixxx database'), padding=10)
        info.pack(fill='x', anchor='w')
        info.columnconfigure(1, weight=1)
        self.db_path_var = tk.StringVar(value=mx.default_mixxx_db())
        self.log_path_var = tk.StringVar(value=mx.default_rename_log())
        rows = [
            (tr('Mixxx database:'), self.db_path_var),
            (tr('Rename log:'), self.log_path_var),
        ]
        for r, (label, var) in enumerate(rows):
            ttk.Label(info, text=label).grid(row=r, column=0, sticky='nw', padx=(0, 10), pady=2)
            ttk.Label(info, textvariable=var, wraplength=740, justify='left').grid(
                row=r, column=1, sticky='w', pady=2)
        ttk.Label(
            info, style='Muted.TLabel', wraplength=860, justify='left',
            text=tr('Mixxx must be closed. All log changes that have not been applied yet are applied, '
                    'including earlier runs. They are written at once and checked; on any problem the '
                    'database stays as it was. No copy of the database is made.')).grid(
            row=2, column=0, columnspan=2, sticky='w', pady=(8, 0))

        self.mixxx_status_lbl = ttk.Label(f, text='', style='Bold.TLabel', anchor='w', justify='left')
        self.mixxx_status_lbl.pack(anchor='w', pady=(12, 0))

    def _build_step4(self):
        f = self._make_step_frame()
        self.f4 = f
        self.final_title_var = tk.StringVar(value='')
        self.final_title_lbl = ttk.Label(
            f, textvariable=self.final_title_var, style='FinalTitle.TLabel',
            anchor='center', justify='center')
        self.final_title_lbl.pack(pady=(12, 6))
        self.final_msg_var = tk.StringVar(value='')
        ttk.Label(
            f, textvariable=self.final_msg_var, style='Big.TLabel',
            wraplength=900, justify='center').pack(pady=(0, 10))
        self.summary_var = tk.StringVar(value='')
        ttk.Label(
            f, textvariable=self.summary_var, justify='left',
            wraplength=900).pack(anchor='w', padx=24, pady=(0, 10))

        self.run_frame = ttk.Frame(f)
        self.prog = ttk.Progressbar(self.run_frame, mode='determinate', maximum=1, value=0)
        self.prog.pack(fill='x', pady=(0, 6))
        self.stage_var = tk.StringVar(value='')
        ttk.Label(self.run_frame, textvariable=self.stage_var).pack(anchor='w')
        self.counts_var = tk.StringVar(value='')
        ttk.Label(self.run_frame, textvariable=self.counts_var, style='Bold.TLabel').pack(anchor='w', pady=(4, 0))
        self.run_hint_var = tk.StringVar(value='')
        ttk.Label(
            self.run_frame, textvariable=self.run_hint_var,
            wraplength=900, justify='left').pack(anchor='w', pady=(4, 0))
        self.stop_btn = ttk.Button(self.run_frame, text=tr('Stop after the current file'), command=self._stop_run)
        self.stop_btn.pack(anchor='w', pady=(10, 0))
        self.run_frame.pack(fill='x', padx=24, pady=(0, 10))

        tools = ttk.Frame(f)
        tools.pack()
        self.heal_btn = ttk.Button(tools, text=tr('Check and heal'), command=self.open_heal)
        self.heal_btn.pack(side='right', padx=(8, 0))
        self.details_btn = ttk.Button(
            tools, text=tr('Show details ▸'), command=self._toggle_details, state='disabled')
        self.details_btn.pack(side='left')

        exports = ttk.Frame(f)
        exports.pack(pady=(8, 0))
        self.export_names_btn = ttk.Button(exports, text=tr('Save the renaming report…'),
                                           command=self._export_names, state='disabled')
        self.export_names_btn.pack(side='left')
        self.export_database_btn = ttk.Button(exports, text=tr('Save the database report…'),
                                              command=self._export_database, state='disabled')
        self.export_database_btn.pack(side='left', padx=(8, 0))

        self.details_frame = ttk.Frame(f)
        self.details_frame.rowconfigure(0, weight=1)
        self.details_frame.columnconfigure(0, weight=1)
        self.details_text = tk.Text(
            self.details_frame, wrap='word', height=12, font=('Consolas', 9), state='disabled')
        theme.style_text(self.details_text, self.pal)
        self.details_text.grid(row=0, column=0, sticky='nsew')
        dsb = ttk.Scrollbar(self.details_frame, orient='vertical', command=self.details_text.yview)
        dsb.grid(row=0, column=1, sticky='ns')
        self.details_text.configure(yscrollcommand=dsb.set)

    def _build_nav(self):
        self.nav = ttk.Frame(self.root, padding=(14, 8, 14, 12))
        self.nav.grid(row=3, column=0, sticky='ew')
        self.back_btn = ttk.Button(self.nav, text=tr('Back'), width=14, command=self._go_back)
        self.next_btn = ttk.Button(self.nav, text=tr('Next'), width=38, command=self._go_next,
                                   style='Accent.TButton')
        self.close_btn = ttk.Button(self.nav, text=tr('Close'), width=14, command=self._on_close)

    # ---- steps and navigation ----

    def _show_step(self, n):
        self.current_step = n
        frames = {1: self.f1, 2: self.f2, 3: self.f3, 4: self.f4}
        frames[n].tkraise()
        for i, lbl in enumerate(self.step_labels, 1):
            if i < n:
                lbl.configure(style='StepDone.TLabel')
            elif i == n:
                lbl.configure(style='StepCurrent.TLabel')
            else:
                lbl.configure(style='Step.TLabel')
        if n == 3:
            self._refresh_db_info()
            self._refresh_mixxx_status()
        self._update_nav()

    def _update_nav(self):
        step = self.current_step
        for b in (self.back_btn, self.next_btn, self.close_btn):
            b.pack_forget()
        self.heal_btn.configure(state='disabled' if self.running else 'normal')
        self._update_exports()
        if step == 4:
            self.close_btn.pack(side='right')
            self.next_btn.pack(side='right', padx=(0, 8))
            self.next_btn.configure(command=self._restart)
        else:
            self.next_btn.pack(side='right')
            self.next_btn.configure(command=self._go_next)
            self.back_btn.configure(text=tr('Back'), command=self._go_back)
            if step > 1:
                self.back_btn.pack(side='left')
        if self.running:
            for b in (self.back_btn, self.next_btn, self.close_btn):
                b.configure(state='disabled')
            return
        if step == 1:
            self.next_btn.configure(text=tr('Next'), state='normal' if self.selected_files else 'disabled')
        elif step == 2:
            self.back_btn.configure(state='normal')
            self.next_btn.configure(text=tr('Next'), state='normal' if self.checked else 'disabled')
        elif step == 3:
            self.back_btn.configure(state='normal')
            self.next_btn.configure(
                text=tr('Standardize and update the database') if self.db_var.get() else tr('Standardize'),
                state='normal')
        elif step == 4:
            if self.resumable:
                self.next_btn.configure(text=tr('Continue from where it stopped'), state='normal',
                                        command=self._continue_run)
                self.back_btn.pack(side='left')
                self.back_btn.configure(text=tr('Start over'), state='normal', command=self._forget_run)
            else:
                self.next_btn.configure(text=tr('Start over'), state='normal', command=self._restart)
            self.close_btn.configure(state='normal')

    def _go_back(self):
        if self.running:
            return
        if self.current_step == 2:
            self._show_step(1)
        elif self.current_step == 3:
            self._show_step(2)

    def _go_next(self):
        if self.running:
            return
        if self.current_step == 1:
            if not self.selected_files:
                messagebox.showwarning(tr('Step 1'), tr('First choose a folder or individual MP3 files.'), parent=self.root)
                return
            self._show_step(2)
        elif self.current_step == 2:
            if not self.checked:
                messagebox.showwarning(tr('Step 2'), tr('No tracks are checked.'), parent=self.root)
                return
            self._show_step(3)
        elif self.current_step == 3:
            self._start_run()

    # ---- interrupted runs ----

    def check_state(self):
        """Look for an unfinished run at once and for other damage in the background."""
        self._refresh_banner()

        def worker():
            try:
                self.q.put(('needs_heal', heal.quick_check()))
            except Exception:
                pass  # only a hint: the full check is always available
        threading.Thread(target=worker, daemon=True).start()

    def _refresh_banner(self, problem=''):
        """Shown only if the user has to do something before the usual work.

        A database that lags behind the log is not such a case: the next run updates it.
        """
        self.banner_problem = problem
        sessions = unfinished_sessions() if not self.running else []
        for widget in (self.banner, self.banner_continue, self.banner_heal, self.banner_forget):
            widget.pack_forget()
        if sessions:
            self.banner.configure(text=tr('Unfinished run'))
            if sessions[0].stage == 'db':
                text = tr('{run}\nThe files are ready, but the Mixxx database has not been updated. It is not damaged. '
                          'Click “Continue” to finish, and do not open Mixxx before that.', run=sessions[0].describe())
            else:
                text = tr('{run}\nClick “Continue”: the program goes on from the same file, nothing has to be selected '
                          'again.', run=sessions[0].describe())
            self.banner_var.set(text)
            self.banner_continue.pack(side='left', padx=(0, 8))
            self.banner_forget.pack(side='left')
        elif problem == 'steps':
            self.banner.configure(text=tr('One step before you start'))
            self.banner_var.set(tr(
                'Last time the program was stopped in the middle of a file. Click “Check and heal”, then '
                'choose a folder and work as usual.'))
            self.banner_heal.pack(side='left')
        else:
            return
        self.banner.pack(fill='x', anchor='w', pady=(0, 12), before=self.source_row)

    def _continue_run(self):
        sessions = unfinished_sessions()
        if sessions and not self.running:
            self.continue_session(sessions[0])

    def continue_session(self, session):
        self._run(session.files, session.folder, session=session)

    def _forget_run(self):
        """Start over: the only way to lose the saved progress, so always ask."""
        sessions = unfinished_sessions()
        if self.running:
            return
        if sessions:
            if not messagebox.askyesno(
                    tr('Start over'),
                    tr('The saved progress of this run will be forgotten:\n{run}\n\nFiles that are already '
                       'renamed stay renamed. Continue?', run=sessions[0].describe()), parent=self.root):
                return
            sessions[0].discard()
        self._restart()

    def open_heal(self):
        if not self.running:
            HealDialog(self.root, on_continue=self.continue_session, on_close=self._refresh_banner)

    def _stop_run(self):
        self.stop_event.set()
        self._show_stopping()

    def _show_stopping(self):
        self.stop_btn.configure(state='disabled')
        self.final_msg_var.set(tr('Stopping after the current file…'))

    def _restart(self):
        if self.running:
            return
        self.source_type = None
        self.source_folder = ''
        self.selected_files = []
        self.checked.clear()
        self.iid_to_path.clear()
        self.tree.delete(*self.tree.get_children())
        self.source_var.set(tr('No source selected'))
        self.found_var.set('')
        self.checked_var.set('')
        self.recursive_chk.configure(state='normal')
        self.final_title_var.set('')
        self.final_msg_var.set('')
        self.summary_var.set('')
        self.details_frame.pack_forget()
        self.details_visible = False
        self.details_btn.configure(text=tr('Show details ▸'), state='disabled')
        self.final_title_lbl.configure(style='FinalTitle.TLabel')
        self._reset_log()
        self.resumable = False
        self.result = None
        self._refresh_banner()
        self._show_step(1)

    def _save_preferences(self):
        self.settings = load_settings()  # the language may have been saved meanwhile
        self.settings['prefer_cued_conflict'] = bool(self.prefer_cued_var.get())
        self.settings['fix_translit'] = bool(self.translit_var.get())
        self.settings['prefer_bitrate_conflict'] = bool(self.prefer_bitrate_var.get())
        save_settings(self.settings)

    def _on_close(self):
        self._save_preferences()
        if self.running and self.database_busy:
            warn_database_busy(self.root)
            return
        if self.running:
            if not self.stop_event.is_set() and ask_to_stop(self.root):
                self.close_requested = True
                self.stop_event.set()
                self.final_msg_var.set(tr('Stopping after the current file…'))
            return
        if self.source_folder and os.path.isdir(self.source_folder):
            self._remember_folder(self.source_folder)
        self.closed = True
        self.root.destroy()

    # ---- choosing the source ----

    def _start_dir(self):
        cur = self.settings.get('last_folder') or ''
        if cur and os.path.isdir(str(cur)):
            return str(cur)
        return os.path.expanduser('~')

    def _remember_folder(self, path):
        path = (path or '').strip().strip('"')
        if path:
            self.settings['last_folder'] = path
            save_settings(self.settings)

    def open_path(self, path):
        """Take a folder or an MP3 file given at launch."""
        if self.running or self.closed or not os.path.exists(path):
            return
        if self.current_step != 1:
            self._show_step(1)
        self._take_source('folder', path) if os.path.isdir(path) else self._take_source('files', [path])

    def _pick_source(self):
        kind, value = file_picker.pick_files_or_folder(
            self.root, self._start_dir(),
            tr('Choose MP3 files or a folder (“Select” without files takes the open folder)'))
        self._take_source(kind, value)

    def _take_source(self, kind, value):
        if kind == 'files':
            files = collect_selected_mp3s(value)
            if not files:
                messagebox.showwarning(tr('Choose files'), tr('There are no MP3 files among the '
                                                          'selected files.'), parent=self.root)
                return
            self.source_type = 'files'
            self.selected_files = files
            self.source_folder = common_folder(files)
            self.recursive_chk.configure(state='disabled')
            self.recursive_var.set(False)
            self._remember_folder(self.source_folder)
            self.source_var.set(tr('Individual files: {files_count}', files_count=len(files)))
            self.found_var.set(tr('MP3 files selected: {files_count}', files_count=len(files)))
            self._fill_tree()
            self._update_nav()
        elif kind == 'folder':
            d = os.path.normpath(value)
            if not os.path.isdir(d):
                messagebox.showerror(tr('Folder not found'), tr('Folder not found:\n{d}', d=d), parent=self.root)
                return
            self.source_type = 'folder'
            self.source_folder = d
            self.recursive_chk.configure(state='normal')
            self._remember_folder(d)
            self._rescan_source()

    def _on_recursive_toggle(self):
        if self.source_type == 'folder' and not self.running:
            self._rescan_source()

    def _rescan_source(self):
        if not self.source_type or not self.source_folder:
            return
        if self.source_type == 'folder':
            if not os.path.isdir(self.source_folder):
                messagebox.showerror(tr('Folder not found'), tr('Folder not found:\n{source_folder}',
                                                            source_folder=self.source_folder), parent=self.root)
                return
            self.selected_files = collect_folder_mp3s(self.source_folder, bool(self.recursive_var.get()))
        self._show_source()

    def _show_source(self):
        if self.source_type == 'folder':
            rec = bool(self.recursive_var.get())
            self.source_var.set(tr('Folder: {source_folder}', source_folder=self.source_folder) + (tr(' (including subfolders)') if rec else ''))
            self.found_var.set(tr('MP3 files found: {selected_files_count}',
                                  selected_files_count=len(self.selected_files)))
        else:
            self.source_var.set(tr('Individual files: {selected_files_count}',
                                   selected_files_count=len(self.selected_files)))
            self.found_var.set(tr('MP3 files selected: {selected_files_count}',
                                  selected_files_count=len(self.selected_files)))
        self._fill_tree()
        self._update_nav()

    # ---- track list ----

    def _fill_tree(self):
        self.tree.delete(*self.tree.get_children())
        self.iid_to_path.clear()
        self.checked.clear()
        for i, path in enumerate(self.selected_files):
            iid = f'f{i}'
            self.iid_to_path[iid] = path
            self.tree.insert(
                '', 'end', iid=iid,
                values=('☑', os.path.basename(path), os.path.dirname(path)), tags=())
            self.checked.add(iid)
        self._update_checked_ui()

    def _toggle_row(self, iid):
        if iid not in self.iid_to_path:
            return
        if iid in self.checked:
            self.checked.discard(iid)
        else:
            self.checked.add(iid)
        self._refresh_row(iid)
        self._update_checked_ui()

    def _refresh_row(self, iid):
        path = self.iid_to_path.get(iid)
        if not path:
            return
        on = iid in self.checked
        self.tree.item(
            iid, values=('☑' if on else '☐', os.path.basename(path), os.path.dirname(path)),
            tags=() if on else ('off',))

    def _update_checked_ui(self):
        total = len(self.iid_to_path)
        chosen = len(self.checked)
        self.checked_var.set(tr('Checked: {chosen} of {total}', chosen=chosen, total=total))
        if self.current_step == 2:
            self._update_nav()

    def _on_tree_click(self, event):
        region = self.tree.identify('region', event.x, event.y)
        if region not in ('cell', 'tree'):
            return None
        row = self.tree.identify_row(event.y)
        if not row:
            return None
        self.tree.selection_set(row)
        self._toggle_row(row)
        return 'break'

    def _on_tree_space(self, _event):
        row = self.tree.focus()
        if row:
            self._toggle_row(row)
        return 'break'

    def _check_all(self):
        self.checked = set(self.iid_to_path)
        for iid in self.iid_to_path:
            self._refresh_row(iid)
        self._update_checked_ui()

    def _uncheck_all(self):
        self.checked.clear()
        for iid in self.iid_to_path:
            self._refresh_row(iid)
        self._update_checked_ui()

    # ---- step 3: database ----

    def _on_db_toggle(self):
        self._refresh_mixxx_status()
        self._update_nav()

    def _refresh_db_info(self):
        self.db_path_var.set(mx.default_mixxx_db())
        self.log_path_var.set(mx.default_rename_log())

    def _refresh_mixxx_status(self):
        if not hasattr(self, 'mixxx_status_lbl'):
            return
        if self.running:
            return
        state = mx.is_mixxx_running()
        if state is True:
            self.mixxx_status_lbl.configure(
                text=tr('⚠ Mixxx is running. Close Mixxx before starting.'), style='Error.TLabel')
        elif state is None:
            self.mixxx_status_lbl.configure(
                text=tr('⚠ Could not check whether Mixxx is running. Close it before starting.'), style='Error.TLabel')
        else:
            self.mixxx_status_lbl.configure(
                text=tr('✓ Mixxx is not running. You can continue.'), style='Success.TLabel')

    # ---- run (step 4) ----

    def _reset_log(self):
        self.run_log_lines = []
        self.run_hint_var.set('')
        try:
            self.details_text.configure(state='normal')
            self.details_text.delete('1.0', 'end')
            self.details_text.configure(state='disabled')
        except Exception:
            pass

    def _append_log(self, msg):
        self.run_log_lines.append(str(msg))
        s = str(msg).strip()
        if s:
            self.run_hint_var.set(s if len(s) <= 150 else s[:147] + '…')

    def _start_run(self):
        if self.running:
            return
        files = [self.iid_to_path[iid] for iid in self.tree.get_children() if iid in self.checked]
        if not files:
            messagebox.showwarning(tr('Step 2'), tr('No tracks are checked.'), parent=self.root)
            return
        if mx.is_mixxx_running() is not False:
            messagebox.showwarning(
                tr('Mixxx is running'),
                tr('Mixxx is running. Close Mixxx and try again, otherwise the database and the '
                   'files may get out of sync.'),
                parent=self.root)
            self._refresh_mixxx_status()
            return

        do_db = bool(self.db_var.get())
        if do_db:
            msg = (tr('Tracks to process: {files_count}.\nAfter standardization the Mixxx database '
                      'will be updated.\n\n', files_count=len(files))
                   + tr('Mixxx must be closed. Continue?'))
            if not messagebox.askyesno(tr('Standardization and database update'), msg, parent=self.root):
                return

        folder = self.source_folder or common_folder(files)
        self._save_preferences()
        self._run(files, folder, do_db=do_db, number=bool(self.number_var.get()),
                  online=bool(self.online_var.get()), skip_processed=bool(self.skip_var.get()),
                  prefer_cued=bool(self.prefer_cued_var.get()),
                  prefer_bitrate=bool(self.prefer_bitrate_var.get()), fix_translit=bool(self.translit_var.get()))

    def _run(self, files, folder, **options):
        """Run the pipeline in a worker thread and show its progress."""
        self.stop_event.clear()
        self.resumable = False
        self.running = True
        self.database_busy = False
        self.names_report = ''
        self.result = None
        self.progress = {'prog': (self._show_position, (0, len(files)))}
        self.clock = RunClock()
        self._reset_log()
        self._show_running()
        self._show_position(0, len(files))
        self._show_step(4)  # also disables the navigation buttons (running=True)

        def log_cb(m):
            self.q.put(('log', m))

        def prog_cb(i, t):
            self.q.put(('prog', i, t))

        def stage_cb(text, mode='std'):
            self.q.put(('stage', text, mode))

        def resolve_conflict(ctx):
            holder = {'decision': None}
            ev = threading.Event()
            self.q.put(('conflict', ctx, holder, ev))
            ev.wait()
            return holder.get('decision') or {'action': 'keep_both'}

        def worker():
            try:
                payload = run_pipeline(
                    files, folder, log=log_cb, progress=prog_cb, conflict_resolver=resolve_conflict,
                    stage=stage_cb, should_stop=self.stop_event.is_set, conflicts_last=True,
                    observer=lambda state: self.q.put(('file', state)),
                    files_done=lambda std: self.q.put(('files_done', std)), **options)
                self.q.put(('done', payload))
            except RunInterrupted as ex:
                self.q.put(('run_interrupted', str(ex)))
            except (Exception, SystemExit) as ex:
                if isinstance(ex, SystemExit):
                    msg = str(ex)
                else:
                    msg = traceback.format_exc()
                self.q.put(('run_error', msg))

        threading.Thread(target=worker, daemon=True).start()

    def _show_running(self):
        self.final_title_lbl.configure(style='FinalInfo.FinalTitle.TLabel')
        self.final_title_var.set(tr('Working…'))
        self.final_msg_var.set(tr('You can close the window: the run stops after the current file and '
                                  'continues at the next launch. Details appear when it finishes.'))
        self.summary_var.set('')
        self.run_frame.pack(fill='x', padx=24, pady=(0, 10))
        self.prog.stop()
        self.stage_var.set(tr('Standardizing names…'))
        self.run_hint_var.set('')
        self.counts_var.set('')
        self.stop_btn.configure(state='normal')
        self.details_btn.configure(state='disabled', text=tr('Show details ▸'))
        self.details_frame.pack_forget()
        self.details_visible = False

    def _show_position(self, number, total):
        self.prog.configure(mode='determinate', maximum=max(total, 1), value=number)

    def _show_stage(self, text, mode):
        self.stage_var.set(text)
        self.prog.stop()
        self.database_busy = mode == 'busy'
        if self.database_busy:  # the database is updated as a whole
            self.final_title_lbl.configure(style='FinalWarn.FinalTitle.TLabel')
            self.final_title_var.set(tr('The Mixxx database is being updated'))
            self.final_msg_var.set(database_busy_text())
            self.stop_btn.configure(state='disabled')
            self._show_time()
            self.prog.configure(mode='indeterminate')
            self.prog.start(12)
        else:
            self.prog.configure(mode='determinate')

    def _show_progress(self, state):
        self.clock.update(state['work_left'])
        self.counts_var.set(
            tr('Processed {updated} / already standard {skipped} / need review {check} / merged {merged} / '
               'errors {errors}', **{k: state[k] for k in ('updated', 'skipped', 'check', 'merged', 'errors')}))
        self.stage_var.set(tr('File {number} of {total}: {name}', number=min(state['done'] + 1, state['total']),
                              total=state['total'], name=os.path.basename(state['file'])))
        self._show_time()

    def _show_time(self):
        if self.database_busy:
            self.run_hint_var.set(tr('Passed: {passed}. The files are done, only the database is left.',
                                     passed=format_duration(self.clock.elapsed())))
        else:
            self.run_hint_var.set(format_clock(self.clock))

    def _payload(self):
        """Result of the last finished run, or {}."""
        show, arguments = self.result or (None, ())
        return arguments[0] if show == self._on_done else {}

    def _update_exports(self):
        """Each report can be saved as soon as its stage is finished."""
        names = self.names_report or (self.result and not self.running)
        self.export_names_btn.configure(state='normal' if names else 'disabled')
        self.export_database_btn.configure(state='normal' if self._payload().get('do_db') else 'disabled')

    def _export_names(self):
        export_report(self.root, tr('Renaming report'),
                      read_report(self.names_report) or '\n'.join(self.run_log_lines))

    def _export_database(self):
        payload = self._payload()
        text = (read_report((payload.get('db_result') or {}).get('report')) or payload.get('plan_text')
                or tr('The database needs no changes.'))
        if payload.get('db_error'):
            text = tr('Database update ERROR: ') + payload['db_error'] + '\n\n' + text
        export_report(self.root, tr('Mixxx database report'), text)

    def _toggle_details(self):
        if self.running:
            return
        if self.details_visible:
            self.details_frame.pack_forget()
            self.details_visible = False
            self.details_btn.configure(text=tr('Show details ▸'))
        else:
            self.details_frame.pack(fill='both', expand=True, padx=24, pady=(8, 0))
            self.details_visible = True
            self.details_btn.configure(text=tr('Hide details ▾'))
            self.details_text.see('1.0')

    def _set_details_text(self, text):
        self.details_text.configure(state='normal')
        self.details_text.delete('1.0', 'end')
        self.details_text.insert('1.0', text)
        self.details_text.configure(state='disabled')

    def _on_done(self, payload):
        self.running = False
        self.result = (self._on_done, (payload,))
        if self.close_requested:
            self._on_close()
            return
        self.prog.stop()
        self.prog.configure(mode='determinate')
        self.run_frame.pack_forget()
        self.details_btn.configure(state='normal', text=tr('Show details ▸'))

        std = payload['std']
        do_db = payload['do_db']
        db_result = payload.get('db_result')
        db_error = payload.get('db_error') or ''
        pc = payload.get('plan_counts') or {}
        self.resumable = bool(std.get('later') or db_error)

        brief = []
        brief.append(
            tr('Standardization: processed {updated}, already standard {skipped}, need review '
               '{check}, errors {errors}.',
               updated=std['updated'], skipped=std['skipped'], check=std['check'], errors=std['errors']))
        db_bad_integrity = False
        db_warnings = []
        if do_db:
            if db_error:
                first = db_error.strip().splitlines()[-1] if db_error.strip() else tr('unknown '
                                                                                      'error')
                brief.append(tr('Mixxx database: not updated: {first}', first=first))
            else:
                res = db_result or {}
                db_warnings = res.get('warnings') or []
                db_bad_integrity = res.get('integrity') not in ('ok', up.NOT_REQUIRED, None, '')
                changed = sum(res.get(k, 0) for k in ('applied', 'metadata_only', 'repaired', 'deleted', 'orphans'))
                if changed == 0:
                    brief.append(tr('Mixxx database: no changes were needed.'))
                else:
                    brief.append(
                        tr('Mixxx database: paths updated {applied}, metadata only '
                           '{metadata_only}, records deleted {deleted}.',
                           applied=res.get('applied', 0), metadata_only=res.get('metadata_only', 0),
                           deleted=res.get('deleted', 0)))
                if pc.get('conflicts') or pc.get('not_found'):
                    brief.append(
                        tr('Not applied: conflicts {conflicts}, not found {not_found} (details '
                           'below).',
                           conflicts=pc.get('conflicts', 0), not_found=pc.get('not_found', 0)))
                if res.get('backup'):
                    brief.append(tr('Database backup: {backup}', backup=res['backup']))
                if res.get('report'):
                    brief.append(tr('Database report: {report}', report=res['report']))
                if db_warnings:
                    brief.append(tr('Database warnings: {db_warnings_count} (details below).',
                                    db_warnings_count=len(db_warnings)))
        if std.get('later'):
            brief.append(tr('Left for later: {later}. Continue the run to process these files again.',
                            later=std['later']))
        if std.get('report'):
            brief.append(tr('Report: {report}', report=std['report']))
        self.summary_var.set('\n'.join(brief))

        std_ok = std.get('errors', 0) == 0
        check_note = (tr('\nNeed review: {check} (listed in the details).', check=std['check'])
                      if std.get('check') else '')
        if not std_ok:
            self.final_title_lbl.configure(style='FinalError.FinalTitle.TLabel')
            self.final_title_var.set(tr('Standardization finished with errors'))
            self.final_msg_var.set(
                tr('Files with errors: {errors}. Some tracks may be unchanged; see the details '
                   'below.',
                   errors=std['errors']))
        elif not do_db:
            self.final_title_lbl.configure(style='FinalSuccess.FinalTitle.TLabel')
            self.final_title_var.set(tr('All done!'))
            self.final_msg_var.set(tr('Names are standardized.') + check_note)
        elif db_error:
            self.final_title_lbl.configure(style='FinalWarn.FinalTitle.TLabel')
            self.final_title_var.set(tr('Names are standardized, but the Mixxx database was not '
                                        'updated'))
            self.final_msg_var.set(tr('Standardization is done. The database could not be updated; '
                                      'see the details below.'))
        elif db_bad_integrity:
            self.final_title_lbl.configure(style='FinalError.FinalTitle.TLabel')
            self.final_title_var.set(tr('Names are standardized, but the database check failed'))
            self.final_msg_var.set(
                tr('The database was updated, but PRAGMA integrity_check did not return “ok”; see '
                   'the details below.'))
        elif pc.get('conflicts') or pc.get('not_found') or db_warnings:
            self.final_title_lbl.configure(style='FinalWarn.FinalTitle.TLabel')
            self.final_title_var.set(tr('Names are standardized, the Mixxx database is updated'))
            self.final_msg_var.set(tr('There are remarks (conflicts or warnings); see the details '
                                      'below.') + check_note)
        else:
            self.final_title_lbl.configure(style='FinalSuccess.FinalTitle.TLabel')
            self.final_title_var.set(tr('All done!'))
            self.final_msg_var.set(tr('Names are standardized and the Mixxx database is updated.') + check_note)

        self._set_details_text('\n'.join(self.run_log_lines))
        self._update_nav()

    def _on_run_error(self, msg, interrupted=False):
        if self.running:
            self._append_log(tr('ERROR: ') + str(msg))
        self.running = False
        self.result = (self._on_run_error, (msg, interrupted))
        self.resumable = interrupted
        if self.close_requested:
            self._on_close()
            return
        self.prog.stop()
        self.prog.configure(mode='determinate')
        self.run_frame.pack_forget()
        self.details_btn.configure(state='normal', text=tr('Show details ▸'))
        self.final_title_lbl.configure(style='FinalError.FinalTitle.TLabel')
        self.final_title_var.set(tr('The work was not completed'))
        self.final_msg_var.set(tr('An error occurred; see the details below. Check the log and '
                                  'start again if needed.'))
        if interrupted:
            self.final_title_lbl.configure(style='FinalWarn.FinalTitle.TLabel')
            self.final_title_var.set(tr('The run is paused'))
            self.final_msg_var.set(msg)
        self.summary_var.set('')
        self._set_details_text('\n'.join(self.run_log_lines))
        self._update_nav()

    # ---- event queue from the worker thread ----

    def _report(self, kind, show, *arguments):
        """Show a progress message and keep it for _rebuild()."""
        self.progress[kind] = (show, arguments)
        show(*arguments)

    def _poll(self):
        if self.closed:
            return
        try:
            while not self.closed:
                item = self.q.get_nowait()
                kind = item[0]
                if kind == 'log':
                    self._append_log(item[1])
                elif kind == 'prog':
                    self._report(kind, self._show_position, *item[1:])
                elif kind == 'file':
                    self._report(kind, self._show_progress, item[1])
                elif kind == 'files_done':
                    self.names_report = item[1].get('report') or ''
                    self._update_exports()
                elif kind == 'needs_heal':
                    if item[1] and not self.running:
                        self._refresh_banner(item[1])
                elif kind == 'stage':
                    self.progress.pop('file', None)
                    self._report(kind, self._show_stage, item[1], item[2])
                elif kind == 'conflict':
                    ctx2, holder, ev = item[1], item[2], item[3]
                    asked = time.monotonic()
                    try:
                        holder['decision'] = show_conflict_dialog(self.root, ctx2)
                    except Exception:
                        holder['decision'] = {'action': 'keep_both'}
                        self._append_log(traceback.format_exc())
                    finally:
                        self.clock.pause(time.monotonic() - asked)
                        ev.set()
                elif kind == 'done':
                    self._on_done(item[1])
                elif kind == 'run_error':
                    self._on_run_error(item[1])
                elif kind == 'run_interrupted':
                    self._on_run_error(item[1], interrupted=True)
        except queue.Empty:
            pass
        if self.closed:
            return
        self._tick += 1
        if self._tick % 10 == 0 and self.running:
            self._show_time()
        if self._tick % 30 == 0 and self.current_step == 3 and not self.running:
            self._refresh_mixxx_status()
        self.root.after(100, self._poll)


# --------------------------------------------------------------------------- launch


def run_gui(check_updates=False, paths=()):
    """Open the window, or show the one that is already open and pass `paths` to it."""
    instance = single_instance.start(paths)
    if instance is None:
        return
    try:
        root = tk.Tk()
        app = PipelineApp(root)
        # the reference keeps the application from being garbage collected during mainloop
        root._pipeline_app = app
        single_instance.attach(root, instance, lambda: app.running, app.open_path)
        if check_updates:
            root.after(300, lambda: maybe_show_update(root))
        root.after(200, app.check_state)
        if paths:
            root.after(250, lambda: app.open_path(paths[0]))
        root.mainloop()
    finally:
        instance.close()
