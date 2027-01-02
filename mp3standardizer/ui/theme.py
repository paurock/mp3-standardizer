# -*- coding: utf-8 -*-
"""Window styling that follows the Windows theme (light/dark + accent color).

Standard library only: settings are read from the Windows registry (winreg),
the dark title bar is set through DWM (ctypes), and Tkinter/ttk widgets are
recolored through the ``clam`` theme.

If the registry is unavailable (not Windows, or a read error), the light
theme with the standard blue accent is used.

Platform hooks for other OSes: system_settings() (theme and accent detection)
and set_titlebar_dark() (dark title bar). For Linux/macOS it is enough to add
branches to these two functions; the rest of the UI code does not change.
"""
import os

_ACCENT_PALETTE_PATH = r'Software\Microsoft\Windows\CurrentVersion\Explorer\Accent'
_PERSONALIZE_PATH = r'Software\Microsoft\Windows\CurrentVersion\Themes\Personalize'
_DWM_PATH = r'Software\Microsoft\Windows\DWM'

# DLL/ttk palette set by the last apply_theme() call.
_current_palette = None


# --------------------------------------------------------------------------- color helpers


def _rgb(hex_or_tuple):
    if isinstance(hex_or_tuple, str):
        s = hex_or_tuple.lstrip('#')
        return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
    return tuple(hex_or_tuple[:3])


def _hex(rgb):
    r, g, b = [max(0, min(255, int(round(c)))) for c in rgb[:3]]
    return f'#{r:02x}{g:02x}{b:02x}'


def _mix(c1, c2, amount):
    """Blend colors: amount=0 → c1, amount=1 → c2."""
    a = _rgb(c1)
    b = _rgb(c2)
    return _hex(tuple(a[i] * (1.0 - amount) + b[i] * amount for i in range(3)))


def _luminance(color):
    r, g, b = [c / 255.0 for c in _rgb(color)]

    def lin(v):
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4

    return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)


def _contrast_text(bg_color):
    return '#111111' if _luminance(bg_color) > 0.55 else '#ffffff'


# --------------------------------------------------------------------------- reading the Windows theme


def _read_dword(path, name):
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
        value, _kind = winreg.QueryValueEx(key, name)
        return int(value)


def _read_bytes(path, name):
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
        value, _kind = winreg.QueryValueEx(key, name)
        return bytes(value)


def system_settings():
    """Return (dark: bool, accent_rgb: tuple, accent_palette: list[tuple])."""
    dark = False
    accent = None
    accent_palette = []
    if os.name == 'nt':
        try:
            light = _read_dword(_PERSONALIZE_PATH, 'AppsUseLightTheme')
            dark = (light == 0)
        except Exception:
            try:
                dark = (_read_dword(_PERSONALIZE_PATH, 'SystemUsesLightTheme') == 0)
            except Exception:
                dark = False
        try:
            # DWM AccentColor is stored as 0xAABBGGRR
            v = _read_dword(_DWM_PATH, 'AccentColor')
            accent = (v & 0xFF, (v >> 8) & 0xFF, (v >> 16) & 0xFF)
        except Exception:
            try:
                # ColorizationColor is stored as 0xAARRGGBB
                v = _read_dword(_DWM_PATH, 'ColorizationColor')
                accent = ((v >> 16) & 0xFF, (v >> 8) & 0xFF, v & 0xFF)
            except Exception:
                accent = None
        try:
            raw = _read_bytes(_ACCENT_PALETTE_PATH, 'AccentPalette')
            if len(raw) >= 24:
                accent_palette = [
                    (raw[i], raw[i + 1], raw[i + 2]) for i in range(0, min(len(raw), 32) - 2, 3)
                ]
        except Exception:
            accent_palette = []
    if accent is None:
        accent = (0, 103, 192) if not dark else (76, 194, 255)
    return dark, accent, accent_palette


# --------------------------------------------------------------------------- palette


