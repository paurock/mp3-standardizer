# -*- coding: utf-8 -*-
"""Interface language selector (Tkinter)."""
from tkinter import ttk

from .. import i18n
from ..i18n import tr
from . import dialogs


class LanguageSelector(ttk.Frame):
    """"Language: [English v]". Saves the choice and calls `on_change` to redraw the window."""

    def __init__(self, parent, on_change):
        super().__init__(parent)
        self.on_change = on_change
        self.languages = i18n.available_languages()
        # the English word helps those who cannot read the current language
        label = tr('Language:')
        ttk.Label(self, text=label if label == 'Language:' else f'Language / {label}').pack(side='left', padx=(0, 6))
        self.box = ttk.Combobox(self, state='readonly', width=14,
                                values=[name for _, name in self.languages])
        codes = [code for code, _ in self.languages]
        self.box.current(codes.index(i18n.current_language()))
        self.box.pack(side='left')
        self.box.bind('<<ComboboxSelected>>', self._selected)
        self.box.bind('<Button-1>', self._explain_disabled)

    def _selected(self, _event=None):
        code = self.languages[self.box.current()][0]
        if code != i18n.current_language():
            i18n.save_language(code)
            # the window is rebuilt, so let the combobox finish its own event first
            self.after_idle(self.on_change)

    def _explain_disabled(self, _event):
        if self.box.instate(['disabled']):
            dialogs.showinfo(tr('Language:').rstrip(':'), tr('The language can be changed when the work is finished.'),
                             parent=self.winfo_toplevel())

    def set_enabled(self, enabled):
        self.box.configure(state='readonly' if enabled else 'disabled')
