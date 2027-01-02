# -*- coding: utf-8 -*-
"""Window of MP3 Quality Checker: the list of tracks with a low bitrate."""
import gc
import os
import queue
import threading
import tkinter as tk
import traceback
import webbrowser
from pathlib import Path
from tkinter import filedialog, ttk

from .. import __version__
from ..core import mixxx as mx
from ..core import paths, product, quality
from ..i18n import tr
from . import dialogs as messagebox
from . import single_instance, theme
from .language import LanguageSelector
from .update_dialog import maybe_show_update


class QualityPanel(ttk.Frame):
    def __init__(self, parent, on_language, saved=None):
        super().__init__(parent, padding=12)
        saved = saved or {}
        self.queue = queue.Queue()
        self.stop = threading.Event()
        self.busy = False
        self.result = saved.get('result')
        self.source = tk.StringVar(value=saved.get('source') or ('mixxx' if os.path.isfile(mx.default_mixxx_db())
                                                                 else 'folder'))
        self.folder = tk.StringVar(value=saved.get('folder', ''))
        self.limit = tk.StringVar(value=saved.get('limit', str(quality.LIMITS[0])))
        self.columnconfigure(0, weight=1)
        self.rowconfigure(3, weight=1)

        top = ttk.Frame(self)
        top.grid(row=0, column=0, columnspan=2, sticky='ew')
        top.columnconfigure(0, weight=1)
        ttk.Label(top, wraplength=640, justify='left', text=tr(
            'Finds tracks of low quality and makes a web page where every track is a search link. '
            'Your files are not changed.')).grid(row=0, column=0, sticky='w')
        self.selector = LanguageSelector(top, on_language)
        self.selector.grid(row=0, column=1, sticky='ne')

        choice = ttk.Frame(self)
        choice.grid(row=1, column=0, columnspan=2, sticky='ew', pady=(12, 8))
        choice.columnconfigure(2, weight=1)
        self.controls = []
        for row, (value, text) in enumerate((('mixxx', tr('The whole Mixxx library')), ('folder', tr('A folder:')))):
            button = ttk.Radiobutton(choice, text=text, value=value, variable=self.source)
            button.grid(row=row, column=0, sticky='w', pady=2)
            self.controls.append(button)
        self.folder_button = ttk.Button(choice, text=tr('Choose a folder…'), command=self.choose_folder)
        self.folder_button.grid(row=1, column=1, sticky='w', padx=8)
        ttk.Label(choice, textvariable=self.folder).grid(row=1, column=2, sticky='w')
        bar = ttk.Frame(self)
        bar.grid(row=2, column=0, columnspan=2, sticky='ew', pady=(0, 8))
        ttk.Label(bar, text=tr('Show tracks below, kbit/s:')).pack(side='left')
        self.limit_box = ttk.Combobox(bar, width=6, state='readonly', textvariable=self.limit,
                                      values=[str(n) for n in quality.LIMITS])
        self.limit_box.pack(side='left', padx=8)
        self.scan_button = ttk.Button(bar, text=tr('Find'), style='Accent.TButton', command=self.scan)
        self.scan_button.pack(side='left', padx=8)
        self.stop_button = ttk.Button(bar, text=tr('Stop'), command=self.stop.set, state='disabled')
        self.stop_button.pack(side='left')
        self.controls += [self.folder_button, self.scan_button]

        columns = (('quality', tr('kbit/s'), 90), ('artist', tr('Artist'), 200), ('title', tr('Title'), 260),
                   ('length', tr('Length'), 70), ('path', tr('File'), 420))
        self.table = ttk.Treeview(self, columns=[c[0] for c in columns], show='headings', selectmode='browse')
        for key, text, width in columns:
            self.table.heading(key, text=text, anchor='w')
            self.table.column(key, width=width, minwidth=50, anchor='w', stretch=key == 'path')
        self.table.grid(row=3, column=0, sticky='nsew')
        scroll = ttk.Scrollbar(self, orient='vertical', command=self.table.yview)
        scroll.grid(row=3, column=1, sticky='ns')
        self.table.configure(yscrollcommand=scroll.set)

        self.progress = ttk.Progressbar(self, mode='determinate')
        self.progress.grid(row=4, column=0, columnspan=2, sticky='ew', pady=(8, 4))
        self.status = tk.StringVar()
        ttk.Label(self, textvariable=self.status, justify='left', wraplength=900).grid(
            row=5, column=0, columnspan=2, sticky='w')
        bottom = ttk.Frame(self)
        bottom.grid(row=6, column=0, columnspan=2, sticky='ew', pady=(8, 0))
        self.export_button = ttk.Button(bottom, text=tr('Save as a web page…'), style='Accent.TButton',
                                        command=self.export, state='disabled')
        self.export_button.pack(side='left')
        self.json_button = ttk.Button(bottom, text=tr('Save as JSON…'), command=self.export_json, state='disabled')
        self.json_button.pack(side='left', padx=8)
        if self.result:
            self.show_result()
        self.poll()

    def state_to_keep(self):
        """What the window shows again after the language is changed."""
        return {'result': self.result, 'source': self.source.get(), 'folder': self.folder.get(),
                'limit': self.limit.get()}

    def choose_folder(self):
        folder = filedialog.askdirectory(parent=self, title=tr('Choose a folder…').rstrip('…'), mustexist=True)
        if folder:
            self.folder.set(os.path.normpath(folder))
            self.source.set('folder')

    def scan(self):
        folders = []
        if self.source.get() == 'folder':
            if not os.path.isdir(self.folder.get()):
                self.choose_folder()
            if not os.path.isdir(self.folder.get()):
                return
            folders = [self.folder.get()]
        limit = int(self.limit.get())
        self.set_busy(True)
        self.stop.clear()
        self.table.delete(*self.table.get_children())
        self.status.set(tr('Looking for files…'))

        def progress(number, total):
            if number % 10 == 0 or number == total:
                self.queue.put(('progress', (number, total)))

        def worker():
            try:
                self.queue.put(('done', quality.scan(folders, limit, None, progress, self.stop.is_set)))
            except RuntimeError as ex:
                self.queue.put(('error', str(ex)))
            except Exception:
                self.queue.put(('error', traceback.format_exc()))
        threading.Thread(target=worker, daemon=True).start()

    def set_busy(self, busy):
        self.busy = busy
        for control in self.controls:
            control.configure(state='disabled' if busy else 'normal')
        self.limit_box.configure(state='disabled' if busy else 'readonly')
        self.stop_button.configure(state='normal' if busy else 'disabled')
        self.selector.set_enabled(not busy)
        if busy:
            self.export_button.configure(state='disabled')
            self.json_button.configure(state='disabled')

    def show_result(self):
        for track in self.result['tracks']:
            self.table.insert('', 'end', values=(quality.quality_text(track), track['artist'], track['title'],
                                                 quality.length_text(track['duration']), track['path']))
        self.status.set(quality.summary(self.result))
        for button in (self.export_button, self.json_button):
            button.configure(state='normal' if self.result['tracks'] else 'disabled')

    def poll(self):
        if not self.winfo_exists():
            return
        try:
            while True:
                kind, value = self.queue.get_nowait()
                if kind == 'progress':
                    self.progress.configure(maximum=value[1], value=value[0])
                    self.status.set(tr('Checked: {number} of {total}', number=value[0], total=value[1]))
                    continue
                self.progress.configure(value=0)
                self.set_busy(False)
                if kind == 'done':
                    self.result = value
                    self.show_result()
                else:
                    self.result = None
                    self.status.set(value)
        except queue.Empty:
            pass
        self.after(100, self.poll)

    def save(self, extension, kind, write):
        """Ask for the file and write it. Returns the path, or '' if it was not saved."""
        title = tr('Tracks to replace')
        path = filedialog.asksaveasfilename(
            parent=self, title=title, initialdir=paths.desktop_dir(), initialfile=title + extension,
            defaultextension=extension, filetypes=[(kind, '*' + extension)])
        if not path:
            return ''
        try:
            write(self.result, path)
        except OSError as ex:
            messagebox.showerror(title, tr('Could not save the file: {error}', error=ex), parent=self)
            return ''
        return path

    def export_json(self):
        path = self.save('.json', 'JSON', quality.save_json)
        if path:
            messagebox.showinfo(tr('Tracks to replace'), tr('The file is saved:\n{path}', path=path), parent=self)

    def export(self):
        title = tr('Tracks to replace')
        path = self.save('.html', tr('Web page'), quality.save_web_page)
        if not path:
            return
        if messagebox.askyesno(title, tr('The web page is saved:\n{path}', path=path) + '\n\n' + tr('Open it now?'),
                               parent=self):
            webbrowser.open(Path(path).as_uri())


