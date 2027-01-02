# -*- coding: utf-8 -*-
"""Showing a minimized or hidden window again, together with its open dialogs."""
import os
import sys

from ..core.instance import log_event


def _user32():
    if sys.platform != 'win32':
        return None
    import ctypes
    return ctypes.windll.user32


def remember_state(root):
    """Remember whether the window is maximized, to restore it the same way."""
    root._shown_state = 'normal'

    def update(event):
        if event.widget is root:
            state = root.state()
            if state in ('normal', 'zoomed'):
                root._shown_state = state
    root.bind('<Configure>', update, add='+')
    root.bind('<Map>', update, add='+')


def describe(root):
    """'minimized', 'zoomed', 'normal' or 'hidden'."""
    return {'iconic': 'minimized', 'withdrawn': 'hidden'}.get(root.state(), root.state())


def _top_dialog(root):
    """The modal window that waits for an answer, if any."""
    grabbed = root.grab_current()
    if grabbed is not None:
        return grabbed.winfo_toplevel()
    dialogs = [w for w in root.winfo_children() if w.winfo_class() == 'Toplevel' and w.winfo_exists()]
    return dialogs[-1] if dialogs else None


def _to_foreground(window):
    """Windows lets only the active program take the focus: borrow its input queue, else blink."""
    user32 = _user32()
    if user32 is None:
        return
    import ctypes
    from ctypes import wintypes
    user32.GetAncestor.restype = wintypes.HWND
    user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    for name in ('SetForegroundWindow', 'BringWindowToTop'):
        getattr(user32, name).argtypes = [wintypes.HWND]
    handle = user32.GetAncestor(window.winfo_id(), 2)  # GA_ROOT
    active = user32.GetForegroundWindow()
    if active == handle:
        return
    ours = ctypes.windll.kernel32.GetCurrentThreadId()
    theirs = user32.GetWindowThreadProcessId(active, None) if active else 0
    attached = bool(theirs and theirs != ours and user32.AttachThreadInput(ours, theirs, True))
    try:
        user32.BringWindowToTop(handle)
        user32.SetForegroundWindow(handle)
    finally:
        if attached:
            user32.AttachThreadInput(ours, theirs, False)
    if user32.GetForegroundWindow() != handle:
        class FlashInfo(ctypes.Structure):
            _fields_ = [('cbSize', wintypes.UINT), ('hwnd', wintypes.HWND), ('dwFlags', wintypes.DWORD),
                        ('uCount', wintypes.UINT), ('dwTimeout', wintypes.DWORD)]
        info = FlashInfo(0, handle, 0x3 | 0xC, 0, 0)  # FLASHW_ALL | FLASHW_TIMERNOFG
        info.cbSize = ctypes.sizeof(info)
        user32.FlashWindowEx(ctypes.byref(info))


def bring_to_front(root):
    """Restore the window the way it was (maximized or not) and raise it with its dialog."""
    try:
        before = describe(root)
        if before in ('minimized', 'hidden'):
            root.deiconify()
            if getattr(root, '_shown_state', 'normal') == 'zoomed' and root.state() != 'zoomed':
                root.state('zoomed')
        root.update_idletasks()
        window = root
        root.lift()
        dialog = _top_dialog(root)
        if dialog is not None and dialog is not root:
            if dialog.state() != 'normal':
                dialog.deiconify()
            dialog.lift(root)
            window = dialog
        window.attributes('-topmost', True)
        window.attributes('-topmost', False)
        window.focus_force()
        _to_foreground(window)
        log_event('WINDOW_SHOWN', before=before, after=describe(root), dialog=window is not root)
    except Exception as ex:
        log_event('WINDOW_ERROR', error=str(ex))


def ensure_visible(root):
    """Call before any question: nobody can answer a dialog of a minimized window."""
    try:
        if root is not None and root.winfo_exists() and root.state() in ('iconic', 'withdrawn'):
            log_event('DIALOG_WHILE_MINIMIZED')
            bring_to_front(root)
    except Exception as ex:
        log_event('WINDOW_ERROR', error=str(ex))


def show_window_of(pid):
    """Restore the window of another process (used when it does not answer). Windows only.

    Returns 'shown', 'hung' or '' (no window found or not Windows).
    """
    user32 = _user32()
    if user32 is None or not pid:
        return ''
    import ctypes
    from ctypes import wintypes
    found = []
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def visit(handle, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(wintypes.HWND(handle), ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(wintypes.HWND(handle)):
            found.append(handle)
        return True
    user32.EnumWindows(callback_type(visit), 0)
    for handle in found:
        if user32.IsHungAppWindow(wintypes.HWND(handle)):
            return 'hung'
    for handle in reversed(found):
        if user32.IsIconic(wintypes.HWND(handle)):
            user32.ShowWindowAsync(wintypes.HWND(handle), 9)  # SW_RESTORE
        user32.SetForegroundWindow(wintypes.HWND(handle))
    return 'shown' if found else ''


def allow_foreground(pid):
    """Let the running window take the focus from this newly launched process."""
    user32 = _user32()
    if user32 is not None and pid:
        user32.AllowSetForegroundWindow(int(pid))


def absolute(arguments):
    return [os.path.abspath(a) for a in arguments if a]
