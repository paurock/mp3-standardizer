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


class HealDialog:
    """Checks at once, shows what was found and changes nothing until "Heal" is clicked.

    `on_continue(session)` is called if the user wants to continue the unfinished run.
    """

    def __init__(self, root, on_continue=None, on_close=None):
        self.root = root
        self.on_continue = on_continue
        self.on_close = on_close
        self.queue = queue.Queue()
        self.diagnosis = None
        self.busy = False
        self.window = window = tk.Toplevel(root)
        window.title(tr('Check and heal'))
        window.geometry('900x620')
        window.minsize(700, 440)
        window.transient(root)
        window.grab_set()
        theme.style_window(window)
        window.columnconfigure(0, weight=1)
        window.rowconfigure(1, weight=1)
        ttk.Label(window, wraplength=860, justify='left', padding=(12, 10, 12, 4), text=tr(
            'Repairs the traces of an interrupted run and of Mixxx opened at the wrong time. First it only '
            'looks; nothing changes until you click “Heal”. MP3 files are not deleted.')).grid(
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
        self.continue_button = ttk.Button(buttons, text=tr('Continue the run'), command=self.continue_run)
        self.close_button = ttk.Button(buttons, text=tr('Close'), command=self.close)
        self.close_button.pack(side='right')
        window.protocol('WM_DELETE_WINDOW', self.close)
        self.check()
        self.poll()

    def show(self, text):
        self.text.configure(state='normal')
        self.text.delete('1.0', 'end')
        self.text.insert('1.0', text)
        self.text.configure(state='disabled')

    def run(self, kind, work, message):
        self.busy = True
        for button in (self.heal_button, self.check_button, self.continue_button, self.close_button):
            button.configure(state='disabled')
        self.progress.start(12)
        self.show(message)

        def worker():
            try:
                self.queue.put((kind, work()))
            except (Exception, SystemExit):
                self.queue.put(('error', traceback.format_exc()))
        threading.Thread(target=worker, daemon=True).start()

    def check(self):
        self.run('checked', heal.diagnose, tr('Checking… A large library can take several minutes.'))

    def heal(self):
        numbers = heal.counts(self.diagnosis)
        if numbers['database_changes'] and heal.mx.is_mixxx_running() is not False:
            messagebox.showwarning(tr('Mixxx is running'), tr('Mixxx is running. Close Mixxx and try again.'),
                                   parent=self.window)
            return
        self.run('healed', lambda: heal.heal(self.diagnosis), tr('Healing…'))

    def continue_run(self):
        session = self.diagnosis['sessions'][0]
        self.close()
        if self.on_continue:
            self.on_continue(session)

    def close(self):
        if not self.busy:
            self.window.destroy()
            if self.on_close:
                self.on_close()

    def finish(self, text):
        self.busy = False
        self.progress.stop()
        self.show(text)
        self.check_button.configure(state='normal')
        self.close_button.configure(state='normal')

    def poll(self):
        if not self.window.winfo_exists():
            return
        try:
            kind, value = self.queue.get_nowait()
        except queue.Empty:
            pass
        else:
            if kind == 'error':
                self.finish(value)
            elif kind == 'checked':
                self.diagnosis = value
                self.finish(heal.format_diagnosis(value))
                self.heal_button.configure(state='normal' if heal.can_heal(value) else 'disabled')
                self.offer_continue()
            elif kind == 'healed':
                self.finish(tr('Healing is finished.') + '\n\n' + heal.format_result(value))
                self.offer_continue()
        self.window.after(100, self.poll)

    def offer_continue(self):
        if self.on_continue and self.diagnosis and self.diagnosis['sessions']:
            self.continue_button.configure(state='normal')
            self.continue_button.pack(side='left')
