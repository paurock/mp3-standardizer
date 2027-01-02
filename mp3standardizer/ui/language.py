# -*- coding: utf-8 -*-
"""Interface language selector (Tkinter)."""
from tkinter import ttk

from .. import i18n
from ..i18n import tr


class LanguageSelector(ttk.Frame):
    """"Language: [English v]". Saves the choice and calls `on_change` to redraw the window."""

    def __init__(self, parent, on_change):
        super().__init__(parent)
        self.on_change = on_change
        self.languages = i18n.available_languages()
        ttk.Label(self, text=tr('Language:')).pack(side='left', padx=(0, 6))
        self.box = ttk.Combobox(self, state='readonly', width=14,
                                values=[name for _, name in self.languages])
        codes = [code for code, _ in self.languages]
        self.box.current(codes.index(i18n.current_language()))
        self.box.pack(side='left')
        self.box.bind('<<ComboboxSelected>>', self._selected)

    def _selected(self, _event=None):
        code = self.languages[self.box.current()][0]
        if code != i18n.current_language():
            i18n.save_language(code)
            # the window is rebuilt, so let the combobox finish its own event first
            self.after_idle(self.on_change)

    def set_enabled(self, enabled):
        self.box.configure(state='readonly' if enabled else 'disabled')
