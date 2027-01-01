# -*- coding: utf-8 -*-
"""Диалог конфликта имён (Tkinter). Использует ядро mp3standardizer.core.standardize."""
from ..core.standardize import format_conflict_text
from . import theme


def show_conflict_dialog(root, ctx):
    """Окно сравнения конфликта имён. Возвращает решение пользователя.

    Вынесено на уровень модуля, чтобы его использовал и пайплайн.
    """
    import tkinter as tk
    from tkinter import ttk, messagebox

    text = format_conflict_text(ctx)
    cur_name = ctx['current']['basename']
    ex_name = ctx['existing']['basename']
    dlg = tk.Toplevel(root)
    dlg.title('Конфликт имён файлов')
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
        if confirm_msg and not messagebox.askyesno('Слияние файлов', confirm_msg, parent=dlg):
            return
        result['decision'] = decision
        dlg.destroy()

    ttk.Button(btns2, text='Оставить оба файла (рекомендуется)', style='Accent.TButton',
               command=lambda: choose({'action': 'keep_both'})).pack(side='left')
    ttk.Button(btns2, text='Слить: оставить текущий A',
               command=lambda: choose(
                   {'action': 'merge', 'winner': 'current'},
                   f'Файл B «{ex_name}» будет удалён (резервная копия сохранится). '
                   f'Если у файла B есть запись в базе, она и её метки будут удалены при обновлении базы. '
                   f'Продолжить?')).pack(side='left', padx=6)
    ttk.Button(btns2, text='Слить: оставить существующий B',
               command=lambda: choose(
                   {'action': 'merge', 'winner': 'existing'},
                   f'Текущий файл A «{cur_name}» будет удалён (резервная копия сохранится). '
                   f'Если у файла A есть запись в базе, она и её метки будут удалены при обновлении базы. '
                   f'Продолжить?')).pack(side='left')
    ttk.Button(btns2, text='Пропустить', command=lambda: choose({'action': 'skip'})).pack(side='right')
    dlg.protocol('WM_DELETE_WINDOW', lambda: choose({'action': 'keep_both'}))
    root.wait_window(dlg)
    return result['decision']
