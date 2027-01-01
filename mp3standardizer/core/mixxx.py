# -*- coding: utf-8 -*-
"""Работа с базой Mixxx и журналом переименований (общий модуль ядра).

Содержит:
  * MixxxDB — чтение библиотеки Mixxx (только чтение);
  * delete_track_rows, sqlite_backup, append_jsonl, load_jsonl, unique_dest_path;
  * преобразования путей (to_db_path / from_db_path / norm_key), общие для всех ОС.

Пути по умолчанию, проверка «запущен ли Mixxx» и время добавления файла
живут в mp3standardizer.core.paths и реэкспортируются здесь для удобства.
"""
import hashlib
import json
import ntpath
import os
import posixpath
import shutil
import sqlite3
import urllib.parse

from .. import __version__  # noqa: F401  (совместимость: mx.__version__)
from .paths import (  # noqa: F401  (реэкспорт)
    default_db_backup_dir,
    default_mixxx_db,
    default_old_dupes_dir,
    default_rename_log,
    is_mixxx_running,
)


def norm_key(path):
    """Нормализовать путь для сравнения независимо от ОС, на которой запущен код."""
    if not path:
        return ''
    value = str(path)
    drive, _ = ntpath.splitdrive(value)
    is_windows = bool(drive) or value.startswith('\\\\')
    if is_windows:
        return ntpath.normcase(ntpath.normpath(value)).replace('\\', '/')
    return posixpath.normpath(value)


def to_db_path(path):
    """Путь в формате, в котором его хранит Mixxx: F:/... с прямыми слэшами."""
    p = os.path.abspath(path).replace('\\', '/')
    if len(p) >= 2 and p[1] == ':':
        p = p[0].upper() + p[1:]
    return p


def from_db_path(path):
    """Путь из базы в обычный путь ОС."""
    return os.path.normpath(str(path))


def path_basename(path):
    return os.path.basename(str(path).replace('\\', '/').rstrip('/'))


def path_dirname(path):
    d = os.path.dirname(str(path).replace('\\', '/').rstrip('/'))
    return to_db_path(d) if d else ''


def is_under_root(path, root_key):
    k = norm_key(path)
    r = norm_key(root_key)
    if not r.endswith('/'):
        r += '/'
    return k == r.rstrip('/') or k.startswith(r)


def is_under_any_root(path, roots):
    return any(is_under_root(path, r) for r in roots or [])


def read_mp3_info(path):
    """Ленивый импорт парсера из ядра стандартизации, чтобы не дублировать код ID3/MP3."""
    from . import standardize
    return standardize.read_mp3_info(path)


def audio_md5_info(info):
    return hashlib.md5(info['audio']).hexdigest()


def audio_md5_file(path):
    """MD5 именно аудиоданных (без тегов), тем же способом, что и стандартизатор."""
    info = read_mp3_info(path)
    return audio_md5_info(info), info


def extra_text(info, fid):
    """Текст полезного кадра из info['extras'] (TPE2/TCOM/TIT1 и т.п.)."""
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
    """Чтение библиотеки Mixxx (только чтение)."""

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
            self.error = f'база Mixxx не найдена: {self.path}'

    def close(self):
        try:
            if self.con is not None:
                self.con.close()
        except Exception:
            pass
        self.con = None

    def _ensure_con(self):
        if self.con is None:
            raise RuntimeError(self.error or 'база Mixxx недоступна')

    def roots(self):
        """Корни библиотеки: из directories, иначе из папок track_locations."""
        if self._roots is not None:
            return self._roots
        self._ensure_con()
        roots = []
        try:
            for r in self.con.execute("SELECT directory FROM directories"):
                p = r[0]
                if p:
                    k = norm_key(p)
                    if not k.endswith('/'):
                        k += '/'
                    roots.append(k)
        except Exception:
            pass
        if not roots:
            try:
                for r in self.con.execute("SELECT DISTINCT directory FROM track_locations WHERE directory IS NOT NULL AND directory != ''"):
                    k = norm_key(r[0])
                    # корень диска, например f:/
                    if len(k) >= 2 and k[1] == ':':
                        # используем общий корень диска, чтобы новые папки тоже подходили
                        roots.append(k[:3] if len(k) >= 3 and k[2] == '/' else k + '/')
            except Exception:
                pass
        # уникальные
        seen = set()
        out = []
        for r in roots:
            if r not in seen:
                seen.add(r)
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
        """Строка track_locations + library (если есть) по пути или id локации."""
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
        """Всё, что нужно для сравнения конфликтов и отчётов."""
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
        # хэши blobs для сравнения beatgrid/key
        for k in ('beats', 'keys', 'wavesummaryhex', 'coverart_digest'):
            v = libd.get(k)
            full[k + '_hash'] = (hashlib.sha1(v).hexdigest() if isinstance(v, (bytes, bytearray)) else '')
        return full

    def delete_track_rows(self, con_rw, loc_id):
        return delete_track_rows(con_rw, loc_id)

    def keepalive(self):
        pass


def delete_track_rows(con_rw, loc_id):
    """Удалить трек и связанные строки (для слияния). Возвращает сводку удалённого."""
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
    """Копия базы через SQLite backup API (корректно и при WAL)."""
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


def append_jsonl(path, obj):
    """Атомарно дописать одну JSON-строку и сбросить на диск."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    line = json.dumps(obj, ensure_ascii=False, separators=(',', ':')) + '\n'
    with open(path, 'a', encoding='utf-8', newline='\n') as f:
        f.write(line)
        f.flush()
        try:
            os.fsync(f.fileno())
        except Exception:
            pass


def load_jsonl(path):
    out = []
    if not path or not os.path.isfile(path):
        return out
    with open(path, 'r', encoding='utf-8-sig', errors='replace') as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                o = json.loads(line)
            except Exception:
                continue
            if isinstance(o, dict):
                out.append(o)
    return out


def unique_dest_path(folder, filename):
    """Свободное имя в папке (для перемещения дубликатов/слияний)."""
    os.makedirs(folder, exist_ok=True)
    base, ext = os.path.splitext(filename)
    cand = os.path.join(folder, filename)
    k = 2
    while os.path.exists(cand):
        cand = os.path.join(folder, f'{base} ({k}){ext}')
        k += 1
    return cand


def move_file_to_folder(src, dst_folder):
    """Перенести файл в папку (междисковый перенос — копия+удаление)."""
    dst = unique_dest_path(dst_folder, os.path.basename(src))
    shutil.move(src, dst)
    return dst
