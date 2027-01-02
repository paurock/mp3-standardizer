# -*- coding: utf-8 -*-
"""Window of Mixxx DB Doctor: the "Check and heal" panel as a separate program."""
import gc
import tkinter as tk
from tkinter import ttk

from .. import __version__
from ..core import mixxx as mx
from ..core import product
from ..i18n import tr
from . import single_instance, theme
from .heal_dialog import HealPanel
from .language import LanguageSelector
from .update_dialog import maybe_show_update


def run_gui(check_updates=False):
    product.activate(product.DOCTOR)
    instance = single_instance.start()
    if instance is None:
        return
    try:
        while _run_window(instance, check_updates):
            check_updates = False
            gc.collect()  # Tk objects of a closed window must not be freed later by a worker thread
    finally:
        instance.close()


def _run_window(instance, check_updates=False):
    """Returns True if the window has to be opened again in another language."""
    root = tk.Tk()
    theme.apply_theme(root)
    root.title(f'{product.current().name} · v{__version__}')
    root.geometry('980x700')
    root.minsize(760, 500)
    root.columnconfigure(0, weight=1)
    root.rowconfigure(1, weight=1)
    state = {'reopen': False}

    def reopen():
        if not panel.busy:
            state['reopen'] = True
            root.destroy()

    def close():
        if not panel.healing:  # the database transaction has to finish
            root.destroy()

    header = ttk.Frame(root, padding=(12, 10, 12, 0))
    header.grid(row=0, column=0, sticky='ew')
    header.columnconfigure(0, weight=1)
    ttk.Label(header, text=tr('Mixxx database: {path}', path=mx.default_mixxx_db()), wraplength=680,
              justify='left').grid(row=0, column=0, sticky='w')
    selector = LanguageSelector(header, reopen)
    selector.grid(row=0, column=1, sticky='e')
    body = ttk.Frame(root)
    body.grid(row=1, column=0, sticky='nsew')
    panel = HealPanel(body, on_close=close, on_busy=lambda busy: selector.set_enabled(not busy))
    root._heal_panel = panel
    root.protocol('WM_DELETE_WINDOW', close)
    single_instance.attach(root, instance, lambda: panel.busy)
    if check_updates:
        root.after(300, lambda: maybe_show_update(root))
    root.mainloop()
    return state['reopen']
