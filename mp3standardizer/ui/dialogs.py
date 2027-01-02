# -*- coding: utf-8 -*-
"""Message boxes that first show the main window if it is minimized.

Use this module instead of tkinter.messagebox: a question of a minimized window
is invisible, and the program would look frozen while it waits for the answer.
"""
import tkinter
from tkinter import messagebox

from .window_state import ensure_visible


def _ask(name):
    def show(title, message, **options):
        parent = options.get('parent') or tkinter._default_root
        if parent is not None:
            ensure_visible(parent.winfo_toplevel().nametowidget('.'))
        return getattr(messagebox, name)(title, message, **options)
    show.__name__ = name
    return show


showinfo = _ask('showinfo')
showwarning = _ask('showwarning')
showerror = _ask('showerror')
askyesno = _ask('askyesno')
askyesnocancel = _ask('askyesnocancel')
