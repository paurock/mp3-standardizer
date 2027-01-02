# -*- coding: utf-8 -*-
"""Collecting the MP3 files to process."""
import ntpath
import os

from .paths import file_added_ns


def collect_folder_mp3s(folder, recursive=False):
    """Find the MP3 files in a folder (the same way the standardizer does)."""
    folder = os.path.abspath(folder)
    files = []
    if not os.path.isdir(folder):
        return files
    if recursive:
        for dp, dn, fn in os.walk(folder):
            dn[:] = [d for d in dn if not d.lower().startswith(('_backup', '.', 'mp3_backup'))]
            for f in fn:
                if f.lower().endswith('.mp3'):
                    files.append(os.path.join(dp, f))
    else:
        try:
            for name in os.listdir(folder):
                p = os.path.join(folder, name)
                if name.lower().endswith('.mp3') and os.path.isfile(p):
                    files.append(p)
        except OSError:
            pass
    files.sort(key=file_added_ns)
    return files


def collect_selected_mp3s(paths):
    """Filter and normalize the list of files chosen by the user."""
    seen = set()
    files = []
    for p in paths or []:
        ap = os.path.abspath(str(p))
        if not ap.lower().endswith('.mp3'):
            continue
        k = os.path.normcase(ap)
        if k in seen:
            continue
        seen.add(k)
        if os.path.isfile(ap):
            files.append(ap)
    files.sort(key=file_added_ns)
    return files


def common_folder(paths):
    """Common folder of the chosen files (for the backup name and the report)."""
    values = [str(path) for path in paths or []]
    if not values:
        return ''
    is_windows = all(ntpath.splitdrive(path)[0] or '\\' in path for path in values)
    pathmod = ntpath if is_windows else os.path
    dirs = [pathmod.dirname(pathmod.abspath(path)) for path in values]
    try:
        return pathmod.commonpath(dirs)
    except ValueError:
        return dirs[0]
