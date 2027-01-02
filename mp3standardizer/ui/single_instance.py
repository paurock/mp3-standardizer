# -*- coding: utf-8 -*-
"""Start of every window: become the only one or show the one that is already open."""
import gc
import tkinter as tk
from tkinter import ttk

from ..core import instance as ins
from ..core import product
from ..i18n import tr
from . import theme
from .window_state import (absolute, allow_foreground, bring_to_front, describe, remember_state,
                           show_window_of)


def start(arguments=()):
    """Returns the Instance to run the window with, or None: another window has been shown."""
    arguments = absolute(arguments)
    while True:
        instance = ins.Instance.acquire()
        if instance is not None:
            return instance
        ins.log_event('ALREADY_RUNNING', owner=ins.owner_pid())
        allow_foreground(ins.owner_pid())
        if ins.send('activate', arguments) is not None:
            ins.log_event('ACTIVATE_SENT', owner=ins.owner_pid())
            return None
        if not ins.is_running():
            continue  # it was just closing
        if show_window_of(ins.owner_pid()) == 'shown':
            ins.log_event('SHOWN_WITHOUT_ANSWER', owner=ins.owner_pid())
            return None
        ins.log_event('NOT_RESPONDING', owner=ins.owner_pid())
        answer = ask_about_hung()
        gc.collect()  # Tk objects of a closed window must not be freed later by a worker thread
        if answer == 'restart':
            ins.terminate_owner()
        elif answer != 'wait':
            return None


def ask_about_hung():
    """'wait', 'restart' or '' (give up). The second program never starts beside the first one."""
    root = tk.Tk()
    theme.apply_theme(root)
    root.title(product.current().name)
    root.resizable(False, False)
    answer = {'value': ''}

    def choose(value):
        answer['value'] = value
        root.destroy()
    ttk.Label(root, padding=16, wraplength=460, justify='left', text=tr(
        'The program is already running (process {pid}), but it does not respond. It may be busy with a '
        'large file.\n\nIf you close it by force, the run can be continued later, but the step of the '
        'current file may have to be repeated.', pid=ins.owner_pid())).pack()
    buttons = ttk.Frame(root, padding=(16, 0, 16, 16))
    buttons.pack(fill='x')
    ttk.Button(buttons, text=tr('Wait'), style='Accent.TButton', command=lambda: choose('wait')).pack(side='left')
    ttk.Button(buttons, text=tr('Close by force and restart'), command=lambda: confirm_restart(root, choose)).pack(
        side='left', padx=8)
    ttk.Button(buttons, text=tr('Cancel'), command=lambda: choose('')).pack(side='right')
    root.mainloop()
    return answer['value']


def confirm_restart(root, choose):
    from . import dialogs
    if dialogs.askyesno(product.current().name, tr('Close the program that does not respond?'), parent=root):
        choose('restart')


def attach(root, instance, is_processing, open_path=None):
    """Answer the commands of other launches in the interface thread of this window."""
    remember_state(root)
    if instance is None:
        return

    def poll():
        for command, arguments, answer, done in instance.take_requests():
            if command == 'activate':
                ins.log_event('ACTIVATE_RECEIVED', window=describe(root), arguments=arguments)
                bring_to_front(root)
                if arguments and open_path and not is_processing() and root.grab_current() is None:
                    root.after_idle(open_path, arguments[0])
            answer.update(window=describe(root), processing=bool(is_processing()))
            done.set()
        root.after(150, poll)
    poll()