def run_gui(check_updates=False):
    product.activate(product.QUALITY)
    instance = single_instance.start()
    if instance is None:
        return
    saved = {}
    try:
        while saved is not None:
            saved = _run_window(instance, check_updates, saved)
            check_updates = False
            gc.collect()  # Tk objects of a closed window must not be freed later by a worker thread
    finally:
        instance.close()


def _run_window(instance, check_updates, saved):
    """Returns the state for the same window in another language, or None."""
    root = tk.Tk()
    theme.apply_theme(root)
    root.title(f'{product.current().name} · v{__version__}')
    root.geometry('1060x700')
    root.minsize(820, 500)
    root.columnconfigure(0, weight=1)
    root.rowconfigure(0, weight=1)
    again = []

    def reopen():
        if not panel.busy:
            again.append(panel.state_to_keep())
            root.destroy()

    def close():
        panel.stop.set()    # the check only reads, so it can be dropped at any moment
        root.destroy()

    panel = QualityPanel(root, reopen, saved)
    panel.grid(row=0, column=0, sticky='nsew')
    root._quality_panel = panel
    root.protocol('WM_DELETE_WINDOW', close)
    single_instance.attach(root, instance, lambda: panel.busy)
    if check_updates:
        root.after(300, lambda: maybe_show_update(root))
    root.mainloop()
    return again[0] if again else None
