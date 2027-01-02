#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Core of the Mixxx database update from the standardization log.

Pure Python (standard library + sqlite3), no Tkinter:
  * build_plan(db_path, log_path, scan_library) - preview of the changes;
  * apply_plan(plan, ...) - safe update with an SQLite backup and a report;
  * format_plan / format_apply_result / plan_counts - text reports.

The window is in mp3standardizer.ui.updater_app, the command line in mp3standardizer.cli.
"""
import os
import re
import sqlite3
import time

from ..i18n import N_, tr
from . import mixxx as mx
from .standardize import is_user_cue

# `integrity` value of a result when nothing was written to the database.
NOT_REQUIRED = 'not_required'

# library fields updated from the new file's tags (only when the tag is not empty).
ALLOWED_META = ('artist', 'title', 'album', 'year', 'genre', 'album_artist', 'composer', 'grouping')

# Metadata whose change after the preview must cancel a deletion.
DELETE_SNAPSHOT_FIELDS = (*ALLOWED_META, 'tracknumber')


# --------------------------------------------------------------------------- loading data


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


def track_counts(con, track):
    lib_id = track.get('lib_id')
    loc_id = track.get('loc_id')
    counts = {'cues': 0, 'playlists': 0, 'crates': 0, 'analysis': 0}
    if lib_id is not None:
        counts['cues'] = con.execute("SELECT COUNT(*) FROM cues WHERE track_id=?", (lib_id,)).fetchone()[0]
        counts['playlists'] = con.execute("SELECT COUNT(*) FROM PlaylistTracks WHERE track_id=?", (lib_id,)).fetchone()[0]
        counts['crates'] = con.execute("SELECT COUNT(*) FROM crate_tracks WHERE track_id=?", (lib_id,)).fetchone()[0]
    counts['analysis'] = con.execute("SELECT COUNT(*) FROM track_analysis WHERE track_id=?", (loc_id,)).fetchone()[0]
    return counts


def is_fresh_mixxx_duplicate(con, track, ignore_analysis=False):
    """True if the record looks like a duplicate Mixxx has just imported, with no user data.

    Returns (bool, reason for refusal). Checks cues, playlists, crates, analysis,
    rating, history, comment, color, BPM, key, beatgrid, etc.

    `ignore_analysis` is used for a file that lost an automatic merge by cues:
    what Mixxx generates by itself (BPM, key, beatgrid, analysis, automatic
    cues) does not count as user data there.
    """
    if track.get('lib_id') is None:
        return False, tr('no library row')
    counts = track_counts(con, track)
    if ignore_analysis:
        counts['analysis'] = 0
        counts['cues'] = sum(1 for r in con.execute(
            "SELECT type, hotcue FROM cues WHERE track_id=?", (track['lib_id'],)) if is_user_cue(dict(r)))
    if any(counts.get(k) for k in ('cues', 'playlists', 'crates', 'analysis')):
        return False, tr('has cues/playlists/crates/analysis')
    row = con.execute(
        "SELECT rating, timesplayed, played, comment, color, bpm, key, beats, last_played_at, mixxx_deleted "
        "FROM library WHERE id=?", (track['lib_id'],)).fetchone()
    if not row:
        return False, tr('no library row')
    d = dict(row)
    reasons = []
    if d.get('rating') or 0:
        reasons.append(tr('rating'))
    if (d.get('timesplayed') or 0) or (d.get('played') or 0):
        reasons.append(tr('play count'))
    if (d.get('comment') or '').strip():
        reasons.append(tr('comment'))
    if d.get('color') not in (None, 0):
        reasons.append(tr('color'))
    if not ignore_analysis and d.get('bpm'):
        reasons.append('BPM')
    if not ignore_analysis and (d.get('key') or '').strip():
        reasons.append(tr('key'))
    if not ignore_analysis and d.get('beats'):
        reasons.append('beatgrid')
    if d.get('last_played_at'):
        reasons.append(tr('last played time'))
    if d.get('mixxx_deleted'):
        reasons.append(tr('marked as deleted'))
    return (not reasons), ', '.join(reasons)


def can_delete_track_now(con, item):
    """Check the right to delete again inside the write transaction.

    The plan may be stale after the preview: Mixxx or the user could have
    added cues, analysis or other data. Any ambiguity forbids the deletion.
    """
    loc_id = item.get('loc_id')
    if loc_id is None:
        return False, tr('no loc.id')

    location = con.execute(
        "SELECT location FROM track_locations WHERE id=?", (loc_id,)
    ).fetchone()
    if not location:
        return False, tr('the track_locations record no longer exists')
    if mx.norm_key(location['location']) != mx.norm_key(item.get('old_path')):
        return False, tr('the record path changed after the preview')

    libraries = con.execute(
        "SELECT id FROM library WHERE location=? ORDER BY id", (loc_id,)
    ).fetchall()
    if len(libraries) != 1:
        return False, tr('expected one library row, found: {libraries_count}', libraries_count=len(libraries))

    current = {'loc_id': loc_id, 'lib_id': libraries[0]['id']}
    snapshot = item.get('metadata_snapshot') or {}
    if snapshot:
        columns = ', '.join(DELETE_SNAPSHOT_FIELDS)
        row = con.execute(
            f"SELECT {columns} FROM library WHERE id=?", (current['lib_id'],)
        ).fetchone()
        if not row:
            return False, tr('the library row disappeared after the preview')
        changed = [field for field in DELETE_SNAPSHOT_FIELDS
                   if row[field] != snapshot.get(field)]
        if changed:
            return False, tr('metadata changed after the preview: ') + ', '.join(changed)

    fresh, reason = is_fresh_mixxx_duplicate(con, current, item.get('ignore_analysis', False))
    return (True, '') if fresh else (False, reason or tr('user data found'))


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


def compute_meta_updates(info, track):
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
        old = track.get(field)
        old_s = '' if old is None else str(old)
        if old_s != val:
            updates[field] = val
            changes.append((field, old_s, val))
    return updates, changes


# --------------------------------------------------------------------------- planning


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

        # ---- log index ----
        by_old_key = {}
        by_old_base = {}
        for e in renames:
            by_old_key.setdefault(mx.norm_key(e['old_path']), []).append(e)
            ob = (e.get('old_basename') or mx.path_basename(e['old_path'])).lower()
            by_old_base.setdefault(ob, []).append(e)
        for lst in by_old_base.values():
            lst.sort(key=lambda x: x['_idx'], reverse=True)

        # ---- deletions after a merge ----
        items = []
        deleted_loc_ids = set()
        for e in merges:
            track = loc_by_key.get(mx.norm_key(e['old_path']))
            if track:
                if track['loc_id'] in deleted_loc_ids:
                    continue
                deleted_loc_ids.add(track['loc_id'])
                counts = track_counts(con, track)
                fresh, why = is_fresh_mixxx_duplicate(con, track, bool(e.get('cue_preference')))
                if not fresh:
                    items.append({
                        'status': 'conflict_merge_has_user_data', 'loc_id': track['loc_id'], 'lib_id': track.get('lib_id'),
                        'old_path': track['location'], 'merged_into': e.get('merged_into', ''),
                        'metadata_snapshot': {field: track.get(field) for field in DELETE_SNAPSHOT_FIELDS},
                        'title': track.get('title') or '', 'artist': track.get('artist') or '',
                        'counts': counts, 'entry': e, 'details': [
                            tr('the record contains user data: {why}', why=why),
                            tr('old cues/playlists/crates/analysis: {cues}, {playlists}, {crates}, '
                               '{analysis}',
                               cues=counts['cues'], playlists=counts['playlists'], crates=counts['crates'],
                               analysis=counts['analysis']),
                        ],
                    })
                else:
                    items.append({
                        'ignore_analysis': bool(e.get('cue_preference')),
                        'status': 'delete_merged', 'loc_id': track['loc_id'], 'lib_id': track.get('lib_id'),
                        'old_path': track['location'], 'merged_into': e.get('merged_into', ''),
                        'title': track.get('title') or '', 'artist': track.get('artist') or '',
                        'counts': counts, 'entry': e, 'metadata_snapshot': {field: track.get(field) for field in DELETE_SNAPSHOT_FIELDS},
                        'details': [
                            tr('merge: the record will be deleted; file kept: {merged_into}',
                               merged_into=e.get('merged_into', '')),
                            tr('will be deleted: cues/hotcues {cues}, playlists {playlists}, '
                               'crates {crates}, analysis {analysis}',
                               cues=counts['cues'], playlists=counts['playlists'], crates=counts['crates'],
                               analysis=counts['analysis']),
                        ],
                    })
            elif e.get('in_library'):
                items.append({
                    'status': 'conflict_merge_not_found', 'loc_id': None, 'lib_id': None,
                    'old_path': e.get('old_path', ''), 'merged_into': e.get('merged_into', ''),
                    'title': '', 'artist': '', 'details': [
                        tr('the record to merge was not found in the database (the path or root '
                           'may have changed); nothing was deleted')],
                })

        live_locs = {k: v for k, v in loc_by_key.items() if v['loc_id'] not in deleted_loc_ids}

        # ---- file read caches ----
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

        # ---- exact match by the path from the log (following chains) ----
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

        # ---- duplicates that Mixxx imported while it was open ----
        # If Mixxx was opened between standardization and the database update, it sees
        # the renamed file as a new track and creates an empty record for it.
        # If the new record has no cues/BPM/rating/history/analysis and its audio
        # matches the log, it can be deleted and the old record with the data
        # moved to the new path (the preview shows this).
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
                    tr('Mixxx has already imported the renamed file as a new track; it has no '
                       'cues, BPM, rating, comment, history or analysis (audio_md5 matches the log)'),
                    tr('the duplicate will be deleted; the old record loc.id={loc_id} '
                       '(library.id={lib_id}) keeps its cues/BPM/data and gets the path: {new_path}',
                       loc_id=old_tr['loc_id'], lib_id=old_tr.get('lib_id'), new_path=e['new_path']),
                ],
            })
        live_locs = {k: v for k, v in loc_by_key.items() if v['loc_id'] not in deleted_loc_ids}

        # ---- lazy index of library files by size (for the whole-library search) ----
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

        def conflict(status, track, old_db, new_path, details, mode=''):
            return {
                'status': status, 'loc_id': track.get('loc_id'), 'lib_id': track.get('lib_id'),
                'old_path': old_db, 'new_path': new_path or '',
                'title': track.get('title') or '', 'artist': track.get('artist') or '',
                'details': details, 'mode': mode,
            }

        def make_update_or_conflict(track, cand_os, mode, entry, h, info, warning=''):
            old_db = track['location']
            new_db = mx.to_db_path(cand_os)
            taken = live_locs.get(mx.norm_key(new_db))
            if taken and taken['loc_id'] != track['loc_id']:
                return conflict('conflict_path_taken', track, old_db, new_db, [
                    tr('the new path is already taken in the database by another track: '
                       'library.id={lib_id}, “{artist} — {title}”',
                       lib_id=taken.get('lib_id'), artist=taken.get('artist') or '',
                       title=taken.get('title') or ''),
                    tr('Mixxx may have already imported the new file as a separate track; a manual '
                       'merge is needed'),
                ], mode)
            path_changed = (old_db != new_db)
            meta_updates, meta_changes = compute_meta_updates(info, track)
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
                warnings.append(tr('the old file still exists in the working folder'))
            return {
                'status': 'update' if path_changed else 'metadata', 'mode': mode,
                'loc_id': track['loc_id'], 'lib_id': track.get('lib_id'),
                'old_path': old_db, 'new_path': new_db,
                'old_path_os': old_os, 'new_path_os': cand_os, 'filesize': size,
                'title': track.get('title') or '', 'artist': track.get('artist') or '',
                'meta_updates': meta_updates, 'meta_changes': meta_changes,
                'audio_md5': h, 'old_exists': old_exists, 'warnings': warnings,
                'entry': {k: entry.get(k) for k in ('old_path', 'new_path', 'old_basename', 'new_basename',
                                                   'audio_md5', 'old_size', 'new_size', 'status', 'ts')},
                'details': [],
            }

        def find_scan_candidates(entries, old_key):
            """Whole-library search: files whose audio_md5 matches a log entry."""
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

        # ---- walk over the tracks: exact matches first, then move/search ----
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

        def add_conflict_claimed(track, old_db, cl, mode):
            parts = []
            for c, owner in cl:
                parts.append(tr('{value}: already matched to another database track loc.id={owner}',
                                value=c[0], owner=owner))
            items.append(conflict('conflict_path_claimed', track, old_db, '', parts, mode))

        pending = []
        for track in tracks:
            if track['loc_id'] in deleted_loc_ids:
                continue
            old_db = track['location']
            old_os = mx.from_db_path(old_db)
            old_exists = os.path.isfile(old_os)
            exact = resolve_exact(old_db)
            if not exact:
                pending.append(track)
                continue
            exact_path, entry = exact
            cand_os = mx.from_db_path(exact_path)
            h, info, err = get_hash_info(cand_os)
            if h is None:
                items.append(conflict('conflict_read_error', track, old_db, mx.to_db_path(cand_os),
                                      [tr('could not read the new file: {err}', err=err)], 'exact'))
                continue
            warning = ''
            if entry.get('audio_md5') and entry['audio_md5'].lower() != h.lower():
                warning = tr('the file audio_md5 does not match the log (the file changed after '
                             'standardization)')
            new_db_exact = mx.to_db_path(cand_os)
            if old_db == new_db_exact:
                mode = 'metadata_only'
            elif mx.norm_key(old_db) == mx.norm_key(cand_os):
                mode = 'case_only'
            else:
                mode = 'exact'
            res = make_update_or_conflict(track, cand_os, mode, entry, h, info, warning)
            if res:
                items.append(res)
                claim_item(res)

        for track in pending:
            old_db = track['location']
            old_os = mx.from_db_path(old_db)
            old_exists = os.path.isfile(old_os)
            old_key = mx.norm_key(old_db)
            entries = by_old_base.get(mx.path_basename(old_db).lower()) or []

            # ---- moved from a temporary folder: same database folder + new name + audio_md5 ----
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
                    mismatch_details.append(tr('{cand_os}: cannot be read ({err})', cand_os=cand_os, err=err))
                    continue
                if e.get('audio_md5') and e['audio_md5'].lower() != h.lower():
                    mismatch_details.append(
                        tr('{cand_os}: audio_md5 mismatch (log {value}…, file {value2}…); a file '
                           'with this name exists but its audio is different',
                           cand_os=cand_os, value=e['audio_md5'][:8], value2=h[:8]))
                    continue
                candidates.append((cand_os, e, h, info))

            un, cl = split_claimed(candidates, track['loc_id'])
            if len(un) == 1:
                cand_os, e, h, info = un[0]
                res = make_update_or_conflict(track, cand_os, 'same_dir', e, h, info)
                if res:
                    items.append(res)
                    claim_item(res)
                continue
            if len(un) > 1:
                items.append(conflict('conflict_ambiguous', track, old_db, '', [
                    tr('several matching candidate files found:'),
                ] + [tr('  {value} (log: {old_path})', value=c[0], old_path=c[1].get('old_path')) for c in un], 'same_dir'))
                continue

            # ---- fallback search over the whole library ----
            scan_un, scan_cl = [], []
            if scan_library and entries:
                scan_matches = find_scan_candidates(entries, old_key)
                uniq = {}
                for p, e, h, info, err in scan_matches:
                    uniq.setdefault(mx.norm_key(p), (p, e, h, info, err))
                scan_matches = list(uniq.values())
                scan_un, scan_cl = split_claimed(scan_matches, track['loc_id'])
                if len(scan_un) == 1:
                    cand_os, e, h, info, err = scan_un[0]
                    res = make_update_or_conflict(track, cand_os, 'other_dir', e, h, info)
                    if res:
                        items.append(res)
                        claim_item(res)
                    continue
                if len(scan_un) > 1:
                    items.append(conflict('conflict_ambiguous', track, old_db, '', [
                        tr('several library files match by audio_md5:'),
                    ] + [f'  {m[0]}' for m in scan_un], 'other_dir'))
                    continue

            if cl or scan_cl:
                add_conflict_claimed(track, old_db, scan_cl or cl, 'other_dir' if scan_cl else 'same_dir')
                continue

            if mismatch_details:
                items.append(conflict('conflict_hash', track, old_db, '', [
                    tr('the folder from the database has a file with the expected name, but it '
                       'failed the check:'),
                ] + ['  ' + x for x in mismatch_details], 'same_dir'))
                continue

            # ---- not found (only if this really looks like our track) ----
            if entries and (not old_exists or any(mx.norm_key(e['old_path']) == old_key for e in entries)):
                details = []
                old_dir_os = os.path.dirname(old_os)
                for e in entries[:5]:
                    nb = e.get('new_basename') or mx.path_basename(e.get('new_path') or '')
                    exp = os.path.join(old_dir_os, nb)
                    lp = e.get('new_path') or ''
                    details.append(tr('log: {old_path} -> {lp}', old_path=e.get('old_path'), lp=lp))
                    details.append(tr('  expected in the working folder: {exp} (exists: {isfile})',
                                      exp=exp, isfile=tr('available') if os.path.isfile(exp) else tr('no')))
                    if lp and not os.path.isfile(mx.from_db_path(lp)):
                        details.append(tr('  (the file is no longer at the path from the log; it '
                                          'may not have been copied to the working folder yet)'))
                items.append(conflict('not_found', track, old_db, '', details, 'same_dir'))

        # ---- two tracks for one new path ----
        groups = {}
        for it in items:
            if it.get('status') in ('update', 'metadata'):
                groups.setdefault(mx.norm_key(it['new_path']), []).append(it)
        for k, lst in groups.items():
            if len(lst) > 1:
                for it in lst:
                    it['status'] = 'conflict_duplicate_target'
                    it['details'] = [tr('several database tracks claim the same new path: ') +
                                     '; '.join(f"id={x['loc_id']} ({x['old_path']})" for x in lst)]

        # order: deletions, updates, conflicts, not found
        order = {'delete_merged': 0, 'delete_auto_duplicate': 0, 'update': 1, 'metadata': 2, 'not_found': 5}
        items.sort(key=lambda x: order.get(x.get('status'), 3))

        return {'db_path': db_path, 'log_path': log_path, 'items': items,
                'renames_count': len(renames), 'merges_count': len(merges),
                'roots': roots}
    finally:
        db.close()


# --------------------------------------------------------------------------- report


STATUS_LABEL = {
    'delete_merged': N_('DELETE RECORD (MERGE)'),
    'delete_auto_duplicate': N_('DELETE DUPLICATE CREATED BY MIXXX'),
    'update': N_('UPDATE PATH'),
    'metadata': N_('UPDATE METADATA'),
    'conflict_path_taken': N_('CONFLICT: path taken in the database'),
    'conflict_hash': N_('CONFLICT: file audio does not match'),
    'conflict_ambiguous': N_('CONFLICT: several candidates'),
    'conflict_duplicate_target': N_('CONFLICT: two tracks for one path'),
    'conflict_path_claimed': N_('CONFLICT: file already matched to another track'),
    'conflict_read_error': N_('NEW FILE READ ERROR'),
    'conflict_merge_not_found': N_('CONFLICT: record to merge not found'),
    'conflict_merge_has_user_data': N_('CONFLICT: record contains user data (not deleted)'),
    'not_found': N_('NOT FOUND'),
}

MODE_LABEL = {
    'exact': N_('exact path from the log'),
    'metadata_only': N_('name unchanged'),
    'case_only': N_('name case change'),
    'same_dir': N_('same folder + audio_md5'),
    'other_dir': N_('library search + audio_md5'),
}


def integrity_text(value):
    """Database check result for display."""
    return tr('not required') if value == NOT_REQUIRED else (value or '')


def format_item(it, with_details=True):
    st = it.get('status', '')
    label = tr(STATUS_LABEL.get(st, st))
    title = ''
    if it.get('artist') or it.get('title'):
        title = f" — {it.get('artist') or ''} — {it.get('title') or ''}".rstrip(' —')
    lines = []
    if st == 'delete_merged':
        c = it.get('counts') or {}
        lines.append(f"[{label}] library.id={it.get('lib_id')} loc.id={it.get('loc_id')}{title}")
        lines.append(tr('    delete the record and free the path: {old_path}', old_path=it.get('old_path')))
        lines.append(tr('    the winning file stays here: {merged_into}', merged_into=it.get('merged_into')))
        lines.append(tr('    cues: {cues}, playlists: {playlists}, crates: {crates}, analysis: '
                        '{analysis}',
                        cues=c.get('cues', 0), playlists=c.get('playlists', 0), crates=c.get('crates', 0),
                        analysis=c.get('analysis', 0)))
    elif st == 'delete_auto_duplicate':
        c = it.get('counts') or {}
        lines.append(f"[{label}] library.id={it.get('lib_id')} loc.id={it.get('loc_id')}{title}")
        lines.append(tr('    delete the empty duplicate and free the path: {old_path}',
                        old_path=it.get('old_path')))
        lines.append(tr('    the path goes to the old record loc.id={keep_loc_id} '
                        '(library.id={keep_lib_id}): {target_path}',
                        keep_loc_id=it.get('keep_loc_id'), keep_lib_id=it.get('keep_lib_id'),
                        target_path=it.get('target_path')))
        lines.append(tr('    the duplicate has: cues {cues}, playlists {playlists}, crates '
                        '{crates}, analysis {analysis}',
                        cues=c.get('cues', 0), playlists=c.get('playlists', 0), crates=c.get('crates', 0),
                        analysis=c.get('analysis', 0)))
    elif st in ('update', 'metadata'):
        lines.append(f"[{label}: {tr(MODE_LABEL.get(it.get('mode'), str(it.get('mode'))))}] loc.id={it.get('loc_id')}{title}")
        if it.get('old_path') != it.get('new_path'):
            lines.append(tr('    was:  {old_path}', old_path=it.get('old_path')))
            lines.append(tr('    now:  {new_path}', new_path=it.get('new_path')))
        else:
            lines.append(tr('    path: {old_path}', old_path=it.get('old_path')))
        if it.get('filesize') is not None:
            lines.append(tr('    size: {filesize} bytes', filesize=it.get('filesize')))
        for ch in it.get('meta_changes') or []:
            lines.append(f"    {ch[0]}: {ch[1]!r} -> {ch[2]!r}")
        for w in it.get('warnings') or []:
            lines.append(f"    ! {w}")
    else:
        lines.append(f"[{label}] loc.id={it.get('loc_id')}{title}")
        if it.get('old_path'):
            lines.append(tr('    old path: {old_path}', old_path=it.get('old_path')))
        if it.get('new_path'):
            lines.append(tr('    new path: {new_path}', new_path=it.get('new_path')))
    if with_details:
        for d in it.get('details') or []:
            lines.append(f"    {d}")
    return lines


def format_plan(plan, with_details=True):
    items = plan.get('items') or []
    lines = []
    lines.append(tr('Mixxx database: {db_path}', db_path=plan.get('db_path')))
    lines.append(tr('Rename log:     {log_path}', log_path=plan.get('log_path')))
    lines.append(tr('Log entries: renames {renames_count}, merges {merges_count}',
                    renames_count=plan.get('renames_count', 0), merges_count=plan.get('merges_count', 0)))
    lines.append('')
    if not items:
        lines.append(tr('No changes and no conflicts.'))
        return '\n'.join(lines)
    cur_group = None
    for it in items:
        st = it.get('status')
        grp = 'conflict' if str(st).startswith('conflict') else ('not_found' if st == 'not_found' else
                                                                   ('change' if st in ('update', 'metadata', 'delete_merged',
                                                                                       'delete_auto_duplicate') else 'other'))
        if grp != cur_group:
            cur_group = grp
            lines.append('=== ' + {'change': tr('CHANGES'), 'conflict': tr('CONFLICTS'),
                                   'not_found': tr('NOT FOUND'), 'other': tr('OTHER')}.get(grp, grp) + ' ===')
        lines.extend(format_item(it, with_details=with_details))
        lines.append('')
    counts = plan_counts(plan)
    lines.append('—' * 40)
    lines.append(tr('Paths to update: {update}; metadata only: {metadata}; records to delete '
                    '(merge): {delete_merged}; Mixxx duplicates to delete: '
                    '{delete_auto_duplicate}; conflicts: {conflicts}; not found: {not_found}',
                    update=counts['update'], metadata=counts['metadata'],
                    delete_merged=counts['delete_merged'],
                    delete_auto_duplicate=counts['delete_auto_duplicate'], conflicts=counts['conflicts'],
                    not_found=counts['not_found']))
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


# --------------------------------------------------------------------------- applying


def backup_path_for(backup_dir, ts=None):
    """Database backup path: mixxxdb_<date>_<time>.sqlite (never overwrites an existing one)."""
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
                'backup': '', 'report': '', 'integrity': NOT_REQUIRED}
    if mx.is_mixxx_running() is not False:
        raise RuntimeError(tr('Mixxx is running (or its state is unknown). Close Mixxx and repeat '
                              'the database update.'))

    db_path = plan['db_path']
    backup_dir = os.path.abspath(backup_dir or mx.default_db_backup_dir())
    old_dupes_dir = os.path.abspath(old_dupes_dir or mx.default_old_dupes_dir())
    os.makedirs(backup_dir, exist_ok=True)
    backup_file, actual_ts = backup_path_for(backup_dir, ts)
    report_stamp = os.path.splitext(os.path.basename(backup_file))[0]
    if report_stamp.startswith('mixxxdb_'):
        report_stamp = report_stamp[len('mixxxdb_'):]
    mx.sqlite_backup(db_path, backup_file)
    log(tr('Database backup: {backup_file}', backup_file=backup_file))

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

        # ---- delete the tracks that lost a merge ----
        for it in deletions:
            cur = con.execute("SELECT id, location FROM track_locations WHERE id=?", (it['loc_id'],)).fetchone()
            if not cur:
                result['warnings'].append(tr('deletion: record loc.id={loc_id} no longer exists',
                                             loc_id=it['loc_id']))
                continue
            # Revalidate all user data under BEGIN IMMEDIATE. Never trust the
            # preview snapshot for destructive operations.
            safe_to_delete, reason = can_delete_track_now(con, it)
            if not safe_to_delete:
                result['warnings'].append(
                    tr('skipped id={loc_id}: deletion cancelled: {reason}', loc_id=it['loc_id'], reason=reason)
                )
                continue
            info = mx.delete_track_rows(con, it['loc_id'])
            result['deleted'] += 1
            log(tr('[DELETED] loc.id={loc_id} ({artist} — {title}); cues={cues}, '
                   'playlists={playlists}, crates={crates}',
                   loc_id=it['loc_id'], artist=it.get('artist', ''), title=it.get('title', ''),
                   cues=info['cues'], playlists=info['playlists'], crates=info['crates']))

        # ---- check and update paths/metadata ----
        cur_locs = {}
        for r in con.execute("SELECT id, location FROM track_locations"):
            cur_locs[mx.norm_key(r['location'])] = r['id']

        applied_items = []
        for it in updates:
            new_os = it['new_path_os']
            if not os.path.isfile(new_os):
                result['warnings'].append(tr('skipped id={loc_id}: the new file is not in place: '
                                             '{new_os}',
                                             loc_id=it['loc_id'], new_os=new_os))
                continue
            row = con.execute("SELECT id, location FROM track_locations WHERE id=?", (it['loc_id'],)).fetchone()
            if not row:
                result['warnings'].append(tr('skipped id={loc_id}: the track_locations row no '
                                             'longer exists',
                                             loc_id=it['loc_id']))
                continue
            new_db = it['new_path']
            new_key = mx.norm_key(new_db)
            old_key = mx.norm_key(it['old_path'])
            taken_id = cur_locs.get(new_key)
            if taken_id is not None and taken_id != it['loc_id']:
                result['warnings'].append(tr('skipped id={loc_id}: the new path is already taken '
                                             'by id={taken_id}: {new_db}',
                                             loc_id=it['loc_id'], taken_id=taken_id, new_db=new_db))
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
            log(tr('[UPDATED] id={loc_id}: {old_path} -> {new_db}',
                   loc_id=it['loc_id'], old_path=it['old_path'], new_db=new_db)
                + (tr(' | metadata: {items}', items=', '.join(meta.keys())) if meta else ''))

        con.commit()
        try:
            ic = con.execute('PRAGMA integrity_check').fetchone()
            result['integrity'] = ic[0] if ic else tr('no response')
        except Exception as ex:
            result['integrity'] = tr('check error: {ex}', ex=ex)
    except Exception:
        try:
            con.rollback()
        except Exception:
            pass
        raise
    finally:
        con.close()

    if result['integrity'] not in ('ok', NOT_REQUIRED):
        result['warnings'].append(f"PRAGMA integrity_check: {result['integrity']}")

    # ---- move old duplicates (after a successful commit) ----
    if move_old and applied_items:
        # current references in the database
        try:
            check_con = sqlite3.connect(db_path)
            refs = {mx.norm_key(r[0]) for r in check_con.execute("SELECT location FROM track_locations")}
            check_con.close()
        except Exception as ex:
            refs = set()
            result['warnings'].append(tr('could not re-read database references for moving old '
                                         'files: {ex}',
                                         ex=ex))
        for it in applied_items:
            old_os = it['old_path_os']
            new_os = it['new_path_os']
            old_key = mx.norm_key(old_os)
            if old_key == mx.norm_key(new_os):
                continue
            if not os.path.isfile(old_os):
                continue
            if old_key in refs:
                result['warnings'].append(tr('old file not moved, the database still refers to it: '
                                             '{old_os}',
                                             old_os=old_os))
                continue
            try:
                h_old, _ = mx.audio_md5_file(old_os)
                h_new, _ = mx.audio_md5_file(new_os)
            except Exception as ex:
                result['warnings'].append(tr('old file not moved, its audio could not be checked: '
                                             '{old_os}: {ex}',
                                             old_os=old_os, ex=ex))
                continue
            if h_old.lower() != h_new.lower():
                result['warnings'].append(tr('old file not moved, its audio differs from the new '
                                             'one: {old_os}',
                                             old_os=old_os))
                continue
            try:
                dst = mx.move_file_to_folder(old_os, old_dupes_dir)
                result['moved_old'].append((old_os, dst))
                log(tr('[OLD FILE MOVED] {old_os} -> {dst}', old_os=old_os, dst=dst))
            except Exception as ex:
                result['warnings'].append(tr('could not move the old file {old_os}: {ex}', old_os=old_os, ex=ex))

    # ---- report in the backup folder ----
    try:
        report_path = os.path.join(backup_dir, f'update_report_{report_stamp}.txt')
        lines = [tr('Mixxx path update: {time}', time=time.strftime('%d.%m.%Y %H:%M:%S')),
                 tr('Database: {db_path}', db_path=db_path), tr('Log: {log_path}', log_path=plan.get('log_path')), tr('Database backup: '
                                                                           '{backup_file}',
                                                                           backup_file=backup_file),
                 tr('Paths updated: {applied}; metadata only: {metadata_only}; records deleted '
                    '(merge/Mixxx duplicates): {deleted}; integrity_check: {integrity}',
                    applied=result['applied'], metadata_only=result['metadata_only'],
                    deleted=result['deleted'], integrity=integrity_text(result['integrity'])), '']
        if result['moved_old']:
            lines.append(tr('=== OLD FILES MOVED ==='))
            for a, b in result['moved_old']:
                lines.append(f'{a} -> {b}')
            lines.append('')
        if result['warnings']:
            lines.append(tr('=== WARNINGS ==='))
            lines.extend(result['warnings'])
        with open(report_path, 'w', encoding='utf-8-sig') as f:
            f.write('\n'.join(lines))
        result['report'] = report_path
    except Exception as ex:
        result['warnings'].append(tr('could not write the report: {ex}', ex=ex))
    return result


def format_apply_result(res):
    lines = []
    lines.append(tr('=== RESULT ==='))
    lines.append(tr('Paths updated: {applied}', applied=res['applied']))
    lines.append(tr('Metadata only: {metadata_only}', metadata_only=res['metadata_only']))
    lines.append(tr('Records deleted (merge/Mixxx duplicates): {deleted}', deleted=res['deleted']))
    lines.append(f"Integrity check: {integrity_text(res.get('integrity'))}")
    if res.get('backup'):
        lines.append(tr('Database backup: {backup}', backup=res['backup']))
    if res.get('report'):
        lines.append(tr('Report: {report}', report=res['report']))
    if res.get('moved_old'):
        lines.append(tr('Old files moved:'))
        for a, b in res['moved_old']:
            lines.append(f'  {a} -> {b}')
    if res.get('warnings'):
        lines.append(tr('Warnings:'))
        for w in res['warnings']:
            lines.append(f'  {w}')
    return '\n'.join(lines)
