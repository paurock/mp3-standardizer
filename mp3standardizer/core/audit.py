# -*- coding: utf-8 -*-
"""Compare the Mixxx database with the files on the disk, without the rename log.

Changes nothing. A missing file that is found elsewhere under the same name and
with the same size is returned as a log entry; core.heal applies it the same way
as any other rename, so duplicates and user data are handled in one place.
"""
import os
import time

from ..i18n import tr
from . import fsutil as fs
from . import mixxx as mx

SKIPPED_FOLDERS = ('$recycle.bin', 'system volume information', '.git')


def _library_files(roots):
    """{path key: (path, size)} of all MP3 files of the library."""
    files = {}
    for root in roots:
        for folder, dirs, names in os.walk(mx.from_db_path(root)):
            dirs[:] = [d for d in dirs if d.lower() not in SKIPPED_FOLDERS]
            for name in names:
                if name.lower().endswith('.mp3') and not name.startswith(fs.TMP_PREFIX):
                    path = os.path.join(folder, name)
                    try:
                        files[fs.norm_key(path)] = (path, os.path.getsize(path))
                    except OSError:
                        pass
    return files


_KBPS = {  # (MPEG 1?, layer) -> bitrates
    (True, 1): (32, 64, 96, 128, 160, 192, 224, 256, 288, 320, 352, 384, 416, 448),
    (True, 2): (32, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 384),
    (True, 3): (32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320),
    (False, 1): (32, 48, 56, 64, 80, 96, 112, 128, 144, 160, 176, 192, 224, 256),
    (False, 2): (8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160),
}
_KBPS[(False, 3)] = _KBPS[(False, 2)]


def _frame_length(data, at):
    """Length of the MPEG audio frame that starts at `at`, or 0."""
    if at + 4 > len(data) or data[at] != 0xFF or data[at + 1] & 0xE0 != 0xE0:
        return 0
    version, layer = data[at + 1] >> 3 & 3, 4 - (data[at + 1] >> 1 & 3)
    bitrate, rate = data[at + 2] >> 4, data[at + 2] >> 2 & 3
    if version == 1 or layer == 4 or bitrate in (0, 15) or rate == 3:
        return 0
    hertz = (44100, 48000, 32000)[rate] // {3: 1, 2: 2, 0: 4}[version]
    bits = _KBPS[(version == 3, layer)][bitrate - 1] * 1000
    padding = data[at + 2] >> 1 & 1
    if layer == 1:
        return (12 * bits // hertz + padding) * 4
    return (72 if layer == 3 and version != 3 else 144) * bits // hertz + padding


def has_mpeg_audio(data):
    """True if three frames in a row are found: otherwise no player can open the file."""
    at = data.find(b'\xff')
    while 0 <= at < 1024 * 1024:
        second = _frame_length(data, at)
        third = _frame_length(data, at + second) if second else 0
        if third and _frame_length(data, at + second + third):
            return True
        at = data.find(b'\xff', at + 1)
    return False


def _tracks(con):
    return [dict(row) for row in con.execute(
        'SELECT t.id AS loc_id, t.location, t.filesize, l.mixxx_deleted FROM track_locations t '
        'JOIN library l ON l.location=t.id')]


def _moved_entry(track, path, size):
    return {'ts': time.strftime('%Y-%m-%d %H:%M:%S'), 'action': 'rename', 'status': 'updated',
            'moved_only': True, 'old_path': track['location'], 'new_path': mx.to_db_path(path),
            'old_basename': mx.path_basename(track['location']), 'new_basename': os.path.basename(path),
            'old_size': size, 'new_size': size, 'audio_md5': mx.audio_md5_file(path)[0]}


def audit(db_path, known=(), scan_library=True, deep=False, progress=None, should_stop=None):
    """Check every track of the library.

    `known` - loc_id of the tracks the rename log already explains. `deep` reads
    every MP3 file, which takes long on a large library.
    Returns 'moved' (log entries), 'missing', 'offline' (the drive or the root folder
    is not available), 'not_in_database', 'damaged' (lists of paths) and 'integrity'.
    """
    result = {'moved': [], 'missing': [], 'offline': [], 'not_in_database': [], 'damaged': [],
              'integrity': 'ok', 'tracks': 0}
    db = mx.MixxxDB(db_path)
    try:
        if db.error:
            raise RuntimeError(db.error)
        result['integrity'] = str(db.con.execute('PRAGMA quick_check(1)').fetchone()[0])
        tracks, roots = _tracks(db.con), db.roots()
    finally:
        db.close()
    result['tracks'] = len(tracks)
    files = _library_files(roots) if scan_library else {}
    away = [root for root in roots if not os.path.isdir(mx.from_db_path(root))]
    in_database = {fs.norm_key(t['location']) for t in tracks}
    lost = []
    for track in tracks:
        if track['loc_id'] in known or track['mixxx_deleted'] or os.path.isfile(mx.from_db_path(track['location'])):
            continue
        if fs.is_under_any_root(track['location'], away):
            result['offline'].append(track['location'])
        else:
            lost.append(track)

    by_name = {}
    for path, size in files.values():
        by_name.setdefault((os.path.basename(path).lower(), size), []).append(path)
    wanted = {}
    for track in lost:
        wanted.setdefault((mx.path_basename(track['location']).lower(), track['filesize']), []).append(track)
    for name, same in wanted.items():
        found = by_name.get(name, []) if name[1] else []
        if len(found) == len(same) == 1:
            try:
                result['moved'].append(_moved_entry(same[0], found[0], name[1]))
                in_database.add(fs.norm_key(found[0]))
                continue
            except Exception:
                pass  # unreadable: leave it to the user
        result['missing'] += [t['location'] for t in same]
    result['not_in_database'] = sorted(p for key, (p, _) in files.items() if key not in in_database)

    if deep:
        paths = {key: path for key, (path, _) in files.items()}
        for track in tracks:
            path = mx.from_db_path(track['location'])
            if path.lower().endswith('.mp3') and os.path.isfile(path):
                paths.setdefault(fs.norm_key(path), path)
        for number, path in enumerate(sorted(paths.values()), 1):
            if should_stop and should_stop():
                break
            try:
                if not has_mpeg_audio(mx.read_mp3_info(path)['audio']):
                    result['damaged'].append(tr('{path}: no MP3 audio inside', path=path))
            except Exception as ex:
                result['damaged'].append(f'{path}: {ex}')
            if progress:
                progress(number, len(paths))
    return result