def build_palette(dark=False, accent=(0, 103, 192), accent_palette=None):
    """Build a ttk/Tk palette from the dark/light theme and the accent color."""
    accent = tuple(accent[:3])
    accent_palette = list(accent_palette or [])
    accent_hex = _hex(accent)
    white = '#ffffff'
    black = '#000000'

    if dark:
        bg = '#202020'
        surface = '#2b2b2b'
        surface_alt = '#333333'
        text = '#f2f2f2'
        muted = '#a6a6a6'
        disabled = '#6e6e6e'
        border = '#3d3d3d'
        input_bg = '#2d2d2d'
        input_fg = '#f2f2f2'
        button_bg = '#2d2d2d'
        button_hover = '#3a3a3a'
        button_pressed = '#262626'
        success = '#6ccb5f'
        error = '#ff8a8a'
        warn = '#f0c36d'
        accent_hover = _mix(accent_hex, white, 0.12)
        accent_pressed = _mix(accent_hex, black, 0.18)
        # for text/links on a dark background use the lightest accent shade
        light_candidate = _hex(accent_palette[0]) if accent_palette else None
        if light_candidate and _luminance(light_candidate) >= 0.55:
            accent_text = light_candidate
        else:
            accent_text = _mix(accent_hex, white, 0.55)
        accent_fg = _contrast_text(accent_hex)
    else:
        bg = '#f3f3f3'
        surface = '#ffffff'
        surface_alt = '#eaeaea'
        text = '#1a1a1a'
        muted = '#5f5f5f'
        disabled = '#9a9a9a'
        border = '#c8c8c8'
        input_bg = '#ffffff'
        input_fg = '#1a1a1a'
        button_bg = '#ffffff'
        button_hover = '#ececec'
        button_pressed = '#e0e0e0'
        success = '#107c10'
        error = '#c42b1c'
        warn = '#8a5a00'
        accent_hover = _mix(accent_hex, white, 0.10)
        accent_pressed = _mix(accent_hex, black, 0.12)
        if _luminance(accent_hex) > 0.48:
            accent_text = _mix(accent_hex, black, 0.35)
        else:
            accent_text = accent_hex
        accent_fg = _contrast_text(accent_hex)

    return {
        'dark': bool(dark),
        'bg': bg,
        'surface': surface,
        'surface_alt': surface_alt,
        'text': text,
        'muted': muted,
        'disabled': disabled,
        'border': border,
        'input_bg': input_bg,
        'input_fg': input_fg,
        'button_bg': button_bg,
        'button_hover': button_hover,
        'button_pressed': button_pressed,
        'accent': accent_hex,
        'accent_hover': accent_hover,
        'accent_pressed': accent_pressed,
        'accent_fg': accent_fg,
        'accent_text': accent_text,
        'select_bg': accent_hex,
        'select_fg': accent_fg,
        'success': success,
        'error': error,
        'warn': warn,
    }


def get_palette():
    """Palette from the current Windows settings."""
    dark, accent, accent_palette = system_settings()
    return build_palette(dark, accent, accent_palette)


def current_palette():
    """Palette applied by the last apply_theme() call (or the system one)."""
    global _current_palette
    if _current_palette is None:
        _current_palette = get_palette()
    return _current_palette


# --------------------------------------------------------------------------- window title bar (DWM)


