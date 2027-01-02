# -*- coding: utf-8 -*-
"""Пошаговый пайплайн (Tkinter): выбор треков → стандартизация → база Mixxx → итог.

Вся бизнес-логика — в mp3standardizer.core (standardize, updater, pipeline).
Здесь только интерфейс и вызовы ядра из рабочего потока.
"""
import os
import queue
import sys
import threading
import traceback
import tkinter as tk
from tkinter import ttk, messagebox

from .. import __version__
from ..core import mixxx as mx
from ..core import updater as up
from ..core.pipeline import (collect_folder_mp3s, collect_selected_mp3s, common_folder,
                             run_pipeline)
from ..core.settings import load_settings, save_settings
from . import file_picker, theme
from .conflict_dialog import show_conflict_dialog

STEPS = ('Выбор треков', 'Список треков', 'База Mixxx', 'Готово')


# --------------------------------------------------------------------------- GUI


class PipelineApp:
    def __init__(self, root, palette=None):
        self.root = root
        self.pal = theme.apply_theme(root, palette)
        self.settings = load_settings()
        self.q = queue.Queue()
        self.prefer_cued_var = tk.BooleanVar(
            value=bool(self.settings.get('prefer_cued_conflict', False)))
        self.source_type = None          # 'folder' | 'files'
        self.source_folder = ''
        self.selected_files = []
        self.checked = set()
        self.iid_to_path = {}
        self.current_step = 1
        self.running = False
        self.run_log_lines = []
        self.details_visible = False
        self._tick = 0

        self.root.title(f'Стандартизация MP3 и обновление Mixxx — по шагам · v{__version__}')
        self.root.geometry('1020x680')
        self.root.minsize(840, 600)
        self.root.columnconfigure(0, weight=1)

        self._build_header()
        self._build_steps()
        self._build_nav()
        self._show_step(1)
        self.root.protocol('WM_DELETE_WINDOW', self._on_close)
        self.root.after(100, self._poll)

    # ---- интерфейс ----

    def _build_header(self):
        header = ttk.Frame(self.root, padding=(14, 10, 14, 6))
        header.grid(row=0, column=0, sticky='ew')
        self.step_labels = []
        for i, name in enumerate(STEPS, 1):
            lbl = ttk.Label(header, text=f'{i}. {name}', style='Step.TLabel')
            lbl.pack(side='left', padx=(0, 20))
            self.step_labels.append(lbl)
        ttk.Separator(self.root, orient='horizontal').grid(row=1, column=0, sticky='new')
        # содержимое шагов лежит ниже разделителя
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
        ttk.Label(f, text='Шаг 1. Что обработать?', style='Title.TLabel').pack(anchor='w')
        ttk.Label(
            f,
            text='Нажмите «Выбрать файлы или папку…» и отметьте один или несколько MP3-файлов '
                 'либо не отмечайте ничего и нажмите в окне кнопку «Выбрать» — тогда будет взята '
                 'папка, открытая в этом окне. На следующем шаге появится список треков, '
                 'где можно снять лишние галочки.',
            wraplength=940, justify='left').pack(anchor='w', pady=(6, 12))

        row = ttk.Frame(f)
        row.pack(anchor='w', pady=(0, 12))
        ttk.Button(row, text='Выбрать файлы или папку…', style='Accent.TButton',
                   command=self._pick_source).pack(side='left')

        self.source_var = tk.StringVar(value='Источник не выбран')
        ttk.Label(f, textvariable=self.source_var, wraplength=940, justify='left').pack(anchor='w')
        self.found_var = tk.StringVar(value='')
        ttk.Label(f, textvariable=self.found_var, style='Bold.TLabel').pack(anchor='w', pady=(4, 12))

        opts = ttk.LabelFrame(f, text='Настройки стандартизации', padding=10)
        opts.pack(fill='x', anchor='w')
        self.recursive_var = tk.BooleanVar(value=False)
        self.number_var = tk.BooleanVar(value=False)
        self.online_var = tk.BooleanVar(value=True)
        self.recursive_chk = ttk.Checkbutton(
            opts, text='Включая подпапки (для выбранной папки)',
            variable=self.recursive_var, command=self._on_recursive_toggle)
        self.recursive_chk.grid(row=0, column=0, sticky='w', padx=(0, 20))
        ttk.Checkbutton(
            opts, text='Нумеровать файлы: 10., 20., 30. … (по времени добавления)',
            variable=self.number_var).grid(row=0, column=1, sticky='w')
        ttk.Checkbutton(
            opts, text='Искать альбом / год / жанр / обложку в Deezer и iTunes',
            variable=self.online_var).grid(row=1, column=0, columnspan=2, sticky='w', pady=(6, 0))
        ttk.Checkbutton(
            opts, text='При конфликте автоматически оставлять файл с метками Mixxx',
            variable=self.prefer_cued_var, command=self._save_conflict_preference
        ).grid(row=2, column=0, columnspan=2, sticky='w', pady=(6, 0))
        ttk.Label(
            opts, style='Muted.TLabel', wraplength=900, justify='left',
            text='Нумерация идёт по выбранным трекам в порядке времени добавления файла. '
                 'Звук не изменяется — только имя, теги и обложка.').grid(
            row=3, column=0, columnspan=2, sticky='w', pady=(8, 0))

    def _build_step2(self):
        f = self._make_step_frame()
        self.f2 = f
        ttk.Label(f, text='Шаг 2. Список выбранных треков', style='Title.TLabel').pack(anchor='w')
        ttk.Label(
            f,
            text='Нажмите на строку, чтобы снять или поставить галочку. Обработаны будут только отмеченные треки.',
            wraplength=940, justify='left').pack(anchor='w', pady=(6, 8))

        bar = ttk.Frame(f)
        bar.pack(fill='x', pady=(0, 6))
        ttk.Button(bar, text='Отметить все', command=self._check_all).pack(side='left')
        ttk.Button(bar, text='Снять все', command=self._uncheck_all).pack(side='left', padx=(8, 0))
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
        self.tree.heading('name', text='Файл')
        self.tree.heading('folder', text='Папка')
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
        ttk.Label(f, text='Шаг 3. Обновить базу Mixxx? (необязательно)', style='Title.TLabel').pack(anchor='w')
        ttk.Label(
            f,
            text='Имена и теги будут приведены к стандарту. При желании сразу после этого можно обновить '
                 'пути и метаданные в базе Mixxx — метки, хоткью, BPM, beatgrid, тональность, рейтинг, '
                 'комментарии, плейлисты, крейты и история сохранятся. Если галочку снять, база не изменится.',
            wraplength=940, justify='left').pack(anchor='w', pady=(6, 12))

        self.db_var = tk.BooleanVar(value=True)
        self.db_chk = ttk.Checkbutton(
            f, text='После стандартизации обновить пути и метаданные в базе Mixxx',
            variable=self.db_var, command=self._on_db_toggle)
        self.db_chk.pack(anchor='w', pady=(0, 10))

        info = ttk.LabelFrame(f, text='База Mixxx и бэкап', padding=10)
        info.pack(fill='x', anchor='w')
        info.columnconfigure(1, weight=1)
        self.db_path_var = tk.StringVar(value=mx.default_mixxx_db())
        self.log_path_var = tk.StringVar(value=mx.default_rename_log())
        self.backup_preview_var = tk.StringVar(value='')
        rows = [
            ('База Mixxx:', self.db_path_var),
            ('Журнал переименований:', self.log_path_var),
            ('Бэкап базы при изменениях:', self.backup_preview_var),
        ]
        for r, (label, var) in enumerate(rows):
            ttk.Label(info, text=label).grid(row=r, column=0, sticky='nw', padx=(0, 10), pady=2)
            ttk.Label(info, textvariable=var, wraplength=740, justify='left').grid(
                row=r, column=1, sticky='w', pady=2)
        ttk.Label(
            info, style='Muted.TLabel', wraplength=860, justify='left',
            text='Перед изменением базы бэкап создаётся автоматически; существующие бэкапы не перезаписываются. '
                 'Обновляются все ещё не применённые изменения из журнала, включая текущий запуск. '
                 'После обновления выполняется проверка целостности базы.').grid(
            row=3, column=0, columnspan=2, sticky='w', pady=(8, 0))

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
        self.run_hint_var = tk.StringVar(value='')
        ttk.Label(
            self.run_frame, textvariable=self.run_hint_var, style='Muted.TLabel',
            wraplength=900, justify='left').pack(anchor='w', pady=(4, 0))
        self.run_frame.pack(fill='x', padx=24, pady=(0, 10))

        self.details_btn = ttk.Button(
            f, text='Показать подробности ▸', command=self._toggle_details, state='disabled')
        self.details_btn.pack()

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
        self.back_btn = ttk.Button(self.nav, text='Назад', width=14, command=self._go_back)
        self.next_btn = ttk.Button(self.nav, text='Далее', width=38, command=self._go_next,
                                   style='Accent.TButton')
        self.close_btn = ttk.Button(self.nav, text='Закрыть', width=14, command=self._on_close)

    # ---- шаги и навигация ----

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
        if step == 4:
            self.close_btn.pack(side='right')
            self.next_btn.pack(side='right', padx=(0, 8))
            self.next_btn.configure(command=self._restart)
        else:
            self.next_btn.pack(side='right')
            self.next_btn.configure(command=self._go_next)
            if step > 1:
                self.back_btn.pack(side='left')
        if self.running:
            for b in (self.back_btn, self.next_btn, self.close_btn):
                b.configure(state='disabled')
            return
        if step == 1:
            self.next_btn.configure(text='Далее', state='normal' if self.selected_files else 'disabled')
        elif step == 2:
            self.back_btn.configure(state='normal')
            self.next_btn.configure(text='Далее', state='normal' if self.checked else 'disabled')
        elif step == 3:
            self.back_btn.configure(state='normal')
            self.next_btn.configure(
                text='Стандартизировать и обновить базу' if self.db_var.get() else 'Стандартизировать',
                state='normal')
        elif step == 4:
            self.next_btn.configure(text='Начать заново', state='normal', command=self._restart)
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
                messagebox.showwarning('Шаг 1', 'Сначала выберите папку или отдельные MP3-файлы.', parent=self.root)
                return
            self._show_step(2)
        elif self.current_step == 2:
            if not self.checked:
                messagebox.showwarning('Шаг 2', 'Не отмечено ни одного трека.', parent=self.root)
                return
            self._show_step(3)
        elif self.current_step == 3:
            self._start_run()

    def _restart(self):
        if self.running:
            return
        self.source_type = None
        self.source_folder = ''
        self.selected_files = []
        self.checked.clear()
        self.iid_to_path.clear()
        self.tree.delete(*self.tree.get_children())
        self.source_var.set('Источник не выбран')
        self.found_var.set('')
        self.checked_var.set('')
        self.recursive_chk.configure(state='normal')
        self.final_title_var.set('')
        self.final_msg_var.set('')
        self.summary_var.set('')
        self.details_frame.pack_forget()
        self.details_visible = False
        self.details_btn.configure(text='Показать подробности ▸', state='disabled')
        self.final_title_lbl.configure(style='FinalTitle.TLabel')
        self._reset_log()
        self._show_step(1)

    def _save_conflict_preference(self):
        self.settings['prefer_cued_conflict'] = bool(self.prefer_cued_var.get())
        save_settings(self.settings)

    def _on_close(self):
        self._save_conflict_preference()
        if self.running:
            messagebox.showwarning(
                'Идёт обработка', 'Дождитесь окончания работы — окно пока нельзя закрыть.', parent=self.root)
            return
        if self.source_folder and os.path.isdir(self.source_folder):
            self._remember_folder(self.source_folder)
        self.root.destroy()

    # ---- выбор источника ----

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

    def _pick_source(self):
        kind, value = file_picker.pick_files_or_folder(
            self.root, self._start_dir(),
            'Выберите MP3-файлы или папку («Выбрать» без файлов — взять открытую папку)')
        if kind == 'files':
            files = collect_selected_mp3s(value)
            if not files:
                messagebox.showwarning('Выбор файлов', 'Среди выбранных файлов нет MP3.', parent=self.root)
                return
            self.source_type = 'files'
            self.selected_files = files
            self.source_folder = common_folder(files)
            self.recursive_chk.configure(state='disabled')
            self.recursive_var.set(False)
            self._remember_folder(self.source_folder)
            self.source_var.set(f'Отдельные файлы: {len(files)}')
            self.found_var.set(f'Выбрано MP3: {len(files)}')
            self._fill_tree()
            self._update_nav()
        elif kind == 'folder':
            d = os.path.normpath(value)
            if not os.path.isdir(d):
                messagebox.showerror('Папка не найдена', f'Папка не найдена:\n{d}', parent=self.root)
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
                messagebox.showerror('Папка не найдена', f'Папка не найдена:\n{self.source_folder}', parent=self.root)
                return
            rec = bool(self.recursive_var.get())
            self.selected_files = collect_folder_mp3s(self.source_folder, rec)
            self.source_var.set(f'Папка: {self.source_folder}' + (' (включая подпапки)' if rec else ''))
            self.found_var.set(f'Найдено MP3: {len(self.selected_files)}')
        else:
            self.source_var.set(f'Отдельные файлы: {len(self.selected_files)}')
            self.found_var.set(f'Выбрано MP3: {len(self.selected_files)}')
        self._fill_tree()
        self._update_nav()

    # ---- список треков ----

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
        self.checked_var.set(f'Выбрано: {chosen} из {total}')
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

    # ---- шаг 3: база ----

    def _on_db_toggle(self):
        self._refresh_mixxx_status()
        self._update_nav()

    def _refresh_db_info(self):
        self.db_path_var.set(mx.default_mixxx_db())
        self.log_path_var.set(mx.default_rename_log())
        try:
            backup_file, _ = up.backup_path_for(None)
        except Exception:
            backup_file = ''
        self.backup_preview_var.set(backup_file or 'будет создан автоматически перед изменениями')

    def _refresh_mixxx_status(self):
        if not hasattr(self, 'mixxx_status_lbl'):
            return
        if self.running:
            return
        state = mx.is_mixxx_running()
        if state is True:
            self.mixxx_status_lbl.configure(
                text='⚠ Mixxx сейчас запущен — перед запуском закройте Mixxx.', style='Error.TLabel')
        elif state is None:
            self.mixxx_status_lbl.configure(
                text='⚠ Не удалось проверить Mixxx — закройте его перед запуском.', style='Error.TLabel')
        else:
            self.mixxx_status_lbl.configure(
                text='✓ Mixxx не запущен — можно продолжать.', style='Success.TLabel')

    # ---- запуск (шаг 4) ----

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
            messagebox.showwarning('Шаг 2', 'Не отмечено ни одного трека.', parent=self.root)
            return
        if mx.is_mixxx_running() is not False:
            messagebox.showwarning(
                'Mixxx запущен',
                'Mixxx сейчас запущен. Закройте Mixxx и повторите — иначе база и файлы могут разойтись.',
                parent=self.root)
            self._refresh_mixxx_status()
            return

        do_db = bool(self.db_var.get())
        planned_ts = None
        if do_db:
            try:
                backup_file, planned_ts = up.backup_path_for(None)
            except Exception:
                backup_file = ''
            msg = (f'Будет обработано треков: {len(files)}.\n'
                   f'После стандартизации база Mixxx будет обновлена.\n\n'
                   + (f'Перед изменением базы будет создан бэкап:\n{backup_file}\n\n' if backup_file else '')
                   + 'Mixxx должен быть закрыт. Продолжить?')
            if not messagebox.askyesno('Стандартизация и обновление базы', msg, parent=self.root):
                return

        folder = self.source_folder or common_folder(files)
        number = bool(self.number_var.get())
        online = bool(self.online_var.get())
        prefer_cued = bool(self.prefer_cued_var.get())
        self._save_conflict_preference()
        n_files = len(files)

        self.running = True
        self._reset_log()
        self.final_title_lbl.configure(style='FinalInfo.FinalTitle.TLabel')
        self.final_title_var.set('Выполняется…')
        self.final_msg_var.set('Пожалуйста, не закрывайте окно. Подробности появятся после завершения.')
        self.summary_var.set('')
        self.run_frame.pack(fill='x', padx=24, pady=(0, 10))
        self.prog.stop()
        self.prog.configure(mode='determinate', maximum=max(n_files, 1), value=0)
        self.stage_var.set('Стандартизация имён…')
        self.run_hint_var.set('')
        self.details_btn.configure(state='disabled', text='Показать подробности ▸')
        self.details_frame.pack_forget()
        self.details_visible = False
        self._show_step(4)  # также отключит кнопки навигации (running=True)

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
                    files, folder, do_db=do_db, number=number, online=online,
                    log=log_cb, progress=prog_cb, conflict_resolver=resolve_conflict,
                    stage=stage_cb, plan_ts=planned_ts, prefer_cued=prefer_cued)
                self.q.put(('done', payload))
            except (Exception, SystemExit) as ex:
                if isinstance(ex, SystemExit):
                    msg = str(ex)
                else:
                    msg = traceback.format_exc()
                self.q.put(('run_error', msg))

        threading.Thread(target=worker, daemon=True).start()

    def _toggle_details(self):
        if self.running:
            return
        if self.details_visible:
            self.details_frame.pack_forget()
            self.details_visible = False
            self.details_btn.configure(text='Показать подробности ▸')
        else:
            self.details_frame.pack(fill='both', expand=True, padx=24, pady=(8, 0))
            self.details_visible = True
            self.details_btn.configure(text='Скрыть подробности ▾')
            self.details_text.see('1.0')

    def _set_details_text(self, text):
        self.details_text.configure(state='normal')
        self.details_text.delete('1.0', 'end')
        self.details_text.insert('1.0', text)
        self.details_text.configure(state='disabled')

    def _on_done(self, payload):
        self.running = False
        self.prog.stop()
        self.prog.configure(mode='determinate')
        self.run_frame.pack_forget()
        self.details_btn.configure(state='normal', text='Показать подробности ▸')

        std = payload['std']
        do_db = payload['do_db']
        db_result = payload.get('db_result')
        db_error = payload.get('db_error') or ''
        pc = payload.get('plan_counts') or {'update': 0, 'metadata': 0, 'delete_merged': 0,
                                            'delete_auto_duplicate': 0, 'conflicts': 0, 'not_found': 0}

        brief = []
        brief.append(
            f"Стандартизация: обработано {std['updated']}, уже по стандарту {std['skipped']}, "
            f"требуют проверки {std['check']}, ошибок {std['errors']}.")
        db_bad_integrity = False
        db_warnings = []
        if do_db:
            if db_error:
                first = db_error.strip().splitlines()[-1] if db_error.strip() else 'неизвестная ошибка'
                brief.append(f'База Mixxx: не обновлена — {first}')
            else:
                res = db_result or {}
                db_warnings = res.get('warnings') or []
                db_bad_integrity = res.get('integrity') not in ('ok', 'не требовалось', None, '')
                changed = (res.get('applied', 0) + res.get('metadata_only', 0) + res.get('deleted', 0))
                if changed == 0 and not res.get('backup'):
                    brief.append('База Mixxx: изменений не потребовалось.')
                else:
                    brief.append(
                        f"База Mixxx: обновлено путей {res.get('applied', 0)}, "
                        f"только метаданные {res.get('metadata_only', 0)}, "
                        f"удалено записей {res.get('deleted', 0)}.")
                if pc.get('conflicts') or pc.get('not_found'):
                    brief.append(
                        f"Не применено: конфликтов {pc.get('conflicts', 0)}, "
                        f"не найдено {pc.get('not_found', 0)} (подробности ниже).")
                if res.get('backup'):
                    brief.append(f"Бэкап базы: {res['backup']}")
                if res.get('report'):
                    brief.append(f"Отчёт по базе: {res['report']}")
                if db_warnings:
                    brief.append(f"Предупреждений по базе: {len(db_warnings)} (подробности ниже).")
        if std.get('backup'):
            brief.append(f"Резервная копия файлов и отчёт: {std['backup']}")
        self.summary_var.set('\n'.join(brief))

        std_ok = std.get('errors', 0) == 0
        check_note = (f"\nТребуют проверки: {std['check']} — список в подробностях."
                      if std.get('check') else '')
        if not std_ok:
            self.final_title_lbl.configure(style='FinalError.FinalTitle.TLabel')
            self.final_title_var.set('Стандартизация завершена с ошибками')
            self.final_msg_var.set(
                f"Ошибок при обработке файлов: {std['errors']}. Часть треков могла остаться без изменений — "
                f"подробности ниже.")
        elif not do_db:
            self.final_title_lbl.configure(style='FinalSuccess.FinalTitle.TLabel')
            self.final_title_var.set('Поздравляем!')
            self.final_msg_var.set('Имена стандартизированы.' + check_note)
        elif db_error:
            self.final_title_lbl.configure(style='FinalWarn.FinalTitle.TLabel')
            self.final_title_var.set('Имена стандартизированы, но база Mixxx не обновлена')
            self.final_msg_var.set('Стандартизация выполнена. Обновить базу не удалось — подробности ниже.')
        elif db_bad_integrity:
            self.final_title_lbl.configure(style='FinalError.FinalTitle.TLabel')
            self.final_title_var.set('Имена стандартизированы, но проверка базы не прошла')
            self.final_msg_var.set(
                'Обновление базы выполнено, однако PRAGMA integrity_check вернул не «ok» — подробности ниже.')
        elif pc.get('conflicts') or pc.get('not_found') or db_warnings:
            self.final_title_lbl.configure(style='FinalWarn.FinalTitle.TLabel')
            self.final_title_var.set('Имена стандартизированы, база Mixxx обновлена')
            self.final_msg_var.set('Есть замечания (конфликты или предупреждения) — подробности ниже.' + check_note)
        else:
            self.final_title_lbl.configure(style='FinalSuccess.FinalTitle.TLabel')
            self.final_title_var.set('Поздравляем!')
            self.final_msg_var.set('Имена стандартизированы, база Mixxx обновлена.' + check_note)

        self._set_details_text('\n'.join(self.run_log_lines))
        self._update_nav()

    def _on_run_error(self, msg):
        self.running = False
        self.prog.stop()
        self.prog.configure(mode='determinate')
        self.run_frame.pack_forget()
        self.details_btn.configure(state='normal', text='Показать подробности ▸')
        self._append_log('ОШИБКА: ' + str(msg))
        self.final_title_lbl.configure(style='FinalError.FinalTitle.TLabel')
        self.final_title_var.set('Работа не выполнена')
        self.final_msg_var.set('Произошла ошибка — подробности ниже. Проверьте журнал и при необходимости запустите заново.')
        self.summary_var.set('')
        self._set_details_text('\n'.join(self.run_log_lines))
        self._update_nav()

    # ---- очередь событий из рабочего потока ----

    def _poll(self):
        try:
            while True:
                item = self.q.get_nowait()
                kind = item[0]
                if kind == 'log':
                    self._append_log(item[1])
                elif kind == 'prog':
                    _, i, total = item
                    self.prog.configure(mode='determinate', maximum=max(total, 1), value=i)
                elif kind == 'stage':
                    text, mode = item[1], item[2]
                    self.stage_var.set(text)
                    if mode == 'busy':
                        self.prog.stop()
                        self.prog.configure(mode='indeterminate')
                        self.prog.start(12)
                    else:
                        self.prog.stop()
                        self.prog.configure(mode='determinate')
                elif kind == 'conflict':
                    ctx2, holder, ev = item[1], item[2], item[3]
                    try:
                        holder['decision'] = show_conflict_dialog(self.root, ctx2)
                    except Exception:
                        holder['decision'] = {'action': 'keep_both'}
                        self._append_log(traceback.format_exc())
                    finally:
                        ev.set()
                elif kind == 'done':
                    self._on_done(item[1])
                elif kind == 'run_error':
                    self._on_run_error(item[1])
        except queue.Empty:
            pass
        self._tick += 1
        if self._tick % 30 == 0 and self.current_step == 3 and not self.running:
            self._refresh_mixxx_status()
        self.root.after(100, self._poll)


