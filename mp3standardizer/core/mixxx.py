# -*- coding: utf-8 -*-
"""Access to the Mixxx database.

Contains:
  * MixxxDB - reads the Mixxx library (read only);
  * MixxxLibrary - MixxxDB as the library interface used by the standardizer;
  * delete_track_rows, sqlite_backup.

Path and JSONL helpers live in mp3standardizer.core.fsutil; default paths, the
"is Mixxx running" check and the file added time live in mp3standardizer.core.paths.
Both are re-exported here for convenience.
"""
import hashlib
import os
import sqlite3
import time
import urllib.parse

from .. import __version__  # noqa: F401  (compatibility: mx.__version__)
from ..i18n import tr
from .fsutil import (  # noqa: F401  (re-export)
    append_jsonl,
    from_db_path,
    is_under_any_root,
    is_under_root,
    load_jsonl,
    move_file_to_folder,
    norm_key,
    path_basename,
    path_dirname,
    to_db_path,
    unique_dest_path,
)
from .session import RunInterrupted
from .paths import (  # noqa: F401  (re-export)
    default_db_backup_dir,
    default_mixxx_db,
    default_old_dupes_dir,
    default_rename_log,
    is_mixxx_running,
)


def read_mp3_info(path):
    """Lazily import the parser from the standardization core to avoid duplicating ID3/MP3 code."""
    from . import standardize
    return standardize.read_mp3_info(path)


def audio_md5_info(info):
    return hashlib.md5(info['audio']).hexdigest()


def audio_md5_file(path):
    """MD5 of the audio data only (without tags), computed the same way as in the standardizer."""
    info = read_mp3_info(path)
    return audio_md5_info(info), info


def extra_text(info, fid):
    """Text of a useful frame from info['extras'] (TPE2/TCOM/TIT1 etc.)."""
    from . import standardize
    for fid_, body in info.get('extras') or []:
        if fid_ == fid:
            try:
                return standardize.decode_text(body)
            except Exception:
                return ''
    return ''


def _open_ro(path):
    uri = 'file:' + urllib.parse.quote(os.path.abspath(path).replace('\\', '/'), safe='/:') + '?mode=ro'
    con = sqlite3.connect(uri, uri=True)
    con.row_factory = sqlite3.Row
    return con


class MixxxDB:
    """Read the Mixxx library (read only)."""

    def __init__(self, path=None):
        self.path = os.path.abspath(path or default_mixxx_db())
        self.exists = os.path.isfile(self.path)
        self.error = ''
        self.con = None
        self._loc_by_key = None
        self._roots = None
        if self.exists:
            try:
                self.con = _open_ro(self.path)
            except Exception as e:
                self.error = str(e)
        else:
            self.error = tr('Mixxx database not found: {path}', path=self.path)

    def close(self):
        try:
            if self.con is not None:
                self.con.close()
        except Exception:
            pass
        self.con = None

    def _ensure_con(self):
        if self.con is None:
            raise RuntimeError(self.error or tr('Mixxx database is unavailable'))

    def roots(self):
        """Library roots: from directories, otherwise from the track_locations folders.

        The letter case is kept: paths found under a root go to the database, and
        Mixxx compares them case-sensitively.
        """
        if self._roots is not None:
            return self._roots
        self._ensure_con()
        roots = []
        try:
            for r in self.con.execute("SELECT directory FROM directories"):
                p = r[0]
                if p:
                    k = str(p).replace('\\', '/')
                    if not k.endswith('/'):
                        k += '/'
                    roots.append(k)
        except Exception:
            pass
        if not roots:
            try:
                for r in self.con.execute("SELECT DISTINCT directory FROM track_locations WHERE directory IS NOT NULL AND directory != ''"):
                    k = str(r[0]).replace('\\', '/')
                    # drive root, for example f:/
                    if len(k) >= 2 and k[1] == ':':
                        # use the common drive root so that new folders match too
                        roots.append(k[:3] if len(k) >= 3 and k[2] == '/' else k + '/')
            except Exception:
                pass
        # unique values
        seen = set()
        out = []
        for r in roots:
            if norm_key(r) not in seen:
                seen.add(norm_key(r))
                out.append(r)
        self._roots = out
        return out

    def load_locations(self):
        if self._loc_by_key is not None:
            return self._loc_by_key
        self._ensure_con()
        d = {}
        try:
            for r in self.con.execute("SELECT id, location, filename, directory, filesize, fs_deleted, needs_verification FROM track_locations"):
                key = norm_key(r['location'])
                if key:
                    d[key] = dict(r)
        except Exception:
            d = {}
        self._loc_by_key = d
        return d

    def find_location_by_path(self, path):
        return self.load_locations().get(norm_key(path))

    def is_in_library(self, path):
        return self.find_location_by_path(path) is not None

    def get_track(self, path=None, loc_id=None):
        """track_locations row + library row (if any) by path or location id."""
        self._ensure_con()
        if loc_id is None:
            loc = self.find_location_by_path(path)
            if not loc:
                return None
            loc_id = loc['id']
        t = self.con.execute("SELECT * FROM track_locations WHERE id=?", (loc_id,)).fetchone()
        if not t:
            return None
        t = dict(t)
        lib = self.con.execute("SELECT * FROM library WHERE location=? ORDER BY id LIMIT 1", (loc_id,)).fetchone()
        libd = dict(lib) if lib else {}
        out = {'location': t, 'library': libd, 'loc_id': loc_id, 'lib_id': libd.get('id')}
        return out

    def get_track_full(self, path=None, loc_id=None):
        """Everything needed for comparing conflicts and for reports."""
        tr = self.get_track(path=path, loc_id=loc_id)
        if not tr:
            return None
        self._ensure_con()
        libd = tr['library'] or {}
        lib_id = libd.get('id')
        full = dict(tr)
        full['cues'] = []
        full['playlists'] = []
        full['crates'] = []
        full['analysis_count'] = 0
        try:
            for r in self.con.execute("SELECT id, type, position, length, hotcue, label, color FROM cues WHERE track_id=? ORDER BY type, hotcue, position, id", (lib_id,)):
                full['cues'].append(dict(r))
        except Exception:
            pass
        if lib_id is not None:
            try:
                full['playlists'] = [r[0] for r in self.con.execute(
                    "SELECT p.name FROM PlaylistTracks pt JOIN Playlists p ON p.id=pt.playlist_id WHERE pt.track_id=? ORDER BY p.name", (lib_id,))]
            except Exception:
                pass
            try:
                full['crates'] = [r[0] for r in self.con.execute(
                    "SELECT c.name FROM crate_tracks ct JOIN crates c ON c.id=ct.crate_id WHERE ct.track_id=? ORDER BY c.name", (lib_id,))]
            except Exception:
                pass
        try:
            full['analysis_count'] = self.con.execute("SELECT COUNT(*) FROM track_analysis WHERE track_id=?", (tr['loc_id'],)).fetchone()[0]
        except Exception:
            pass
        # blob hashes for comparing beatgrid/key
        for k in ('beats', 'keys', 'wavesummaryhex', 'coverart_digest'):
            v = libd.get(k)
            full[k + '_hash'] = (hashlib.sha1(v).hexdigest() if isinstance(v, (bytes, bytearray)) else '')
        return full

    def delete_track_rows(self, con_rw, loc_id):
        return delete_track_rows(con_rw, loc_id)

    def keepalive(self):
        pass