def set_titlebar_dark(window, dark=True):
    """Turn the dark window title bar on or off (Windows 10 2004+/11)."""
    if os.name != 'nt':
        return
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.WinDLL('user32', use_last_error=True)
        dwmapi = ctypes.WinDLL('dwmapi', use_last_error=True)
        user32.GetParent.argtypes = [wintypes.HWND]
        user32.GetParent.restype = wintypes.HWND
        dwmapi.DwmSetWindowAttribute.argtypes = [
            wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
        dwmapi.DwmSetWindowAttribute.restype = ctypes.c_long
        window.update_idletasks()
        hwnd = user32.GetParent(window.winfo_id())
        if not hwnd:
            hwnd = window.winfo_id()
        value = ctypes.c_int(1 if dark else 0)
        for attr in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE: 20 (new builds), 19 (old builds)
            res = dwmapi.DwmSetWindowAttribute(
                hwnd, attr, ctypes.byref(value), ctypes.sizeof(value))
            if res == 0:
                break
    except Exception:
        pass


def style_window(window):
    """Style a Toplevel/dialog with the current palette (background + title bar)."""
    pal = current_palette()
    try:
        window.configure(bg=pal['bg'])
    except Exception:
        pass
    set_titlebar_dark(window, pal['dark'])
    try:
        window.after(60, lambda: set_titlebar_dark(window, pal['dark']))
    except Exception:
        pass


def style_text(widget, palette=None):
    """Recolor a classic tk.Text with the palette (background, text, selection, focus)."""
    pal = palette or current_palette()
    try:
        widget.configure(
            background=pal['input_bg'], foreground=pal['input_fg'],
            insertbackground=pal['text'], selectbackground=pal['select_bg'],
            selectforeground=pal['select_fg'], highlightthickness=1,
            highlightbackground=pal['border'], highlightcolor=pal['accent'],
            relief='flat', borderwidth=0, padx=8, pady=6)
    except Exception:
        pass
    return pal


# --------------------------------------------------------------------------- ttk styles


def apply_theme(root, palette=None):
    """Apply the theme to a Tk window. Returns the palette.

    ``palette`` can be passed explicitly (for example, for tests/preview).
    """
    global _current_palette
    import tkinter as tk
    from tkinter import ttk

    pal = palette or get_palette()
    _current_palette = pal
    font_name = 'Segoe UI'
    base_font = (font_name, 10)
    bold_font = (font_name, 10, 'bold')
    title_font = (font_name, 15, 'bold')

    try:
        root.configure(bg=pal['bg'])
    except Exception:
        pass

    # Defaults for classic tk widgets (Text, Listbox, etc.)
    opts = {
        '*Text.background': pal['input_bg'],
        '*Text.foreground': pal['input_fg'],
        '*Text.insertBackground': pal['text'],
        '*Text.selectBackground': pal['select_bg'],
        '*Text.selectForeground': pal['select_fg'],
        '*Text.highlightBackground': pal['border'],
        '*Text.highlightColor': pal['accent'],
        '*Text.highlightThickness': 1,
        '*Text.borderWidth': 0,
        '*Text.relief': 'flat',
        '*Label.background': pal['bg'],
        '*Label.foreground': pal['text'],
        '*Listbox.background': pal['input_bg'],
        '*Listbox.foreground': pal['input_fg'],
        '*Listbox.selectBackground': pal['select_bg'],
        '*Listbox.selectForeground': pal['select_fg'],
        '*Toplevel.background': pal['bg'],
        '*Menu.background': pal['surface'],
        '*Menu.foreground': pal['text'],
        '*Menu.activeBackground': pal['accent'],
        '*Menu.activeForeground': pal['accent_fg'],
        '*TCombobox*Listbox.background': pal['input_bg'],
        '*TCombobox*Listbox.foreground': pal['input_fg'],
        '*TCombobox*Listbox.selectBackground': pal['select_bg'],
        '*TCombobox*Listbox.selectForeground': pal['select_fg'],
    }
    for key, val in opts.items():
        try:
            root.option_add(key, val)
        except Exception:
            pass

    style = ttk.Style(root)
    try:
        style.theme_use('clam')
    except tk.TclError:
        pass

    style.configure(
        '.', background=pal['bg'], foreground=pal['text'],
        fieldbackground=pal['input_bg'], bordercolor=pal['border'],
        lightcolor=pal['surface'], darkcolor=pal['surface'],
        troughcolor=pal['surface_alt'], selectbackground=pal['select_bg'],
        selectforeground=pal['select_fg'], font=base_font)

    style.configure('TFrame', background=pal['bg'])
    style.configure('TLabel', background=pal['bg'], foreground=pal['text'])
    style.configure('Muted.TLabel', background=pal['bg'], foreground=pal['muted'])
    style.configure('Accent.TLabel', background=pal['bg'], foreground=pal['accent_text'],
                    font=bold_font)
    style.configure('Bold.TLabel', background=pal['bg'], foreground=pal['text'],
                    font=bold_font)
    style.configure('Big.TLabel', background=pal['bg'], foreground=pal['text'],
                    font=(font_name, 12))
    style.configure('Title.TLabel', background=pal['bg'], foreground=pal['text'],
                    font=title_font)
    style.configure('Success.TLabel', background=pal['bg'], foreground=pal['success'],
                    font=bold_font)
    style.configure('Error.TLabel', background=pal['bg'], foreground=pal['error'],
                    font=bold_font)
    style.configure('Warn.TLabel', background=pal['bg'], foreground=pal['warn'],
                    font=bold_font)

    # Pipeline steps in the window header.
    style.configure('Step.TLabel', background=pal['bg'], foreground=pal['muted'], font=base_font)
    style.configure('StepDone.TLabel', background=pal['bg'], foreground=pal['success'], font=base_font)
    style.configure('StepCurrent.TLabel', background=pal['bg'], foreground=pal['accent_text'],
                    font=bold_font)

    # Large title of the final screen and its color variants.
    style.configure('FinalTitle.TLabel', background=pal['bg'], foreground=pal['text'],
                    font=(font_name, 20, 'bold'))
    style.configure('FinalSuccess.FinalTitle.TLabel', background=pal['bg'], foreground=pal['success'])
    style.configure('FinalError.FinalTitle.TLabel', background=pal['bg'], foreground=pal['error'])
    style.configure('FinalWarn.FinalTitle.TLabel', background=pal['bg'], foreground=pal['warn'])
    style.configure('FinalInfo.FinalTitle.TLabel', background=pal['bg'], foreground=pal['accent_text'])

    style.configure('TLabelframe', background=pal['bg'], bordercolor=pal['border'],
                    lightcolor=pal['bg'], darkcolor=pal['bg'], relief='solid', borderwidth=1)
    style.configure('TLabelframe.Label', background=pal['bg'], foreground=pal['text'],
                    font=bold_font)

    # Regular buttons: a surface with a thin border.
    style.configure(
        'TButton', background=pal['button_bg'], foreground=pal['text'],
        bordercolor=pal['border'], lightcolor=pal['button_bg'], darkcolor=pal['button_bg'],
        focuscolor=pal['accent'], relief='flat', padding=(12, 5), font=base_font)
    style.map(
        'TButton',
        background=[('disabled', pal['surface_alt']), ('pressed', pal['button_pressed']),
                    ('active', pal['button_hover'])],
        foreground=[('disabled', pal['disabled'])],
        bordercolor=[('focus', pal['accent']), ('disabled', pal['border'])],
        lightcolor=[('pressed', pal['button_pressed']), ('active', pal['button_hover']),
                    ('disabled', pal['surface_alt'])],
        darkcolor=[('pressed', pal['button_pressed']), ('active', pal['button_hover']),
                   ('disabled', pal['surface_alt'])])

    # Primary action buttons: the system accent color.
    style.configure(
        'Accent.TButton', background=pal['accent'], foreground=pal['accent_fg'],
        bordercolor=pal['accent'], lightcolor=pal['accent'], darkcolor=pal['accent'],
        focuscolor=pal['accent_fg'], relief='flat', padding=(12, 5), font=base_font)
    style.map(
        'Accent.TButton',
        background=[('disabled', pal['surface_alt']), ('pressed', pal['accent_pressed']),
                    ('active', pal['accent_hover'])],
        foreground=[('disabled', pal['disabled'])],
        bordercolor=[('disabled', pal['border']), ('active', pal['accent_hover'])],
        lightcolor=[('disabled', pal['surface_alt']), ('active', pal['accent_hover'])],
        darkcolor=[('disabled', pal['surface_alt']), ('active', pal['accent_pressed'])])

    style.configure(
        'TCheckbutton', background=pal['bg'], foreground=pal['text'],
        focuscolor=pal['bg'], padding=(2, 4), font=base_font,
        indicatorbackground=pal['input_bg'], indicatorforeground=pal['accent_fg'],
        indicatorrelief='flat', indicatormargin=(0, 0, 8, 0), indicatordiameter=14)
    style.map(
        'TCheckbutton',
        background=[('active', pal['bg'])],
        foreground=[('disabled', pal['disabled'])],
        indicatorbackground=[('disabled', pal['surface_alt']), ('selected', pal['accent']),
                             ('active', pal['input_bg'])],
        indicatorforeground=[('disabled', pal['disabled']), ('selected', pal['accent_fg'])])

    style.configure(
        'TRadiobutton', background=pal['bg'], foreground=pal['text'],
        focuscolor=pal['bg'], padding=(2, 4), font=base_font,
        indicatorbackground=pal['input_bg'], indicatorforeground=pal['accent_fg'],
        indicatorrelief='flat', indicatormargin=(0, 0, 8, 0))
    style.map(
        'TRadiobutton',
        background=[('active', pal['bg'])],
        foreground=[('disabled', pal['disabled'])],
        indicatorbackground=[('disabled', pal['surface_alt']), ('selected', pal['accent']),
                             ('active', pal['input_bg'])],
        indicatorforeground=[('disabled', pal['disabled']), ('selected', pal['accent_fg'])])

    style.configure(
        'TEntry', fieldbackground=pal['input_bg'], foreground=pal['input_fg'],
        insertcolor=pal['text'], bordercolor=pal['border'], lightcolor=pal['border'],
        darkcolor=pal['border'], padding=(6, 4), relief='flat')
    style.map(
        'TEntry',
        fieldbackground=[('disabled', pal['surface_alt']), ('readonly', pal['surface_alt'])],
        foreground=[('disabled', pal['muted'])],
        bordercolor=[('focus', pal['accent'])],
        lightcolor=[('focus', pal['accent'])],
        darkcolor=[('focus', pal['accent'])])

    style.configure(
        'TCombobox', fieldbackground=pal['input_bg'], background=pal['button_bg'],
        foreground=pal['input_fg'], arrowcolor=pal['text'], bordercolor=pal['border'],
        lightcolor=pal['border'], darkcolor=pal['border'], padding=(6, 4))
    style.map(
        'TCombobox',
        fieldbackground=[('readonly', pal['input_bg']), ('disabled', pal['surface_alt'])],
        foreground=[('disabled', pal['muted'])],
        selectbackground=[('readonly', pal['input_bg'])],
        selectforeground=[('readonly', pal['input_fg'])],
        bordercolor=[('focus', pal['accent'])],
        lightcolor=[('focus', pal['accent'])],
        darkcolor=[('focus', pal['accent'])])

    style.configure(
        'Treeview', background=pal['surface'], fieldbackground=pal['surface'],
        foreground=pal['text'], bordercolor=pal['border'], lightcolor=pal['surface'],
        darkcolor=pal['surface'], relief='flat', rowheight=26, font=base_font)
    style.map(
        'Treeview',
        background=[('selected', pal['select_bg'])],
        foreground=[('selected', pal['select_fg'])])
    style.configure(
        'Treeview.Heading', background=pal['surface_alt'], foreground=pal['text'],
        bordercolor=pal['border'], lightcolor=pal['surface_alt'],
        darkcolor=pal['surface_alt'], relief='flat', padding=(8, 5), font=bold_font)
    style.map('Treeview.Heading', background=[('active', pal['button_hover'])])

    style.configure(
        'TScrollbar', background=pal['button_bg'], troughcolor=pal['surface_alt'],
        bordercolor=pal['bg'], arrowcolor=pal['text'], lightcolor=pal['button_bg'],
        darkcolor=pal['button_bg'], relief='flat', gripcount=0)
    style.map(
        'TScrollbar',
        background=[('pressed', pal['accent']), ('active', pal['button_hover'])],
        arrowcolor=[('disabled', pal['disabled'])])

    style.configure(
        'Horizontal.TProgressbar', background=pal['accent'], troughcolor=pal['surface_alt'],
        bordercolor=pal['surface_alt'], lightcolor=pal['accent'], darkcolor=pal['accent'],
        thickness=10)
    style.configure('TSeparator', background=pal['border'])

    set_titlebar_dark(root, pal['dark'])
    try:
        root.after(80, lambda: set_titlebar_dark(root, pal['dark']))
    except Exception:
        pass
    return pal
