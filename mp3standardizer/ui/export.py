# -*- coding: utf-8 -*-
"""Saving the report of a finished stage where the user wants it."""
import os
import time
from tkinter import filedialog

from .. import __version__
from ..core import fsutil as fs
from ..core import paths, product
from ..i18n import tr
from . import dialogs as messagebox


def read_report(path):
    """Text of a report the core has written, or '' if there is none."""
    try:
        with open(path, encoding='utf-8-sig') as f:
            return f.read().strip()
    except (OSError, TypeError, ValueError):
        return ''


def export_report(parent, title, text):
    """Ask for the file and save the report as `title`. Returns the path, or '' if it was not saved."""
    path = filedialog.asksaveasfilename(
        parent=parent, title=title, initialdir=paths.desktop_dir(),
        initialfile=f"{title} {time.strftime('%Y-%m-%d %H-%M')}.txt",
        defaultextension='.txt', filetypes=[(tr('Text file'), '*.txt')])
    if not path:
        return ''
    head = f"{title}\n{product.current().name} {__version__}, {time.strftime('%d.%m.%Y %H:%M')}"
    content = f'{head}\n\n{text.strip()}\n'.replace('\n', os.linesep)
    try:
        # with a mark, so that Notepad recognizes the encoding
        fs.write_file_atomic(path, b'\xef\xbb\xbf' + content.encode('utf-8'), fs.temp_path_beside(path))
    except OSError as ex:
        messagebox.showerror(title, tr('Could not save the report: {error}', error=ex), parent=parent)
        return ''
    messagebox.showinfo(title, tr('The report is saved:\n{path}', path=path), parent=parent)
    return path