# --------------------------------------------------------------------------- запуск


def run_gui(check_updates=False):
    root = tk.Tk()
    app = PipelineApp(root)
    # ссылка на приложение не даёт сборщику мусора удалить его во время mainloop
    root._pipeline_app = app
    if check_updates:
        root.after(300, lambda: _maybe_show_update(root))
    root.mainloop()


# --------------------------------------------------------------------------- автообновление


def _maybe_show_update(root):
    """Проверить обновления в фоне и показать диалог, если доступно."""
    if not getattr(sys, 'frozen', False):
        return
    state = {'done': False, 'info': None}

    def worker():
        try:
            from ..core import selfupdate as su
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
    """Диалог «Обновить / Позже» с прогрессом загрузки и проверкой SHA-256."""
    from ..core import selfupdate as su

    dlg = tk.Toplevel(root)
    dlg.title('Доступно обновление')
    try:
        dlg.transient(root)
    except Exception:
        pass
    dlg.resizable(False, False)

    body = ttk.Frame(dlg, padding=16)
    body.pack(fill='both', expand=True)

    cur = info.get('current', '')
    new = info.get('latest', '')
    ttk.Label(body, text='Доступна новая версия MP3 Standardizer',
              font=('Segoe UI', 11, 'bold')).pack(anchor='w')
    ttk.Label(body, text=f'Текущая версия: {cur}\nНовая версия: {new}').pack(anchor='w', pady=(6, 12))

    prog = ttk.Progressbar(body, mode='determinate', maximum=100, value=0, length=380)
    prog.pack(fill='x', pady=(0, 6))
    status_var = tk.StringVar(value='')
    ttk.Label(body, textvariable=status_var).pack(anchor='w', pady=(0, 12))

    btns = ttk.Frame(body)
    btns.pack(fill='x')
    update_btn = ttk.Button(btns, text='Обновить', style='Accent.TButton')
    later_btn = ttk.Button(btns, text='Позже', command=dlg.destroy)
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
                        status_var.set(f'Загружено {done * 100 // max(total, 1)}%')
                    else:
                        status_var.set(f'Загружено {done // 1024} КБ')
                elif kind == 'ready':
                    res = item[1]
                    if not dlg.winfo_exists():
                        return
                    status_var.set('Загрузка завершена, SHA-256 проверен.')
                    ans = messagebox.askyesno(
                        'Обновление готово',
                        f'Обновление {new} скачано и проверено.\n\n'
                        'Перезапустить приложение для установки?',
                        parent=dlg)
                    if not ans:
                        dlg.destroy()
                        return
                    try:
                        updater = su.ensure_updater_exe(info)
                        su.launch_updater(updater, sys.executable, res['path'],
                                          res['sha256'], wait_pid=os.getpid())
                        status_var.set('Перезапуск…')
                        dlg.destroy()
                        root.after(150, root.destroy)
                    except Exception as ex:
                        messagebox.showerror('Ошибка обновления',
                                             f'Не удалось установить обновление:\n{ex}', parent=dlg)
                        dlg.destroy()
                elif kind == 'error':
                    if dlg.winfo_exists():
                        messagebox.showerror('Ошибка обновления',
                                             f'Не удалось загрузить обновление:\n{item[1]}', parent=dlg)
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
        status_var.set('Скачивание обновления…')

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
