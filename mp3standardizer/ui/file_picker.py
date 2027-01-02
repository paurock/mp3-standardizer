# -*- coding: utf-8 -*-
"""Pick files or a folder with one button.

On Windows this is the system GetOpenFileNameW dialog with a "Select" button:
  * files selected → ('files', [paths]);
  * nothing selected and "Select" clicked → ('folder', the folder open in the dialog);
  * Cancel / Esc / closing the window → (None, None).
On other OSes (or if the native call is unavailable) a Tkinter fallback is used.
"""
import os

from ..i18n import tr


def _pick_windows_files_or_folder(owner, initialdir, title):
    """System dialog: files (several are allowed) or a folder.

    The confirmation button is called "Select":
      * files selected → the selected files are returned;
      * nothing selected → the folder open in the dialog is returned;
      * Cancel / Esc / closing the window → (None, None), the selection does not change.
    Returns (kind, value): ('files', [paths]) | ('folder', path) | (None, None).
    """
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL('user32', use_last_error=True)
    comdlg32 = ctypes.WinDLL('comdlg32', use_last_error=True)

    user32.GetParent.argtypes = [wintypes.HWND]
    user32.GetParent.restype = wintypes.HWND
    user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, ctypes.c_size_t, ctypes.c_void_p]
    user32.SendMessageW.restype = ctypes.c_ssize_t
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t]
    user32.PostMessageW.restype = wintypes.BOOL
    user32.GetDlgItem.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetDlgItem.restype = wintypes.HWND
    user32.SetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPCWSTR]
    user32.SetWindowTextW.restype = wintypes.BOOL
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetClassNameW.restype = ctypes.c_int
    user32.GetDlgCtrlID.argtypes = [wintypes.HWND]
    user32.GetDlgCtrlID.restype = ctypes.c_int
    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.IsWindow.restype = wintypes.BOOL
    user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
    user32.SetWindowLongPtrW.restype = ctypes.c_void_p
    user32.CallWindowProcW.argtypes = [ctypes.c_void_p, wintypes.HWND, wintypes.UINT,
                                       ctypes.c_size_t, ctypes.c_ssize_t]
    user32.CallWindowProcW.restype = ctypes.c_ssize_t
    user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT,
                                      ctypes.c_size_t, ctypes.c_ssize_t]
    user32.DefWindowProcW.restype = ctypes.c_ssize_t
    comdlg32.GetOpenFileNameW.argtypes = [ctypes.c_void_p]
    comdlg32.GetOpenFileNameW.restype = wintypes.BOOL
    comdlg32.CommDlgExtendedError.argtypes = []
    comdlg32.CommDlgExtendedError.restype = wintypes.DWORD

    HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_size_t, wintypes.HWND, wintypes.UINT,
                                  ctypes.c_void_p, ctypes.c_void_p)
    WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT,
                                 ctypes.c_size_t, ctypes.c_ssize_t)
    ENUMCHILDPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumChildWindows.argtypes = [wintypes.HWND, ENUMCHILDPROC, wintypes.LPARAM]
    user32.EnumChildWindows.restype = wintypes.BOOL

    class OPENFILENAMEW(ctypes.Structure):
        _fields_ = [
            ('lStructSize', wintypes.DWORD),
            ('hwndOwner', wintypes.HWND),
            ('hInstance', wintypes.HINSTANCE),
            ('lpstrFilter', wintypes.LPCWSTR),
            ('lpstrCustomFilter', wintypes.LPWSTR),
            ('nMaxCustFilter', wintypes.DWORD),
            ('nFilterIndex', wintypes.DWORD),
            ('lpstrFile', wintypes.LPWSTR),
            ('nMaxFile', wintypes.DWORD),
            ('lpstrFileTitle', wintypes.LPWSTR),
            ('nMaxFileTitle', wintypes.DWORD),
            ('lpstrInitialDir', wintypes.LPCWSTR),
            ('lpstrTitle', wintypes.LPCWSTR),
            ('Flags', wintypes.DWORD),
            ('nFileOffset', wintypes.WORD),
            ('nFileExtension', wintypes.WORD),
            ('lpstrDefExt', wintypes.LPCWSTR),
            ('lCustData', ctypes.c_ssize_t),
            ('lpfnHook', HOOKPROC),
            ('lpTemplateName', wintypes.LPCWSTR),
            ('pvReserved', ctypes.c_void_p),
            ('dwReserved', wintypes.DWORD),
            ('FlagsEx', wintypes.DWORD),
        ]

    class NMHDR(ctypes.Structure):
        _fields_ = [
            ('hwndFrom', wintypes.HWND),
            ('idFrom', ctypes.c_size_t),
            ('code', wintypes.UINT),
        ]

    WM_NOTIFY = 0x004E
    WM_COMMAND = 0x0111
    WM_NCDESTROY = 0x0082
    GWLP_WNDPROC = -4
    IDOK = 1
    IDCANCEL = 2
    BN_CLICKED = 0
    CDN_INITDONE = 0xFFFFFDA7
    CDN_FOLDERCHANGE = 0xFFFFFDA5
    CDM_GETFOLDERPATH = 0x0466  # WM_USER + 102

    OFN_ALLOWMULTISELECT = 0x00000200
    OFN_EXPLORER = 0x00080000
    OFN_PATHMUSTEXIST = 0x00000800
    OFN_HIDEREADONLY = 0x00000004
    OFN_ENABLEHOOK = 0x00000020
    OFN_NOCHANGEDIR = 0x00000008
    OFN_ENABLESIZING = 0x00800000

    folder_holder = {'path': initialdir or ''}
    choose_folder = {'flag': False}
    subclass = {'hwnd': None, 'old': None, 'proc': None, 'edit': None}

    def find_filename_edit(dlg):
        found = []

        @ENUMCHILDPROC
        def cb(child, _lparam):
            cls = ctypes.create_unicode_buffer(32)
            user32.GetClassNameW(child, cls, 32)
            if cls.value == 'Edit' and user32.GetDlgCtrlID(child) == 1148:
                found.append(child)
                return False
            return True

        user32.EnumChildWindows(dlg, cb, 0)
        return found[0] if found else None

    @WNDPROC
    def dialog_subclass(h, msg, wparam, lparam):
        try:
            if msg == WM_COMMAND:
                ctrl_id = wparam & 0xFFFF
                notify_code = (wparam >> 16) & 0xFFFF
                if ctrl_id == IDOK and notify_code == BN_CLICKED:
                    edit = subclass.get('edit')
                    no_files = False
                    if edit and user32.IsWindow(edit):
                        n = user32.GetWindowTextLengthW(edit)
                        if n <= 0:
                            no_files = True
                        else:
                            text = ctypes.create_unicode_buffer(n + 1)
                            user32.GetWindowTextW(edit, text, n + 1)
                            no_files = not text.value.strip()
                    if no_files:
                        # Nothing is selected: "Select" means the current folder.
                        choose_folder['flag'] = True
                        user32.PostMessageW(h, WM_COMMAND, IDCANCEL, 0)
                        return 0
        except Exception:
            pass
        old = subclass.get('old')
        if msg == WM_NCDESTROY and old:
            user32.SetWindowLongPtrW(h, GWLP_WNDPROC, old)
            subclass['old'] = None
        if old:
            return user32.CallWindowProcW(old, h, msg, wparam, lparam)
        return user32.DefWindowProcW(h, msg, wparam, lparam)

    def install_subclass(dlg):
        if subclass.get('hwnd') == dlg and subclass.get('old'):
            return
        subclass['edit'] = find_filename_edit(dlg)
        subclass['proc'] = dialog_subclass
        old = user32.SetWindowLongPtrW(
            dlg, GWLP_WNDPROC, ctypes.cast(dialog_subclass, ctypes.c_void_p))
        if old:
            subclass['old'] = old
            subclass['hwnd'] = dlg

    @HOOKPROC
    def hook(hwnd, msg, wparam, lparam):
        try:
            if msg == WM_NOTIFY and lparam:
                nm = ctypes.cast(lparam, ctypes.POINTER(NMHDR)).contents
                if nm.code in (CDN_INITDONE, CDN_FOLDERCHANGE):
                    dlg = nm.hwndFrom or hwnd
                    buf = ctypes.create_unicode_buffer(32768)
                    res = user32.SendMessageW(
                        dlg, CDM_GETFOLDERPATH, len(buf),
                        ctypes.cast(buf, ctypes.c_void_p))
                    if res > 0 and buf.value:
                        folder_holder['path'] = buf.value
                    if nm.code == CDN_INITDONE:
                        btn = user32.GetDlgItem(dlg, IDOK)
                        if btn:
                            user32.SetWindowTextW(btn, tr('Select'))
                        install_subclass(dlg)
        except Exception:
            pass
        return 0

    buf = ctypes.create_unicode_buffer(65536)
    ofn = OPENFILENAMEW()
    ofn.lStructSize = ctypes.sizeof(OPENFILENAMEW)
    try:
        hwnd = user32.GetParent(owner.winfo_id()) or owner.winfo_id()
    except Exception:
        hwnd = None
    ofn.hwndOwner = hwnd
    ofn.lpstrFilter = '%s (*.mp3)\0*.mp3\0%s (*.*)\0*.*\0\0' % (tr('MP3 files'), tr('All files'))
    ofn.nFilterIndex = 1
    ofn.lpstrFile = ctypes.cast(buf, wintypes.LPWSTR)
    ofn.nMaxFile = len(buf)
    ofn.lpstrInitialDir = initialdir or None
    ofn.lpstrTitle = title
    ofn.Flags = (OFN_ALLOWMULTISELECT | OFN_EXPLORER | OFN_PATHMUSTEXIST | OFN_HIDEREADONLY
                 | OFN_ENABLEHOOK | OFN_NOCHANGEDIR | OFN_ENABLESIZING)
    ofn.lpfnHook = hook

    ok = comdlg32.GetOpenFileNameW(ctypes.byref(ofn))
    if ok:
        parts = buf[:].split('\0')
        while parts and parts[-1] == '':
            parts.pop()
        if not parts:
            return 'folder', folder_holder['path'] or initialdir
        if len(parts) == 1:
            path = parts[0]
            if os.path.isdir(path):
                return 'folder', path
            return 'files', [path]
        base = parts[0]
        files = [os.path.join(base, name) for name in parts[1:] if name]
        if files:
            return 'files', files
        return 'folder', base
    err = comdlg32.CommDlgExtendedError()
    if err:
        raise OSError(f'GetOpenFileNameW error 0x{err:08x}')
    if choose_folder['flag']:
        # "Select" was clicked with no files selected: take the open folder.
        folder = folder_holder['path'] or initialdir
        if folder and os.path.isdir(folder):
            return 'folder', folder
    # Cancel / Esc / closing the window: the selection does not change.
    return None, None


def pick_files_or_folder(owner, initialdir, title):
    """One pick button: return ('files', [...]) or ('folder', path)."""
    if os.name == 'nt':
        try:
            return _pick_windows_files_or_folder(owner, initialdir, title)
        except Exception:
            pass
    # Fallback (not Windows, or the system call is unavailable).
    from tkinter import filedialog
    paths = filedialog.askopenfilenames(
        parent=owner, title=title, initialdir=initialdir,
        filetypes=[(tr('MP3 files'), '*.mp3'), (tr('All files'), '*.*')])
    if paths:
        return 'files', list(paths)
    d = filedialog.askdirectory(parent=owner, title=tr('Select a whole folder'), initialdir=initialdir)
    if d:
        return 'folder', d
    return None, None
