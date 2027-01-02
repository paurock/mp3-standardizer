# -*- coding: utf-8 -*-
"""Name conflict dialog (Tkinter). Uses mp3standardizer.core.standardize."""
from ..core.standardize import format_conflict_text
from ..i18n import tr
from . import dialogs as messagebox
from . import theme
from .window_state import ensure_visible


def show_conflict_dialog(root, ctx):
    """Name conflict comparison window. Returns the user's decision.

    Kept at module level so that the pipeline can use it too.
    """
    import tkinter as tk
    from tkinter import ttk

    text = format_conflict_text(ctx)
    cur_name = ctx['current']['basename']
    ex_name = ctx['existing']['basename']
    ensure_visible(root)  # a dialog of a minimized window is invisible
    dlg = tk.Toplevel(root)
    dlg.title(tr('File name conflict'))
    dlg.geometry('940x670')
    dlg.minsize(760, 500)
    dlg.transient(root)
    dlg.grab_set()
    theme.style_window(dlg)
    dlg.columnconfigure(0, weight=1)
    dlg.rowconfigure(0, weight=1)
    txt = tk.Text(dlg, wrap='word', font=('Segoe UI', 9))
    theme.style_text(txt)
    txt.grid(row=0, column=0, sticky='nsew', padx=10, pady=(10, 6))
    scr2 = ttk.Scrollbar(dlg, orient='vertical', command=txt.yview)
    scr2.grid(row=0, column=1, sticky='ns', pady=(10, 6))
    txt.configure(yscrollcommand=scr2.set)
    txt.insert('1.0', text)
    txt.configure(state='disabled')
    result = {'decision': {'action': 'keep_both'}}
    btns2 = ttk.Frame(dlg, padding=(10, 6))
    btns2.grid(row=1, column=0, columnspan=2, sticky='ew')

    def choose(decision, confirm_msg=None):
        if confirm_msg and not messagebox.askyesno(tr('Merge files'), confirm_msg, parent=dlg):
            return
        result['decision'] = decision
        dlg.destroy()

    def delete_message(side, name):
        text = tr('File {side} “{name}” will be deleted for good: no backup copy is made, and it '
                  'cannot be restored.', side=side, name=name)
        if ctx.get('library', 'Mixxx'):
            text += ' ' + tr('Its record in the Mixxx database will be deleted too, with its cues, playlists '
                             'and other data. If the sound of the files is identical, this data moves to the '
                             'file that is kept.')
        return text + ' ' + tr('Continue?')

    ttk.Button(btns2, text=tr('Keep both files (recommended)'), style='Accent.TButton',
               command=lambda: choose({'action': 'keep_both'})).pack(side='left')
    ttk.Button(btns2, text=tr('Merge: keep current A'),
               command=lambda: choose(
                   {'action': 'merge', 'winner': 'current'},
                   delete_message('B', ex_name))).pack(side='left', padx=6)
    ttk.Button(btns2, text=tr('Merge: keep existing B'),
               command=lambda: choose(
                   {'action': 'merge', 'winner': 'existing'},
                   delete_message('A', cur_name))).pack(side='left')
    ttk.Button(btns2, text=tr('Decide later'),
               command=lambda: choose({'action': 'defer'})).pack(side='right', padx=(6, 0))
    ttk.Button(btns2, text=tr('Skip'), command=lambda: choose({'action': 'skip'})).pack(side='right')
    dlg.protocol('WM_DELETE_WINDOW', lambda: choose({'action': 'keep_both'}))
    dlg.lift()
    dlg.focus_force()
    root.wait_window(dlg)
    return result['decision']
