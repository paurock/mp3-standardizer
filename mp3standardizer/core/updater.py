#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Ядро обновления базы Mixxx по журналу стандартизации.

Чистый Python (стандартная библиотека + sqlite3), без Tkinter:
  * build_plan(db_path, log_path, scan_library) — предпросмотр изменений;
  * apply_plan(plan, ...) — безопасное применение с бэкапом SQLite и отчётом;
  * format_plan / format_apply_result / plan_counts — текстовые отчёты.

Окно — в mp3standardizer.ui.updater_app, командная строка — mp3standardizer.cli.
"""
import os
import re
import sqlite3
import time

from . import mixxx as mx

# Поля library, которые обновляются из тегов нового файла (только если тег не пустой).
ALLOWED_META = ('artist', 'title', 'album', 'year', 'genre', 'album_artist', 'composer', 'grouping')

# Метаданные, изменение которых после предпросмотра должно отменять удаление.
DELETE_SNAPSHOT_FIELDS = (*ALLOWED_META, 'tracknumber')


# --------------------------------------------------------------------------- загрузка данных


def load_db_tracks(con):
    rows = con.execute("""
        SELECT t.id AS loc_id, t.location, t.filename, t.directory, t.filesize,
               t.fs_deleted, t.needs_verification,
               l.id AS lib_id, l.artist, l.title, l.album, l.year, l.genre, l.tracknumber,
               l.comment, l.bpm, l.key AS key, l.key_id, l.rating, l.color, l.grouping,
               l.composer, l.album_artist, l.timesplayed, l.last_played_at, l.datetime_added,
               l.duration, l.bitrate, l.samplerate, l.replaygain, l.coverart_hash,
               l.beats_version, l.coverart_source, l.coverart_type
        FROM track_locations t
        LEFT JOIN library l ON l.location = t.id
        ORDER BY t.id
    """).fetchall()
    out = []
    seen = set()
    for r in rows:
        d = dict(r)
        if d['loc_id'] in seen:
            continue
        seen.add(d['loc_id'])
        out.append(d)
    return out


def track_counts(con, tr):
    lib_id = tr.get('lib_id')
    loc_id = tr.get('loc_id')
    counts = {'cues': 0, 'playlists': 0, 'crates': 0, 'analysis': 0}
    if lib_id is not None:
        counts['cues'] = con.execute("SELECT COUNT(*) FROM cues WHERE track_id=?", (lib_id,)).fetchone()[0]
        counts['playlists'] = con.execute("SELECT COUNT(*) FROM PlaylistTracks WHERE track_id=?", (lib_id,)).fetchone()[0]
        counts['crates'] = con.execute("SELECT COUNT(*) FROM crate_tracks WHERE track_id=?", (lib_id,)).fetchone()[0]
    counts['analysis'] = con.execute("SELECT COUNT(*) FROM track_analysis WHERE track_id=?", (loc_id,)).fetchone()[0]
    return counts


def is_fresh_mixxx_duplicate(con, tr):
    """True, если запись похожа на только что импортированный Mixxx дубликат без данных пользователя.

    Возвращает (bool, причина_отказа). Проверяем метки, плейлисты, крейты, анализ,
    рейтинг, историю, комментарий, цвет, BPM, тональность, beatgrid и т.п.
    """
    if tr.get('lib_id') is None:
        return False, 'нет строки library'
    counts = track_counts(con, tr)
    if any(counts.get(k) for k in ('cues', 'playlists', 'crates', 'analysis')):
        return False, 'есть метки/плейлисты/крейты/анализ'
    row = con.execute(
        "SELECT rating, timesplayed, played, comment, color, bpm, key, beats, last_played_at, mixxx_deleted "
        "FROM library WHERE id=?", (tr['lib_id'],)).fetchone()
    if not row:
        return False, 'нет строки library'
    d = dict(row)
    reasons = []
    if d.get('rating') or 0:
        reasons.append('рейтинг')
    if (d.get('timesplayed') or 0) or (d.get('played') or 0):
        reasons.append('прослушивания')
    if (d.get('comment') or '').strip():
        reasons.append('комментарий')
    if d.get('color') not in (None, 0):
        reasons.append('цвет')
    if d.get('bpm') or 0:
        reasons.append('BPM')
    if (d.get('key') or '').strip():
        reasons.append('тональность')
    if d.get('beats'):
        reasons.append('beatgrid')
    if d.get('last_played_at'):
        reasons.append('последнее прослушивание')
    if d.get('mixxx_deleted'):
        reasons.append('помечен удалённым')
    return (not reasons), ', '.join(reasons)


def can_delete_track_now(con, item):
    """Повторно проверить право удаления внутри write-транзакции.

    План может устареть после предпросмотра: Mixxx или пользователь могли
    добавить метки, анализ или другие данные. При любой неоднозначности
    удаление запрещается.
    """
    loc_id = item.get('loc_id')
    if loc_id is None:
        return False, 'нет loc.id'

    location = con.execute(
        "SELECT location FROM track_locations WHERE id=?", (loc_id,)
    ).fetchone()
    if not location:
        return False, 'запись track_locations уже отсутствует'
    if mx.norm_key(location['location']) != mx.norm_key(item.get('old_path')):
        return False, 'путь записи изменился после предпросмотра'

    libraries = con.execute(
        "SELECT id FROM library WHERE location=? ORDER BY id", (loc_id,)
    ).fetchall()
    if len(libraries) != 1:
        return False, f'ожидалась одна строка library, найдено: {len(libraries)}'

    current = {'loc_id': loc_id, 'lib_id': libraries[0]['id']}
    snapshot = item.get('metadata_snapshot') or {}
    if snapshot:
        columns = ', '.join(DELETE_SNAPSHOT_FIELDS)
        row = con.execute(
            f"SELECT {columns} FROM library WHERE id=?", (current['lib_id'],)
        ).fetchone()
        if not row:
            return False, 'строка library исчезла после предпросмотра'
        changed = [field for field in DELETE_SNAPSHOT_FIELDS
                   if row[field] != snapshot.get(field)]
        if changed:
            return False, 'метаданные изменились после предпросмотра: ' + ', '.join(changed)

    fresh, reason = is_fresh_mixxx_duplicate(con, current)
    return (True, '') if fresh else (False, reason or 'обнаружены пользовательские данные')


def load_log_entries(log_path):
    raw = mx.load_jsonl(log_path)
    renames, merges = [], []
    for i, e in enumerate(raw):
        e = dict(e)
        e['_idx'] = i
        action = e.get('action')
        if action == 'rename':
            if e.get('status') in ('updated', 'check') and e.get('old_path') and e.get('new_path'):
                renames.append(e)
        elif action == 'merged_away':
            if e.get('status') == 'merged' and e.get('old_path'):
                merges.append(e)
    return renames, merges


def compute_meta_updates(info, tr):
    vals = {
        'artist': (info.get('artist') or '').strip(),
        'title': (info.get('title') or '').strip(),
        'album': (info.get('album') or '').strip(),
        'year': (info.get('year') or '').strip() if re.match(r'^\d{4}$', (info.get('year') or '').strip()) else '',
        'genre': (info.get('genre') or '').strip(),
        'album_artist': (mx.extra_text(info, 'TPE2') or '').strip(),
        'composer': (mx.extra_text(info, 'TCOM') or '').strip(),
        'grouping': (mx.extra_text(info, 'TIT1') or '').strip(),
    }
    updates = {}
    changes = []
    for field in ALLOWED_META:
        val = vals.get(field, '')
        if not val:
            continue
        old = tr.get(field)
        old_s = '' if old is None else str(old)
        if old_s != val:
            updates[field] = val
            changes.append((field, old_s, val))
    return updates, changes


# --------------------------------------------------------------------------- планирование


def build_plan(db_path=None, log_path=None, scan_library=True):
    db_path = os.path.abspath(db_path or mx.default_mixxx_db())
    log_path = os.path.abspath(log_path or mx.default_rename_log())
    db = mx.MixxxDB(db_path)
    if db.error:
        raise RuntimeError(db.error)
    try:
        con = db.con
        tracks = load_db_tracks(con)
        loc_by_key = {mx.norm_key(t['location']): t for t in tracks if t.get('location')}
        roots = db.roots()
        renames, merges = load_log_entries(log_path)

        # ---- индекс журнала ----
        by_old_key = {}
        by_old_base = {}
        for e in renames:
            by_old_key.setdefault(mx.norm_key(e['old_path']), []).append(e)
            ob = (e.get('old_basename') or mx.path_basename(e['old_path'])).lower()
            by_old_base.setdefault(ob, []).append(e)
        for lst in by_old_base.values():
            lst.sort(key=lambda x: x['_idx'], reverse=True)

        # ---- удаления после слияния ----
        items = []
        deleted_loc_ids = set()
        for e in merges:
            tr = loc_by_key.get(mx.norm_key(e['old_path']))
            if tr:
                if tr['loc_id'] in deleted_loc_ids:
                    continue
                deleted_loc_ids.add(tr['loc_id'])
                counts = track_counts(con, tr)
                fresh, why = is_fresh_mixxx_duplicate(con, tr)
                if not fresh:
                    items.append({
                        'status': 'conflict_merge_has_user_data', 'loc_id': tr['loc_id'], 'lib_id': tr.get('lib_id'),
                        'old_path': tr['location'], 'merged_into': e.get('merged_into', ''),
                        'metadata_snapshot': {field: tr.get(field) for field in DELETE_SNAPSHOT_FIELDS},
                        'title': tr.get('title') or '', 'artist': tr.get('artist') or '',
                        'counts': counts, 'entry': e, 'details': [
                            f"запись содержит пользовательские данные: {why}",
                            f"старые метки/плейлисты/крейты/анализ: {counts['cues']}, {counts['playlists']}, "
                            f"{counts['crates']}, {counts['analysis']}",
                        ],
                    })
                else:
                    items.append({
                        'status': 'delete_merged', 'loc_id': tr['loc_id'], 'lib_id': tr.get('lib_id'),
                        'old_path': tr['location'], 'merged_into': e.get('merged_into', ''),
                        'title': tr.get('title') or '', 'artist': tr.get('artist') or '',
                        'counts': counts, 'entry': e, 'metadata_snapshot': {field: tr.get(field) for field in DELETE_SNAPSHOT_FIELDS},
                        'details': [
                            f"слияние: запись будет удалена; файл оставлен: {e.get('merged_into', '')}",
                            f"будут удалены: метки/хоткью {counts['cues']}, плейлисты {counts['playlists']}, "
                            f"крейты {counts['crates']}, анализ {counts['analysis']}",
                        ],
                    })
            elif e.get('in_library'):
                items.append({
                    'status': 'conflict_merge_not_found', 'loc_id': None, 'lib_id': None,
                    'old_path': e.get('old_path', ''), 'merged_into': e.get('merged_into', ''),
                    'title': '', 'artist': '', 'details': [
                        'запись для слияния не найдена в базе (возможно, путь или корень изменился); '
                        'ничего не удалено'],
                })

        live_locs = {k: v for k, v in loc_by_key.items() if v['loc_id'] not in deleted_loc_ids}

        # ---- кэши чтения файлов ----
        info_cache = {}
        hash_cache = {}

        def get_info(path):
            k = mx.norm_key(path)
            if k not in info_cache:
                try:
                    info_cache[k] = (mx.read_mp3_info(path), '')
                except Exception as ex:
                    info_cache[k] = (None, str(ex))
            return info_cache[k]

        def get_hash_info(path):
            info, err = get_info(path)
            if info is None:
                return None, None, err
            k = mx.norm_key(path)
            if k not in hash_cache:
                hash_cache[k] = mx.audio_md5_info(info)
            return hash_cache[k], info, ''

        # ---- точное сопоставление по пути из журнала (с цепочками) ----
        def follow_chain(e):
            cur = e
            final = cur.get('new_path') or ''
            seen = {cur['_idx']}
            steps = 0
            while True:
                nk = mx.norm_key(final)
                nxts = [x for x in by_old_key.get(nk, []) if x['_idx'] > cur['_idx'] and x['_idx'] not in seen]
                if not nxts:
                    break
                nxt = max(nxts, key=lambda x: x['_idx'])
                final = nxt.get('new_path') or final
                seen.add(nxt['_idx'])
                cur = nxt
                steps += 1
                if steps > 50:
                    break
            return final

        def resolve_exact(db_old_path):
            entries = by_old_key.get(mx.norm_key(db_old_path)) or []
            for e in sorted(entries, key=lambda x: x['_idx'], reverse=True):
                fp = follow_chain(e)
                if fp and os.path.isfile(mx.from_db_path(fp)):
                    return fp, e
            return None

        # ---- дубликаты, которые Mixxx успел импортировать при открытии ----
        # Если Mixxx открыли между стандартизацией и обновлением базы, он видит
        # переименованный файл как новый трек и создаёт для него пустую запись.
        # Если у новой записи нет меток/BPM/рейтинга/истории/анализа, а звук
        # совпадает с журналом, её можно удалить, а старую запись с данными
        # перевести на новый путь (это показывается в предпросмотре).
        auto_candidates = []
        for e in renames:
            old_path = e.get('old_path') or ''
            new_path = e.get('new_path') or ''
            if not old_path or not new_path:
                continue
            old_tr = loc_by_key.get(mx.norm_key(old_path))
            new_tr = loc_by_key.get(mx.norm_key(new_path))
            if not old_tr or not new_tr or old_tr['loc_id'] == new_tr['loc_id']:
                continue
            if old_tr['loc_id'] in deleted_loc_ids or new_tr['loc_id'] in deleted_loc_ids:
                continue
            if not os.path.isfile(mx.from_db_path(new_path)):
                continue
            auto_candidates.append((e, old_tr, new_tr))
        olds_by_new = {}
        news_by_old = {}
        for e, old_tr, new_tr in auto_candidates:
            olds_by_new.setdefault(new_tr['loc_id'], set()).add(old_tr['loc_id'])
            news_by_old.setdefault(old_tr['loc_id'], set()).add(new_tr['loc_id'])
        handled_old = set()
        for e, old_tr, new_tr in sorted(auto_candidates, key=lambda x: x[0]['_idx'], reverse=True):
            if old_tr['loc_id'] in handled_old:
                continue
            if len(olds_by_new[new_tr['loc_id']]) != 1 or len(news_by_old[old_tr['loc_id']]) != 1:
                continue
            h, info, err = get_hash_info(mx.from_db_path(e['new_path']))
            if h is None:
                continue
            if e.get('audio_md5') and e['audio_md5'].lower() != h.lower():
                continue
            fresh, why = is_fresh_mixxx_duplicate(con, new_tr)
            if not fresh:
                continue
            counts = track_counts(con, new_tr)
            deleted_loc_ids.add(new_tr['loc_id'])
            handled_old.add(old_tr['loc_id'])
            items.append({
                'status': 'delete_auto_duplicate',
                'loc_id': new_tr['loc_id'], 'lib_id': new_tr.get('lib_id'),
                'keep_loc_id': old_tr['loc_id'], 'keep_lib_id': old_tr.get('lib_id'),
                'old_path': new_tr['location'], 'new_path': '', 'target_path': e['new_path'],
                'merged_into': e['new_path'], 'audio_md5': h,
                'metadata_snapshot': {field: new_tr.get(field) for field in DELETE_SNAPSHOT_FIELDS},
                'title': new_tr.get('title') or '', 'artist': new_tr.get('artist') or '',
                'counts': counts, 'entry': e, 'auto_duplicate': True,
                'details': [
                    'Mixxx уже импортировал переименованный файл как новый трек — у него нет меток, '
                    'BPM, рейтинга, комментария, истории и анализа (audio_md5 совпадает с журналом)',
                    f"дубликат будет удалён; старая запись loc.id={old_tr['loc_id']} "
                    f"(library.id={old_tr.get('lib_id')}) сохранит метки/BPM/данные и получит путь: {e['new_path']}",
                ],
            })
        live_locs = {k: v for k, v in loc_by_key.items() if v['loc_id'] not in deleted_loc_ids}

        # ---- ленивый индекс файлов библиотеки по размеру (для поиска по всей библиотеке) ----
        files_by_size = None

        def get_files_by_size():
            nonlocal files_by_size
            if files_by_size is not None:
                return files_by_size
            files_by_size = {}
            seen_dirs = set()
            for root in roots:
                root_os = mx.from_db_path(root)
                if not os.path.isdir(root_os):
                    continue
                for dp, dn, fn in os.walk(root_os):
                    dk = mx.norm_key(dp)
                    if dk in seen_dirs:
                        dn[:] = []
                        continue
                    seen_dirs.add(dk)
                    dn[:] = [d for d in dn if d.lower() not in ('$recycle.bin', 'system volume information', '.git')]
                    for f in fn:
                        if not f.lower().endswith('.mp3'):
                            continue
                        p = os.path.join(dp, f)
                        try:
                            sz = os.path.getsize(p)
                        except OSError:
                            continue
                        files_by_size.setdefault(sz, []).append(p)
            return files_by_size

        def conflict(status, tr, old_db, new_path, details, mode=''):
            return {
                'status': status, 'loc_id': tr.get('loc_id'), 'lib_id': tr.get('lib_id'),
                'old_path': old_db, 'new_path': new_path or '',
                'title': tr.get('title') or '', 'artist': tr.get('artist') or '',
                'details': details, 'mode': mode,
            }

        def make_update_or_conflict(tr, cand_os, mode, entry, h, info, warning=''):
            old_db = tr['location']
            new_db = mx.to_db_path(cand_os)
            taken = live_locs.get(mx.norm_key(new_db))
            if taken and taken['loc_id'] != tr['loc_id']:
                return conflict('conflict_path_taken', tr, old_db, new_db, [
                    f"новый путь уже занят в базе другим треком: library.id={taken.get('lib_id')}, "
                    f"«{taken.get('artist') or ''} — {taken.get('title') or ''}»",
                    'возможно, Mixxx уже импортировал новый файл как отдельный трек; нужно ручное слияние',
                ], mode)
            path_changed = (old_db != new_db)
            meta_updates, meta_changes = compute_meta_updates(info, tr)
            if not path_changed and not meta_updates:
                return None
            old_os = mx.from_db_path(old_db)
            old_exists = os.path.isfile(old_os)
            try:
                size = os.path.getsize(cand_os)
            except OSError:
                size = None
            warnings = []
            if warning:
                warnings.append(warning)
            if old_exists and mx.norm_key(old_os) != mx.norm_key(cand_os):
                warnings.append('старый файл ещё существует в рабочей папке')
            return {
                'status': 'update' if path_changed else 'metadata', 'mode': mode,
                'loc_id': tr['loc_id'], 'lib_id': tr.get('lib_id'),
                'old_path': old_db, 'new_path': new_db,
                'old_path_os': old_os, 'new_path_os': cand_os, 'filesize': size,
                'title': tr.get('title') or '', 'artist': tr.get('artist') or '',
                'meta_updates': meta_updates, 'meta_changes': meta_changes,
                'audio_md5': h, 'old_exists': old_exists, 'warnings': warnings,
                'entry': {k: entry.get(k) for k in ('old_path', 'new_path', 'old_basename', 'new_basename',
                                                   'audio_md5', 'old_size', 'new_size', 'status', 'ts')},
                'details': [],
            }

        def find_scan_candidates(entries, old_key):
            """Поиск по всей библиотеке: файлы, чей audio_md5 совпал с записью журнала."""
            matches = []
            seen = set()
            by_size = get_files_by_size()
            for e in entries:
                ns = e.get('new_size')
                if ns is None:
                    continue
                try:
                    ns = int(ns)
                except Exception:
                    continue
                for p in by_size.get(ns, []):
                    pk = mx.norm_key(p)
                    if pk == old_key or pk in seen:
                        continue
                    h, info, err = get_hash_info(p)
                    if h is None:
                        continue
                    if e.get('audio_md5') and e['audio_md5'].lower() != h.lower():
                        continue
                    seen.add(pk)
                    matches.append((p, e, h, info, err))
            return matches

        # ---- проход по трекам: сначала точные совпадения, затем перенос/поиск ----
        claimed_targets = {}

        def claim_item(it):
            if it and it.get('status') in ('update', 'metadata'):
                claimed_targets.setdefault(mx.norm_key(it['new_path']), it['loc_id'])

        def split_claimed(cands, loc_id):
            un, cl = [], []
            for c in cands:
                owner = claimed_targets.get(mx.norm_key(c[0]))
                if owner is not None and owner != loc_id:
                    cl.append((c, owner))
                else:
                    un.append(c)
            return un, cl

        def add_conflict_claimed(tr, old_db, cl, mode):
            parts = []
            for c, owner in cl:
                parts.append(f"{c[0]}: уже сопоставлен с другим треком базы loc.id={owner}")
            items.append(conflict('conflict_path_claimed', tr, old_db, '', parts, mode))

        pending = []
        for tr in tracks:
            if tr['loc_id'] in deleted_loc_ids:
                continue
            old_db = tr['location']
            old_os = mx.from_db_path(old_db)
            old_exists = os.path.isfile(old_os)
            exact = resolve_exact(old_db)
            if not exact:
                pending.append(tr)
                continue
            exact_path, entry = exact
            cand_os = mx.from_db_path(exact_path)
            h, info, err = get_hash_info(cand_os)
            if h is None:
                items.append(conflict('conflict_read_error', tr, old_db, mx.to_db_path(cand_os),
                                      [f'не удалось прочитать новый файл: {err}'], 'exact'))
                continue
            warning = ''
            if entry.get('audio_md5') and entry['audio_md5'].lower() != h.lower():
                warning = 'audio_md5 файла не совпал с журналом (файл изменён после стандартизации)'
            new_db_exact = mx.to_db_path(cand_os)
            if old_db == new_db_exact:
                mode = 'metadata_only'
            elif mx.norm_key(old_db) == mx.norm_key(cand_os):
                mode = 'case_only'
            else:
                mode = 'exact'
            res = make_update_or_conflict(tr, cand_os, mode, entry, h, info, warning)
            if res:
                items.append(res)
                claim_item(res)

        for tr in pending:
            old_db = tr['location']
            old_os = mx.from_db_path(old_db)
            old_exists = os.path.isfile(old_os)
            old_key = mx.norm_key(old_db)
            entries = by_old_base.get(mx.path_basename(old_db).lower()) or []

            # ---- перенос из временной папки: та же папка из базы + новое имя + audio_md5 ----
            candidates = []
            mismatch_details = []
            seen_cand = set()
            for e in entries:
                new_base = e.get('new_basename') or mx.path_basename(e.get('new_path') or '')
                if not new_base:
                    continue
                cand_os = os.path.join(os.path.dirname(old_os), new_base)
                ck = mx.norm_key(cand_os)
                if ck == old_key or ck in seen_cand:
                    continue
                if not os.path.isfile(cand_os):
                    continue
                seen_cand.add(ck)
                h, info, err = get_hash_info(cand_os)
                if h is None:
                    mismatch_details.append(f"{cand_os}: не читается ({err})")
                    continue
                if e.get('audio_md5') and e['audio_md5'].lower() != h.lower():
                    mismatch_details.append(
                        f"{cand_os}: audio_md5 не совпал (журнал {e['audio_md5'][:8]}…, файл {h[:8]}…); "
                        f"файл с таким именем есть, но это другой звук")
                    continue
                candidates.append((cand_os, e, h, info))

            un, cl = split_claimed(candidates, tr['loc_id'])
            if len(un) == 1:
                cand_os, e, h, info = un[0]
                res = make_update_or_conflict(tr, cand_os, 'same_dir', e, h, info)
                if res:
                    items.append(res)
                    claim_item(res)
                continue
            if len(un) > 1:
                items.append(conflict('conflict_ambiguous', tr, old_db, '', [
                    'найдено несколько подходящих файлов-кандидатов:',
                ] + [f'  {c[0]} (журнал: {c[1].get("old_path")})' for c in un], 'same_dir'))
                continue

            # ---- запасной поиск по всей библиотеке ----
            scan_un, scan_cl = [], []
            if scan_library and entries:
                scan_matches = find_scan_candidates(entries, old_key)
                uniq = {}
                for p, e, h, info, err in scan_matches:
                    uniq.setdefault(mx.norm_key(p), (p, e, h, info, err))
                scan_matches = list(uniq.values())
                scan_un, scan_cl = split_claimed(scan_matches, tr['loc_id'])
                if len(scan_un) == 1:
                    cand_os, e, h, info, err = scan_un[0]
                    res = make_update_or_conflict(tr, cand_os, 'other_dir', e, h, info)
                    if res:
                        items.append(res)
                        claim_item(res)
                    continue
                if len(scan_un) > 1:
                    items.append(conflict('conflict_ambiguous', tr, old_db, '', [
                        'по audio_md5 найдено несколько файлов в библиотеке:',
                    ] + [f'  {m[0]}' for m in scan_un], 'other_dir'))
                    continue

            if cl or scan_cl:
                add_conflict_claimed(tr, old_db, scan_cl or cl, 'other_dir' if scan_cl else 'same_dir')
                continue

            if mismatch_details:
                items.append(conflict('conflict_hash', tr, old_db, '', [
                    'в папке из базы есть файл с ожидаемым именем, но проверка не прошла:',
                ] + ['  ' + x for x in mismatch_details], 'same_dir'))
                continue

            # ---- не найдено (только если это действительно похоже на наш трек) ----
            if entries and (not old_exists or any(mx.norm_key(e['old_path']) == old_key for e in entries)):
                details = []
                old_dir_os = os.path.dirname(old_os)
                for e in entries[:5]:
                    nb = e.get('new_basename') or mx.path_basename(e.get('new_path') or '')
                    exp = os.path.join(old_dir_os, nb)
                    lp = e.get('new_path') or ''
                    details.append(f"журнал: {e.get('old_path')} -> {lp}")
                    details.append(f"  в рабочей папке ожидался: {exp} — {'есть' if os.path.isfile(exp) else 'нет'}")
                    if lp and not os.path.isfile(mx.from_db_path(lp)):
                        details.append('  (файла по пути из журнала уже нет — возможно, он ещё не скопирован в рабочую папку)')
                items.append(conflict('not_found', tr, old_db, '', details, 'same_dir'))

        # ---- два трека в один новый путь ----
        groups = {}
        for it in items:
            if it.get('status') in ('update', 'metadata'):
                groups.setdefault(mx.norm_key(it['new_path']), []).append(it)
        for k, lst in groups.items():
            if len(lst) > 1:
                for it in lst:
                    it['status'] = 'conflict_duplicate_target'
                    it['details'] = ['несколько треков базы претендуют на один новый путь: ' +
                                     '; '.join(f"id={x['loc_id']} ({x['old_path']})" for x in lst)]

        # порядок: удаления, обновления, конфликты, не найдено
        order = {'delete_merged': 0, 'delete_auto_duplicate': 0, 'update': 1, 'metadata': 2, 'not_found': 5}
        items.sort(key=lambda x: order.get(x.get('status'), 3))

        return {'db_path': db_path, 'log_path': log_path, 'items': items,
                'renames_count': len(renames), 'merges_count': len(merges),
                'roots': roots}
    finally:
        db.close()


# --------------------------------------------------------------------------- отчёт


STATUS_LABEL = {
    'delete_merged': 'УДАЛИТЬ ЗАПИСЬ (СЛИЯНИЕ)',
    'delete_auto_duplicate': 'УДАЛИТЬ ДУБЛИКАТ, СОЗДАННЫЙ MIXXX',
    'update': 'ОБНОВИТЬ ПУТЬ',
    'metadata': 'ОБНОВИТЬ МЕТАДАННЫЕ',
    'conflict_path_taken': 'КОНФЛИКТ: путь занят в базе',
    'conflict_hash': 'КОНФЛИКТ: файл не совпал по звуку',
    'conflict_ambiguous': 'КОНФЛИКТ: несколько кандидатов',
    'conflict_duplicate_target': 'КОНФЛИКТ: два трека в один путь',
    'conflict_path_claimed': 'КОНФЛИКТ: файл уже сопоставлен с другим треком',
    'conflict_read_error': 'ОШИБКА ЧТЕНИЯ НОВОГО ФАЙЛА',
    'conflict_merge_not_found': 'КОНФЛИКТ: запись для слияния не найдена',
    'conflict_merge_has_user_data': 'КОНФЛИКТ: запись содержит пользовательские данные (не удалить)',
    'not_found': 'НЕ НАЙДЕНО',
}

MODE_LABEL = {
    'exact': 'точный путь из журнала',
    'metadata_only': 'имя не менялось',
    'case_only': 'смена регистра имени',
    'same_dir': 'та же папка + audio_md5',
    'other_dir': 'поиск по библиотеке + audio_md5',
}


def format_item(it, with_details=True):
    st = it.get('status', '')
    label = STATUS_LABEL.get(st, st)
    title = ''
    if it.get('artist') or it.get('title'):
        title = f" — {it.get('artist') or ''} — {it.get('title') or ''}".rstrip(' —')
    lines = []
    if st == 'delete_merged':
        c = it.get('counts') or {}
        lines.append(f"[{label}] library.id={it.get('lib_id')} loc.id={it.get('loc_id')}{title}")
        lines.append(f"    удалить запись и освободить путь: {it.get('old_path')}")
        lines.append(f"    файл-победитель остаётся здесь: {it.get('merged_into')}")
        lines.append(f"    метки: {c.get('cues', 0)}, плейлисты: {c.get('playlists', 0)}, "
                     f"крейты: {c.get('crates', 0)}, анализ: {c.get('analysis', 0)}")
    elif st == 'delete_auto_duplicate':
        c = it.get('counts') or {}
        lines.append(f"[{label}] library.id={it.get('lib_id')} loc.id={it.get('loc_id')}{title}")
        lines.append(f"    удалить пустой дубликат и освободить путь: {it.get('old_path')}")
        lines.append(f"    путь перейдёт к старой записи loc.id={it.get('keep_loc_id')} "
                     f"(library.id={it.get('keep_lib_id')}): {it.get('target_path')}")
        lines.append(f"    у дубликата: метки {c.get('cues', 0)}, плейлисты {c.get('playlists', 0)}, "
                     f"крейты {c.get('crates', 0)}, анализ {c.get('analysis', 0)}")
    elif st in ('update', 'metadata'):
        lines.append(f"[{label}: {MODE_LABEL.get(it.get('mode'), it.get('mode'))}] loc.id={it.get('loc_id')}{title}")
        if it.get('old_path') != it.get('new_path'):
            lines.append(f"    было:  {it.get('old_path')}")
            lines.append(f"    стало: {it.get('new_path')}")
        else:
            lines.append(f"    путь:  {it.get('old_path')}")
        if it.get('filesize') is not None:
            lines.append(f"    размер: {it.get('filesize')} байт")
        for ch in it.get('meta_changes') or []:
            lines.append(f"    {ch[0]}: {ch[1]!r} -> {ch[2]!r}")
        for w in it.get('warnings') or []:
            lines.append(f"    ! {w}")
    else:
        lines.append(f"[{label}] loc.id={it.get('loc_id')}{title}")
        if it.get('old_path'):
            lines.append(f"    старый путь: {it.get('old_path')}")
        if it.get('new_path'):
            lines.append(f"    новый путь:  {it.get('new_path')}")
    if with_details:
        for d in it.get('details') or []:
            lines.append(f"    {d}")
    return lines


def format_plan(plan, with_details=True):
    items = plan.get('items') or []
    lines = []
    lines.append(f"База Mixxx:  {plan.get('db_path')}")
    lines.append(f"Журнал:      {plan.get('log_path')}")
    lines.append(f"Записей в журнале: переименований {plan.get('renames_count', 0)}, слияний {plan.get('merges_count', 0)}")
    lines.append('')
    if not items:
        lines.append('Изменений и конфликтов нет.')
        return '\n'.join(lines)
    cur_group = None
    for it in items:
        st = it.get('status')
        grp = 'conflict' if str(st).startswith('conflict') else ('not_found' if st == 'not_found' else
                                                                   ('change' if st in ('update', 'metadata', 'delete_merged',
                                                                                       'delete_auto_duplicate') else 'other'))
        if grp != cur_group:
            cur_group = grp
            lines.append('=== ' + {'change': 'ИЗМЕНЕНИЯ', 'conflict': 'КОНФЛИКТЫ',
                                   'not_found': 'НЕ НАЙДЕНО', 'other': 'ПРОЧЕЕ'}.get(grp, grp) + ' ===')
        lines.extend(format_item(it, with_details=with_details))
        lines.append('')
    counts = plan_counts(plan)
    lines.append('—' * 40)
    lines.append(f"К обновлению путей: {counts['update']}; только метаданные: {counts['metadata']}; "
                 f"удалить записей (слияние): {counts['delete_merged']}; "
                 f"удалить дубликатов Mixxx: {counts['delete_auto_duplicate']}; "
                 f"конфликтов: {counts['conflicts']}; не найдено: {counts['not_found']}")
    return '\n'.join(lines)


def plan_counts(plan):
    c = {'update': 0, 'metadata': 0, 'delete_merged': 0, 'delete_auto_duplicate': 0,
         'conflicts': 0, 'not_found': 0}
    for it in plan.get('items') or []:
        st = it.get('status', '')
        if st in ('update', 'metadata', 'delete_merged', 'delete_auto_duplicate'):
            c[st] += 1
        elif st == 'not_found':
            c['not_found'] += 1
        elif str(st).startswith('conflict'):
            c['conflicts'] += 1
    return c


# --------------------------------------------------------------------------- применение


def backup_path_for(backup_dir, ts=None):
    """Путь для бэкапа базы: mixxxdb_<дата>_<время>.sqlite (не перезаписывает существующий)."""
    backup_dir = os.path.abspath(backup_dir or mx.default_db_backup_dir())
    ts = ts or time.strftime('%Y%m%d_%H%M%S')
    base = os.path.join(backup_dir, f'mixxxdb_{ts}')
    cand = base + '.sqlite'
    k = 2
    while os.path.exists(cand):
        cand = f'{base}_{k}.sqlite'
        k += 1
    return cand, ts


def apply_plan(plan, move_old=False, backup_dir=None, old_dupes_dir=None, log=None, ts=None):
    if log is None:
        log = print
    c = plan_counts(plan)
    if c['update'] + c['metadata'] + c['delete_merged'] + c['delete_auto_duplicate'] == 0:
        return {'applied': 0, 'metadata_only': 0, 'deleted': 0, 'moved_old': [], 'warnings': [],
                'backup': '', 'report': '', 'integrity': 'не требовалось'}
    if mx.is_mixxx_running() is not False:
        raise RuntimeError('Mixxx запущен (или состояние не определено). Закройте Mixxx и повторите обновление базы.')

    db_path = plan['db_path']
    backup_dir = os.path.abspath(backup_dir or mx.default_db_backup_dir())
    old_dupes_dir = os.path.abspath(old_dupes_dir or mx.default_old_dupes_dir())
    os.makedirs(backup_dir, exist_ok=True)
    backup_file, actual_ts = backup_path_for(backup_dir, ts)
    report_stamp = os.path.splitext(os.path.basename(backup_file))[0]
    if report_stamp.startswith('mixxxdb_'):
        report_stamp = report_stamp[len('mixxxdb_'):]
    mx.sqlite_backup(db_path, backup_file)
    log(f'Бэкап базы: {backup_file}')

    deletions = [it for it in plan['items']
                 if it.get('status') in ('delete_merged', 'delete_auto_duplicate')]
    updates = [it for it in plan['items'] if it.get('status') in ('update', 'metadata')]
    result = {'applied': 0, 'metadata_only': 0, 'deleted': 0, 'moved_old': [], 'warnings': [],
              'backup': backup_file, 'report': '', 'integrity': ''}

    con = sqlite3.connect(db_path, timeout=30)
    try:
        con.row_factory = sqlite3.Row
        con.execute('PRAGMA foreign_keys=OFF')
        con.execute('BEGIN IMMEDIATE')

        # ---- удаление треков, проигравших при слиянии ----
        for it in deletions:
            cur = con.execute("SELECT id, location FROM track_locations WHERE id=?", (it['loc_id'],)).fetchone()
            if not cur:
                result['warnings'].append(f"удаление: запись loc.id={it['loc_id']} уже отсутствует")
                continue
            # Revalidate all user data under BEGIN IMMEDIATE. Never trust the
            # preview snapshot for destructive operations.
            safe_to_delete, reason = can_delete_track_now(con, it)
            if not safe_to_delete:
                result['warnings'].append(
                    f"пропуск id={it['loc_id']}: удаление отменено — {reason}"
                )
                continue
            info = mx.delete_track_rows(con, it['loc_id'])
            result['deleted'] += 1
            log(f"[УДАЛЕНО] loc.id={it['loc_id']} ({it.get('artist', '')} — {it.get('title', '')}); "
                f"метки={info['cues']}, плейлисты={info['playlists']}, крейты={info['crates']}")

        # ---- проверка и обновление путей/метаданных ----
        cur_locs = {}
        for r in con.execute("SELECT id, location FROM track_locations"):
            cur_locs[mx.norm_key(r['location'])] = r['id']

        applied_items = []
        for it in updates:
            new_os = it['new_path_os']
            if not os.path.isfile(new_os):
                result['warnings'].append(f"пропуск id={it['loc_id']}: нового файла нет на месте: {new_os}")
                continue
            row = con.execute("SELECT id, location FROM track_locations WHERE id=?", (it['loc_id'],)).fetchone()
            if not row:
                result['warnings'].append(f"пропуск id={it['loc_id']}: строка track_locations уже отсутствует")
                continue
            new_db = it['new_path']
            new_key = mx.norm_key(new_db)
            old_key = mx.norm_key(it['old_path'])
            taken_id = cur_locs.get(new_key)
            if taken_id is not None and taken_id != it['loc_id']:
                result['warnings'].append(f"пропуск id={it['loc_id']}: новый путь уже занят id={taken_id}: {new_db}")
                continue
            filesize = it.get('filesize')
            if filesize is None:
                try:
                    filesize = os.path.getsize(new_os)
                except OSError:
                    filesize = None
            con.execute("""UPDATE track_locations
                           SET location=?, filename=?, directory=?, filesize=?,
                               fs_deleted=0, needs_verification=0
                           WHERE id=?""",
                        (new_db, os.path.basename(new_os), mx.path_dirname(new_db), filesize, it['loc_id']))
            meta = it.get('meta_updates') or {}
            if meta and it.get('lib_id') is not None:
                fields = [f for f in ALLOWED_META if f in meta]
                if fields:
                    sets = ', '.join(f'"{f}"=?' for f in fields)
                    vals = [meta[f] for f in fields] + [it['lib_id']]
                    con.execute(f"UPDATE library SET {sets} WHERE id=?", vals)
            if it['old_path'] != new_db:
                if cur_locs.get(old_key) == it['loc_id']:
                    cur_locs.pop(old_key, None)
                cur_locs[new_key] = it['loc_id']
            applied_items.append(it)
            if it.get('status') == 'update':
                result['applied'] += 1
            else:
                result['metadata_only'] += 1
            log(f"[ОБНОВЛЕНО] id={it['loc_id']}: {it['old_path']} -> {new_db}"
                + (f" | метаданные: {', '.join(meta.keys())}" if meta else ''))

        con.commit()
        try:
            ic = con.execute('PRAGMA integrity_check').fetchone()
            result['integrity'] = ic[0] if ic else 'нет ответа'
        except Exception as ex:
            result['integrity'] = f'ошибка проверки: {ex}'
    except Exception:
        try:
            con.rollback()
        except Exception:
            pass
        raise
    finally:
        con.close()

    if result['integrity'] not in ('ok', 'не требовалось'):
        result['warnings'].append(f"PRAGMA integrity_check: {result['integrity']}")

    # ---- перемещение старых дубликатов (после успешного коммита) ----
    if move_old and applied_items:
        # актуальные ссылки в базе
        try:
            check_con = sqlite3.connect(db_path)
            refs = {mx.norm_key(r[0]) for r in check_con.execute("SELECT location FROM track_locations")}
            check_con.close()
        except Exception as ex:
            refs = set()
            result['warnings'].append(f'не удалось перечитать ссылки базы для перемещения старых файлов: {ex}')
        for it in applied_items:
            old_os = it['old_path_os']
            new_os = it['new_path_os']
            old_key = mx.norm_key(old_os)
            if old_key == mx.norm_key(new_os):
                continue
            if not os.path.isfile(old_os):
                continue
            if old_key in refs:
                result['warnings'].append(f"старый файл не перемещён — на него ещё ссылается база: {old_os}")
                continue
            try:
                h_old, _ = mx.audio_md5_file(old_os)
                h_new, _ = mx.audio_md5_file(new_os)
            except Exception as ex:
                result['warnings'].append(f"старый файл не перемещён — не удалось проверить звук: {old_os}: {ex}")
                continue
            if h_old.lower() != h_new.lower():
                result['warnings'].append(f"старый файл не перемещён — звук отличается от нового: {old_os}")
                continue
            try:
                dst = mx.move_file_to_folder(old_os, old_dupes_dir)
                result['moved_old'].append((old_os, dst))
                log(f"[ПЕРЕНЕСЁН СТАРЫЙ ФАЙЛ] {old_os} -> {dst}")
            except Exception as ex:
                result['warnings'].append(f"не удалось перенести старый файл {old_os}: {ex}")

    # ---- отчёт в папку бэкапа ----
    try:
        report_path = os.path.join(backup_dir, f'update_report_{report_stamp}.txt')
        lines = [f'Обновление путей Mixxx — {time.strftime("%d.%m.%Y %H:%M:%S")}',
                 f'База: {db_path}', f'Журнал: {plan.get("log_path")}', f'Бэкап базы: {backup_file}',
                 f'Обновлено путей: {result["applied"]}; только метаданные: {result["metadata_only"]}; '
                 f'удалено записей (слияние/дубликаты Mixxx): {result["deleted"]}; '
                 f'integrity_check: {result["integrity"]}', '']
        if result['moved_old']:
            lines.append('=== ПЕРЕНЕСЁННЫЕ СТАРЫЕ ФАЙЛЫ ===')
            for a, b in result['moved_old']:
                lines.append(f'{a} -> {b}')
            lines.append('')
        if result['warnings']:
            lines.append('=== ПРЕДУПРЕЖДЕНИЯ ===')
            lines.extend(result['warnings'])
        with open(report_path, 'w', encoding='utf-8-sig') as f:
            f.write('\n'.join(lines))
        result['report'] = report_path
    except Exception as ex:
        result['warnings'].append(f'не удалось записать отчёт: {ex}')
    return result


def format_apply_result(res):
    lines = []
    lines.append('=== РЕЗУЛЬТАТ ===')
    lines.append(f"Обновлено путей: {res['applied']}")
    lines.append(f"Только метаданные: {res['metadata_only']}")
    lines.append(f"Удалено записей (слияние/дубликаты Mixxx): {res['deleted']}")
    lines.append(f"Integrity check: {res.get('integrity', '')}")
    if res.get('backup'):
        lines.append(f"Бэкап базы: {res['backup']}")
    if res.get('report'):
        lines.append(f"Отчёт: {res['report']}")
    if res.get('moved_old'):
        lines.append('Перенесены старые файлы:')
        for a, b in res['moved_old']:
            lines.append(f'  {a} -> {b}')
    if res.get('warnings'):
        lines.append('Предупреждения:')
        for w in res['warnings']:
            lines.append(f'  {w}')
    return '\n'.join(lines)