class MixxxLibrary(MixxxDB):
    """The Mixxx library as seen by the standardizer (see core.library)."""

    name = 'Mixxx'
    _next_check = 0.0

    def check_ready(self):
        if is_mixxx_running() is not False:
            raise SystemExit(tr('Mixxx is running. Close Mixxx and repeat the standardization.'))

    def artists(self):
        try:
            return [r[0] for r in self.con.execute('SELECT artist FROM library WHERE artist IS NOT NULL')]
        except Exception:
            return []

    def has_missing_track(self, name):
        name = name.lower()
        return any(path_basename(r['location']).lower() == name and not os.path.isfile(from_db_path(r['location']))
                   for r in self.load_locations().values())

    def check_still_ready(self):
        """Notice Mixxx started in the middle of a run (checked at most twice a minute)."""
        if time.monotonic() < self._next_check:
            return
        self._next_check = time.monotonic() + 30
        if is_mixxx_running() is True:
            raise RunInterrupted(tr('Mixxx was started during the run, so the run was stopped. Close Mixxx and '
                                    'continue the run; then use “Check and heal” to repair the library.'))


def delete_track_rows(con_rw, loc_id):
    """Delete a track and its related rows (for a merge). Returns a summary of what was deleted."""
    info = {'loc_id': loc_id, 'lib_id': None, 'cues': 0, 'playlists': 0, 'crates': 0, 'analysis': 0,
            'library': 0, 'location': 0}
    con_rw.row_factory = sqlite3.Row
    libs = [r[0] for r in con_rw.execute("SELECT id FROM library WHERE location=?", (loc_id,))]
    for lib_id in libs:
        info['lib_id'] = lib_id
        cur = con_rw.execute("DELETE FROM cues WHERE track_id=?", (lib_id,))
        info['cues'] += cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0
        cur = con_rw.execute("DELETE FROM PlaylistTracks WHERE track_id=?", (lib_id,))
        info['playlists'] += cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0
        cur = con_rw.execute("DELETE FROM crate_tracks WHERE track_id=?", (lib_id,))
        info['crates'] += cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0
        cur = con_rw.execute("DELETE FROM library WHERE id=?", (lib_id,))
        info['library'] += cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0
    cur = con_rw.execute("DELETE FROM track_analysis WHERE track_id=?", (loc_id,))
    info['analysis'] = cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0
    cur = con_rw.execute("DELETE FROM track_locations WHERE id=?", (loc_id,))
    info['location'] = cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0
    return info


def sqlite_backup(src_db, dst_path):
    """Copy the database through the SQLite backup API (also correct with WAL)."""
    os.makedirs(os.path.dirname(os.path.abspath(dst_path)), exist_ok=True)
    src = sqlite3.connect(os.path.abspath(src_db))
    try:
        dst = sqlite3.connect(os.path.abspath(dst_path))
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()


