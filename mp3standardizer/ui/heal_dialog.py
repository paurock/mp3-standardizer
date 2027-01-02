# -*- coding: utf-8 -*-
"""The "Check and heal" window (Tkinter). The work is done by mp3standardizer.core.heal."""
import queue
import threading
import tkinter as tk
import traceback
from tkinter import ttk

from ..core import heal
from ..i18n import tr
from . import dialogs as messagebox
from . import theme
from .export import export_report, read_report


class HealPanel:
    """Checks at once, shows what was found and changes nothing until "Heal" is clicked.

    `window` is the frame or window to fill. `on_continue(session)` is called if the user
    wants to continue the unfinished run, `on_busy(bool)` when work starts and ends.
    """

    def __init__(self, window, on_continue=None, on_close=None, on_busy=None):
        self.window = window
        self.on_busy = on_busy or (lambda _busy: None)
        self.healing = False
        self.stop = threading.Event()
        self.on_continue = on_continue
        self.on_close = on_close
        self.queue = queue.Queue()
        self.diagnosis = None
        self.report = []         # texts of the check and the healing for the export
        self.busy = False
        window.columnconfigure(0, weight=1)
        window.rowconfigure(1, weight=1)
        ttk.Label(window, wraplength=860, justify='left', padding=(12, 10, 12, 4), text=tr(
            'Compares the Mixxx database, the files and the rename log and repairs what an interrupted run, moved '
            'folders or Mixxx opened at the wrong time have left. First it only looks; nothing changes until you click “Heal”. MP3 files are not deleted.')).grid(
                row=0, column=0, columnspan=2, sticky='ew')
        self.text = tk.Text(window, wrap='word', font=('Segoe UI', 10), state='disabled')
        theme.style_text(self.text)
        self.text.grid(row=1, column=0, sticky='nsew', padx=(12, 0))
        bar = ttk.Scrollbar(window, orient='vertical', command=self.text.yview)
        bar.grid(row=1, column=1, sticky='ns', padx=(0, 12))
        self.text.configure(yscrollcommand=bar.set)
        self.progress = ttk.Progressbar(window, mode='indeterminate')
        self.progress.grid(row=2, column=0, columnspan=2, sticky='ew', padx=12, pady=(8, 0))
        buttons = ttk.Frame(window, padding=(12, 10))
        buttons.grid(row=3, column=0, columnspan=2, sticky='ew')
        self.heal_button = ttk.Button(buttons, text=tr('Heal'), style='Accent.TButton', command=self.heal)
        self.heal_button.pack(side='left')
        self.check_button = ttk.Button(buttons, text=tr('Check again'), command=self.check)
        self.check_button.pack(side='left', padx=8)
        self.deep = tk.BooleanVar(value=False)
        self.deep_button = ttk.Checkbutton(buttons, text=tr('Read every MP3 file (slow)'), variable=self.deep)
        self.deep_button.pack(side='left', padx=8)
        self.continue_button = ttk.Button(buttons, text=tr('Continue the run'), command=self.continue_run)
        self.close_button = ttk.Button(buttons, text=tr('Close'), command=self.close)
        self.close_button.pack(side='right')
        self.export_button = ttk.Button(buttons, text=tr('Save the report…'), command=self.export, state='disabled')
        self.export_button.pack(side='right', padx=8)
        self.check()
        self.poll()

    def show(self, text):
        self.text.configure(state='normal')
        self.text.delete('1.0', 'end')
        self.text.insert('1.0', text)
        self.text.configure(state='disabled')

    def run(self, kind, work, message):
        self.busy, self.healing = True, kind == 'healed'
        self.on_busy(True)
        for button in (self.heal_button, self.check_button, self.deep_button, self.continue_button,
                       self.export_button):
            button.configure(state='disabled')
        if self.healing:
            self.close_button.configure(state='disabled')
        self.progress.configure(mode='indeterminate')
        self.progress.start(12)
        self.show(message)

        def worker():
            try:
                self.queue.put((kind, work()))
            except SystemExit as ex:
                self.queue.put(('error', str(ex)))
            except Exception:
                self.queue.put(('error', traceback.format_exc()))
        threading.Thread(target=worker, daemon=True).start()

    def check(self):
        deep = self.deep.get()

        def progress(number, total):
            if number % 20 == 0 or number == total:
                self.queue.put(('progress', (number, total)))
        self.run('checked', lambda: heal.diagnose(deep=deep, progress=progress, should_stop=self.stop.is_set), tr('Checking… A large library can take several minutes.'))

    def heal(self):
        numbers = heal.counts(self.diagnosis)
        if numbers['database_changes'] and heal.mx.is_mixxx_running() is not False:
            messagebox.showwarning(tr('Mixxx is running'), tr('Mixxx is running. Close Mixxx and try again.'),
                                   parent=self.window)
            return
        self.run('healed', lambda: heal.heal(self.diagnosis), tr('Healing…'))

    def export(self):
        export_report(self.window, tr('Mixxx database report'), '\n\n\n'.join(t for t in self.report if t))

    def continue_run(self):
        session = self.diagnosis['sessions'][0]
        self.close()
        if self.on_continue:
            self.on_continue(session)

    def close(self):
        """A check can be dropped at any moment; healing has to finish."""
        if not self.healing:
            self.stop.set()
            if self.on_close:
                self.on_close()

    def finish(self, text):
        self.busy = self.healing = False
        self.on_busy(False)
        self.progress.stop()
        self.progress.configure(mode='determinate', value=0)
        self.show(text)
        self.check_button.configure(state='normal')
        self.export_button.configure(state='normal' if self.report else 'disabled')
        self.deep_button.configure(state='normal')
        self.close_button.configure(state='normal')

    def poll(self):
        if not self.window.winfo_exists():
            return
        try:
            kind, value = self.queue.get_nowait()
        except queue.Empty:
            pass
        else:
            if kind == 'progress':
                self.progress.stop()
                self.progress.configure(mode='determinate', maximum=value[1], value=value[0])
            elif kind == 'error':
                self.finish(value)
            elif kind == 'checked':
                self.diagnosis = value
                text = heal.format_diagnosis(value)
                self.report = [text]
                self.finish(text)
                self.heal_button.configure(state='normal' if heal.can_heal(value) else 'disabled')
                self.offer_continue()
            elif kind == 'healed':
                text = tr('Healing is finished.') + '\n\n' + heal.format_result(value)
                self.report = self.report[:1] + [
                    text, read_report((value['db_result'] or {}).get('report'))]
                self.finish(text)
                self.offer_continue()
        self.window.after(100, self.poll)

    def offer_continue(self):
        if self.on_continue and self.diagnosis and self.diagnosis['sessions']:
            self.continue_button.configure(state='normal')
            self.continue_button.pack(side='left')


class HealDialog(HealPanel):
    """The panel in a dialog of MP3 Standardizer."""

    def __init__(self, root, on_continue=None, on_close=None):
        window = tk.Toplevel(root)
        window.title(tr('Check and heal'))
        window.geometry('900x620')
        window.minsize(700, 440)
        window.transient(root)
        window.grab_set()
        theme.style_window(window)

        def closed():
            window.destroy()
            if on_close:
                on_close()
        super().__init__(window, on_continue, closed)
        window.protocol('WM_DELETE_WINDOW', self.close)
