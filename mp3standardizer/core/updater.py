#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Core of the Mixxx database update from the standardization log.

Pure Python (standard library + sqlite3), no Tkinter:
  * build_plan(db_path, log_path, scan_library) - preview of the changes;
  * apply_plan(plan, ...) - the update in one checked transaction, with a report;
  * format_plan / format_apply_result / plan_counts - text reports.

The window is in mp3standardizer.ui.updater_app, the command line in mp3standardizer.cli.
"""
import os
import re
import sqlite3
import time

from ..i18n import N_, tr
from . import fsutil as fs
from . import mixxx as mx
from .instance import work_lock
from .paths import reports_dir
from .standardize import is_user_cue

# `integrity` value of a result when nothing was written to the database.
NOT_REQUIRED = 'not_required'

# library fields updated from the new file's tags (only when the tag is not empty).
ALLOWED_META = ('artist', 'title', 'album', 'year', 'genre', 'album_artist', 'composer', 'grouping',
                'tracknumber')

# Metadata whose change after the preview must cancel a deletion.
DELETE_SNAPSHOT_FIELDS = (*ALLOWED_META, 'bpm', 'key', 'length(beats)')


# --------------------------------------------------------------------------- loading data


def load_db_tracks(con):
    rows = con.execute("""
        SELECT t.id AS loc_id, t.location, t.filename, t.directory, t.filesize,
               t.fs_deleted, t.needs_verification,
               l.id AS lib_id, l.artist, l.title, l.album, l.year, l.genre, l.tracknumber,
               l.comment, l.bpm, l.key AS key, l.key_id, l.rating, l.color, l.grouping,
               l.composer, l.album_artist, l.timesplayed, l.last_played_at, l.datetime_added,
               l.duration, l.bitrate, l.samplerate, l.replaygain, l.coverart_hash,
               l.beats_version, l.coverart_source, l.coverart_type,
               length(l.beats) AS "length(beats)"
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

    `ignore_analysis` is used for a file that lost a merge: what Mixxx generates
    by itself (BPM, key, beatgrid, analysis, automatic cues) does not count as
    user data there, unless the user has locked the BPM.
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
    if d.get('bpm') and (not ignore_analysis or _library_row(con, track['lib_id']).get('bpm_lock')):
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
    if not libraries and item.get('lib_id') is None:
        return True, ''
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

    if item.get('counts') and item['counts'] != track_counts(con, current):
        return False, tr('has cues/playlists/crates/analysis')
    if item.get('keep_loc_id') is not None and not item.get('confirmed'):
        problems = duplicate_conflicts(con, _track_ids(con, item['keep_loc_id']), current, item.get('fewer_cues'))
        return not problems, ', '.join(problems)
    if item.get('confirmed'):
        return True, ''
    fresh, reason = is_fresh_mixxx_duplicate(con, current, ignore_analysis=True)
    return (True, '') if fresh else (False, reason or tr('user data found'))


def load_log_entries(log_path, extra=()):
    raw = fs.load_logs(log_path) + list(extra)
    renames, merges, pending = [], [], {}
    for i, e in enumerate(raw):
        e = dict(e)
        e['_idx'] = i
        key = (e.get('action'), e.get('old_path'), e.get('audio_md5'))
        if e.get('status') == 'pending':
            pending[key] = i
        elif e.get('recovered'):  # finished later by healing: its place in time is the intent
            e['_idx'] = pending.get(key, i)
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
        'tracknumber': (info.get('track') or '').split('/')[0].strip(),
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


def build_plan(db_path=None, log_path=None, scan_library=True, extra_entries=()):
    """Compare the database with the whole log and return the changes that catch it up.

    Works from any lag: every record is led through all log events (renames and
    merges, over any number of runs) to the place where its file is now. Nothing
    is written here. `extra_entries` are treated as if they were already in the log.
    """
    db_path = os.path.abspath(db_path or mx.default_mixxx_db())
    log_path = os.path.abspath(log_path or mx.default_rename_log())
    db = mx.MixxxDB(db_path)
    if db.error:
        raise RuntimeError(db.error)
    try:
        renames, merges = load_log_entries(log_path, extra_entries)
        planner = _Planner(db.con, db.roots(), renames, merges, scan_library)
        items = planner.run()
        # order: deletions, updates, conflicts, not found
        order = {'delete_merged': 0, 'delete_auto_duplicate': 0, 'update': 1, 'metadata': 2, 'repair': 2,
                 'not_found': 5}
        items.sort(key=lambda x: order.get(x.get('status'), 3))
        return {'db_path': db_path, 'log_path': log_path, 'items': items,
                'renames_count': len(renames), 'merges_count': len(merges),
                'orphans': count_orphans(db.con), 'roots': db.roots()}
    finally:
        db.close()


def _same_audio(first, second):
    a, b = (first.get('audio_md5') or '').lower(), (second.get('audio_md5') or '').lower()
    return not a or not b or a == b


class _Planner:
    """One preview of the database update (see build_plan)."""

    def __init__(self, con, roots, renames, merges, scan_library):
        self.con = con
        self.roots = roots
        self.scan_library = scan_library
        self.tracks = load_db_tracks(con)
        self.items = []
        self.loc_by_key = {}
        self.deleted = set()        # loc_id of the records to be deleted
        self.info_cache = {}
        self.files_by_size = None
        self.by_old = {}            # path key -> events that start from this path
        self.by_new = {}            # path key -> renames that end at this path
        self.by_old_base = {}
        for event in sorted(renames + merges, key=lambda e: e['_idx']):
            self.by_old.setdefault(mx.norm_key(event['old_path']), []).append(event)
        for event in renames:
            self.by_new.setdefault(mx.norm_key(event['new_path']), []).append(event)
            if event.get('moved_only'):
                continue
            base = (event.get('old_basename') or mx.path_basename(event['old_path'])).lower()
            self.by_old_base.setdefault(base, []).append(event)

    # ---- files ----

    def get_info(self, path):
        """(info, audio_md5, error) of a file; every file is read once."""
        key = mx.norm_key(path)
        if key not in self.info_cache:
            try:
                info = mx.read_mp3_info(path)
                value = (dict(info, raw=None, audio=None), mx.audio_md5_info(info), '')
            except Exception as ex:
                value = (None, None, str(ex))
            self.info_cache[key] = value
        return self.info_cache[key]

    def has_audio(self, path, event):
        expected = (event.get('audio_md5') or '').lower()
        return not expected or self.get_info(path)[1] == expected

    def library_files(self, size):
        """Library files of the given size (the library is walked once)."""
        if self.files_by_size is None:
            self.files_by_size = {}
            seen_dirs = set()
            for root in self.roots:
                for folder, dirs, names in os.walk(mx.from_db_path(root)):
                    key = mx.norm_key(folder)
                    if key in seen_dirs:
                        dirs[:] = []
                        continue
                    seen_dirs.add(key)
                    dirs[:] = [d for d in dirs
                               if d.lower() not in ('$recycle.bin', 'system volume information', '.git')]
                    for name in names:
                        if name.lower().endswith('.mp3'):
                            path = os.path.join(folder, name)
                            try:
                                self.files_by_size.setdefault(os.path.getsize(path), []).append(path)
                            except OSError:
                                pass
        return self.files_by_size.get(size, [])

    # ---- following a file through the log ----

    def follow(self, event):
        """Lead a file from `event` to its last event: a rename or the merge that deleted it."""
        current, keys, seen = event, {mx.norm_key(event['old_path'])}, {event['_idx']}
        while current['action'] != 'merged_away':
            keys.add(mx.norm_key(current['new_path']))
            last_key = mx.norm_key(current['new_path'])
            following = [e for key in keys for e in self.by_old.get(key, [])
                         if e['_idx'] > current['_idx'] and e['_idx'] not in seen and _same_audio(e, current)
                         # a merge may be logged under the path the file had before the run
                         and (key == last_key or e['action'] == 'merged_away')]
            if not following:
                break
            current = min(following, key=lambda e: e['_idx'])
            seen.add(current['_idx'])
        return current

    def applies(self, track, event, exists):
        """Whether the record still means the file that `event` was about."""
        if not exists:
            return True
        key = mx.norm_key(track['location'])
        reused = [e for e in self.by_new.get(key, [])
                  if e['_idx'] > event['_idx'] and mx.norm_key(e['old_path']) != key]
        if reused:
            # another file has taken this path since then
            if track.get('filesize') == event.get('old_size') != reused[-1].get('new_size'):
                return True
            if track.get('filesize') == reused[-1].get('new_size') != event.get('old_size'):
                return False
            return mx.norm_key(reused[-1]['old_path']) in self.loc_by_key
        if self.has_audio(mx.from_db_path(track['location']), event):
            return True
        # Another file is at this path now. The recorded size tells which one the record means.
        return (track.get('filesize') == event.get('old_size')
                and track.get('filesize') != self.size_of(track['location']))

    @staticmethod
    def size_of(location):
        try:
            return os.path.getsize(mx.from_db_path(location))
        except OSError:
            return None

    def may_mean_another_file(self, track):
        """The log saw the file of this path leave, and the record may still mean that file."""
        key = mx.norm_key(track['location'])
        left = [e for e in self.by_old.get(key, []) if mx.norm_key(e.get('new_path')) != key]
        return bool(left) and track.get('filesize') != self.size_of(track['location'])

    def locate(self, track):
        """Find where the file of a record is now.

        Returns {'kind': 'none'} if the log does not concern the record, 'merged' (+ event),
        'path' (+ path, mode, event) or 'problem' (+ status, details, path, mode).
        """
        location = track['location']
        path = mx.from_db_path(location)
        key = mx.norm_key(location)
        exists = os.path.isfile(path)
        starts = [e for e in self.by_old.get(key, []) if self.applies(track, e, exists)]
        starts.sort(key=lambda e: (track.get('filesize') is not None
                                   and e.get('old_size') == track['filesize'], e['_idx']), reverse=True)
        lasts = [self.follow(e) for e in starts]
        for event in lasts:
            if event['action'] == 'merged_away':
                return {'kind': 'merged', 'event': event}
            target = mx.from_db_path(event['new_path'])
            if os.path.isfile(target):
                mode = ('metadata_only' if location == mx.to_db_path(target) else
                        'case_only' if mx.norm_key(target) == key else 'exact')
                return {'kind': 'path', 'path': target, 'mode': mode, 'event': event}
        # The file was moved after the run, or the database is already updated
        # and the folder was moved later.
        if not lasts and not exists:
            lasts = [self.follow(e) for e in reversed(self.by_new.get(key, []))]
            lasts = [e for e in lasts if e['action'] != 'merged_away']
        by_name = False
        if not lasts:
            # standardized in a temporary folder and then copied to the library
            by_name = True
            lasts = [self.follow(e) for e in reversed(self.by_old_base.get(mx.path_basename(location).lower(), []))
                     if not exists or self.has_audio(path, e)]
            lasts = [e for e in lasts if e['action'] != 'merged_away']
        if not lasts:
            return {'kind': 'none'}
        return self.search(track, lasts, exists, by_name)

    def search(self, track, events, exists, by_name):
        path = mx.from_db_path(track['location'])
        key = mx.norm_key(path)
        found, mismatches = {}, []
        for event in events:
            name = event.get('new_basename') or mx.path_basename(event['new_path'])
            candidate = os.path.join(os.path.dirname(path), name)
            candidate_key = mx.norm_key(candidate)
            if candidate_key == key or candidate_key in found or not os.path.isfile(candidate):
                continue
            info, md5, error = self.get_info(candidate)
            if info is None:
                mismatches.append(tr('{cand_os}: cannot be read ({err})', cand_os=candidate, err=error))
            elif not self.has_audio(candidate, event):
                mismatches.append(
                    tr('{cand_os}: audio_md5 mismatch (log {value}…, file {value2}…); a file '
                       'with this name exists but its audio is different',
                       cand_os=candidate, value=event['audio_md5'][:8], value2=md5[:8]))
            else:
                found[candidate_key] = (candidate, event)
        mode = 'same_dir'
        if not found and not mismatches and exists and any(self.has_audio(path, e) for e in events):
            return {'kind': 'none'}     # its own file is here; the same file in another folder is a copy
        if not found and self.scan_library:
            mode = 'other_dir'
            for event in events:
                for candidate in self.library_files(event.get('new_size')):
                    candidate_key = mx.norm_key(candidate)
                    if candidate_key != key and candidate_key not in found and event.get('audio_md5') \
                            and self.has_audio(candidate, event):
                        found[candidate_key] = (candidate, event)
        if len(found) > 1:
            named = {k: v for k, v in found.items()
                     if os.path.basename(v[0]).lower() == (v[1].get('new_basename') or '').lower()}
            if len(named) == 1:
                found = named
        if len(found) == 1:
            (candidate, event), = found.values()
            return {'kind': 'path', 'path': candidate, 'mode': mode, 'event': event, 'by_name': by_name}
        if found:
            title = (tr('several matching candidate files found:') if mode == 'same_dir' else
                     tr('several library files match by audio_md5:'))
            return {'kind': 'problem', 'status': 'conflict_ambiguous', 'mode': mode,
                    'details': [title] + [f'  {c}' for c, _ in found.values()]}
        if mismatches:
            return {'kind': 'problem', 'status': 'conflict_hash', 'mode': 'same_dir', 'details': [
                tr('the folder from the database has a file with the expected name, but it '
                   'failed the check:')] + ['  ' + m for m in mismatches]}
        if exists:
            return {'kind': 'none'}
        details = []
        for event in events[:5]:
            details.append(tr('log: {old_path} -> {lp}', old_path=event['old_path'], lp=event['new_path']))
            details.append(tr('  (the file is no longer at the path from the log; it may not have '
                              'been copied to the working folder yet)'))
        return {'kind': 'problem', 'status': 'not_found', 'mode': 'same_dir', 'details': details}

    # ---- plan items ----

    def item(self, status, track, **values):
        item = {'status': status, 'loc_id': track['loc_id'], 'lib_id': track.get('lib_id'),
                'old_path': track['location'], 'new_path': '', 'title': track.get('title') or '',
                'artist': track.get('artist') or '', 'details': [], 'mode': '',
                'metadata_snapshot': {f: track.get(f) for f in DELETE_SNAPSHOT_FIELDS}}
        item.update(values)
        self.items.append(item)
        return item

    def absorb(self, keep, duplicate, target, md5=''):
        """Plan deleting a second record of the same file; its data goes to the original one."""
        problems = duplicate_conflicts(self.con, keep, duplicate)
        if problems:
            self.item('conflict_path_taken', keep, new_path=target, details=[
                tr('the new path is already taken in the database by another track: '
                   'library.id={lib_id}, “{artist} — {title}”', lib_id=duplicate.get('lib_id'),
                   artist=duplicate.get('artist') or '', title=duplicate.get('title') or ''),
                tr('both records hold different user data, so they were not combined: {problems}',
                   problems=', '.join(problems))])
            return False
        counts = track_counts(self.con, duplicate)
        moved = user_data_summary(self.con, duplicate)
        details = [
            tr('this is a second record of the same file, usually created when Mixxx rescanned the library'),
            tr('the duplicate will be deleted; the old record loc.id={loc_id} '
               '(library.id={lib_id}) keeps its cues/BPM/data and gets the path: {new_path}',
               loc_id=keep['loc_id'], lib_id=keep.get('lib_id'), new_path=target)]
        if moved:
            details.append(tr('moved to the original record: {items}', items=', '.join(moved)))
        self.deleted.add(duplicate['loc_id'])
        self.item('delete_auto_duplicate', duplicate, keep_loc_id=keep['loc_id'],
                  keep_lib_id=keep.get('lib_id'), target_path=target, merged_into=target, audio_md5=md5,
                  counts=counts, auto_duplicate=True, details=details)
        return True

    def plan_merge(self, track, event, places):
        """The file of this record lost a merge and was deleted."""
        winner_path = event.get('merged_into') or ''
        winner_key = mx.norm_key(winner_path)
        later = [e for e in self.by_old.get(winner_key, []) if e['_idx'] > event['_idx']]
        if later:
            last = self.follow(later[0])
            winner_path = last.get('new_path') or last.get('merged_into') or winner_path
            winner_key = mx.norm_key(winner_path)
        winner = next((t for t in self.tracks if t['loc_id'] != track['loc_id']
                       and t['loc_id'] not in self.deleted
                       and mx.norm_key(places.get(t['loc_id'], t['location'])) == winner_key), None)
        counts = track_counts(self.con, track)
        winner_os = mx.from_db_path(winner_path)
        same_audio = bool(event.get('audio_md5') and os.path.isfile(winner_os)
                          and self.has_audio(winner_os, event))
        values = dict(merged_into=winner_path, counts=counts, entry=event, details=[
            tr('merge: the record will be deleted; file kept: {merged_into}', merged_into=winner_path)])
        preferred = bool(event.get('cue_preference')) and event.get('loser_cues') is not None
        fewer_cues = event['loser_cues'] if preferred else None
        # Before 1.2.0 files were merged only by the user's choice in the conflict window, but the log
        # did not say so. Such a record is kept only if it has more cues than the winner.
        confirmed = event.get('confirmed')
        if confirmed is None and winner and winner.get('lib_id') is not None and not event.get('cue_preference'):
            confirmed = track.get('lib_id') is None or (
                len(_user_cues(self.con, track['lib_id'])) <= len(_user_cues(self.con, winner['lib_id'])))
        if winner and (same_audio or preferred or confirmed) and winner.get('lib_id') is not None and track.get('lib_id') is not None \
                and (confirmed or not duplicate_conflicts(self.con, winner, track, fewer_cues)):
            values.update(keep_loc_id=winner['loc_id'], fewer_cues=fewer_cues, same_audio=same_audio)
            moved = user_data_summary(self.con, track)
            if moved:
                values['details'].append(tr('moved to the original record: {items}', items=', '.join(moved)))
        elif not confirmed:
            fresh, why = is_fresh_mixxx_duplicate(self.con, track, ignore_analysis=True)
            if not fresh:
                self.item('conflict_merge_has_user_data', track, **dict(values, details=[
                    tr('the record contains user data: {why}', why=why)]))
                return
        values['details'].append(
            tr('will be deleted: cues/hotcues {cues}, playlists {playlists}, '
               'crates {crates}, analysis {analysis}', **counts))
        self.deleted.add(track['loc_id'])
        self.item('delete_merged', track, confirmed=bool(confirmed), **values)

    def plan_update(self, track, place):
        """Plan the new path, flags and metadata of a record. Returns False if the file is unreadable."""
        target = place['path']
        info, md5, error = self.get_info(target)
        if info is None:
            self.item('conflict_read_error', track, new_path=mx.to_db_path(target), mode=place['mode'],
                      details=[tr('could not read the new file: {err}', err=error)])
            return
        new_location = mx.to_db_path(target)
        warnings = []
        if not self.has_audio(target, place['event']):
            warnings.append(tr('the file audio_md5 does not match the log (the file changed after '
                               'standardization)'))
        path_changed = track['location'] != new_location
        # a file that was only moved keeps the metadata the user has in Mixxx
        meta, changes = ({}, []) if place['event'].get('moved_only') else compute_meta_updates(info, track)
        flags = bool(track.get('fs_deleted') or track.get('needs_verification'))
        if not path_changed and not meta and not flags:
            return
        old_os = mx.from_db_path(track['location'])
        old_exists = os.path.isfile(old_os)
        if old_exists and mx.norm_key(old_os) != mx.norm_key(target):
            warnings.append(tr('the old file still exists in the working folder'))
        try:
            size = os.path.getsize(target)
        except OSError:
            size = None
        self.item('update' if path_changed else 'metadata' if meta else 'repair', track,
                  mode=place['mode'], new_path=new_location, old_path_os=old_os, new_path_os=target,
                  filesize=size, meta_updates=meta, meta_changes=changes, audio_md5=md5,
                  old_exists=old_exists, warnings=warnings,
                  entry={k: place['event'].get(k) for k in (
                      'old_path', 'new_path', 'old_basename', 'new_basename', 'audio_md5', 'old_size',
                      'new_size', 'status', 'ts')})

    # ---- the whole plan ----

    def run(self):
        by_key = {}
        for track in self.tracks:
            if track.get('location'):
                by_key.setdefault(mx.norm_key(track['location']), []).append(track)
        for key, same in by_key.items():
            # one file under two spellings (Windows paths do not depend on case)
            same.sort(key=lambda t: (t.get('lib_id') is None, t.get('lib_id') or 0))
            self.loc_by_key[key] = same[0]
            for duplicate in same[1:]:
                self.absorb(same[0], duplicate, same[0]['location'])
        places = {}
        for track in self.tracks:
            if track.get('location') and track['loc_id'] not in self.deleted:
                places[track['loc_id']] = self.locate(track)
        paths = {loc_id: mx.to_db_path(p['path']) for loc_id, p in places.items() if p['kind'] == 'path'}

        by_target = {}
        for track in self.tracks:
            if track['loc_id'] in paths:
                by_target.setdefault(mx.norm_key(paths[track['loc_id']]), []).append(track)
        blocked = set()
        for key, same in by_target.items():
            self.resolve_target(key, same, places, paths, blocked)

        for track in self.tracks:
            place = places.get(track['loc_id'])
            if not place or track['loc_id'] in self.deleted or track['loc_id'] in blocked:
                continue
            if place['kind'] == 'merged':
                self.plan_merge(track, place['event'], paths)
            elif place['kind'] == 'path':
                self.plan_update(track, place)
            elif place['kind'] == 'problem':
                self.item(place['status'], track, mode=place['mode'], details=place['details'])
            elif (track.get('fs_deleted') or track.get('needs_verification')) \
                    and os.path.isfile(mx.from_db_path(track['location'])):
                path = mx.from_db_path(track['location'])
                self.item('repair', track, new_path=track['location'], old_path_os=path, new_path_os=path,
                          filesize=os.path.getsize(path), old_exists=True, warnings=[])
        return self.items

    def resolve_target(self, key, claimants, places, paths, blocked):
        """Leave one record for one file: the original; conflicts are left to the user."""
        occupant = self.loc_by_key.get(key)
        if occupant and occupant not in claimants and occupant['loc_id'] not in self.deleted:
            place = places.get(occupant['loc_id'], {})
            if place.get('kind') not in ('merged', 'path'):
                claimants = claimants + [occupant]  # it stays on this path
        if len(claimants) < 2:
            return
        logged = [t for t in claimants if t['loc_id'] in paths]
        last_events = {places[t['loc_id']]['event']['_idx'] for t in logged
                       if places[t['loc_id']]['mode'] not in ('metadata_only', 'case_only')}
        own = [t for t in claimants if mx.norm_key(t['location']) == key]
        target = paths[logged[0]['loc_id']]
        event = places[logged[0]['loc_id']]['event']
        verified = (self.has_audio(mx.from_db_path(target), event)
                    and not any(self.may_mean_another_file(t) for t in own if t not in logged))
        originals = [t for t in logged if t not in own] or logged
        keep = min(originals, key=lambda t: (t.get('lib_id') is None, t.get('lib_id') or 0))
        if len(last_events) > 1 or not verified:
            for track in claimants:
                if track not in own:
                    blocked.add(track['loc_id'])
                    self.item('conflict_duplicate_target' if len(last_events) > 1 else 'conflict_path_taken',
                              track, new_path=target, details=[
                                  tr('several database tracks claim the same new path: ')
                                  + '; '.join(f"id={t['loc_id']} ({t['location']})" for t in claimants)])
            return
        for duplicate in claimants:
            if duplicate is not keep and not self.absorb(keep, duplicate, target):
                blocked.add(keep['loc_id'])
                blocked.add(duplicate['loc_id'])


# --------------------------------------------------------------------------- two records of one file


def _columns(con, table):
    return {row[1] for row in con.execute(f'PRAGMA table_info("{table}")')}


def _library_row(con, lib_id):
    row = con.execute('SELECT * FROM library WHERE id=?', (lib_id,)).fetchone()
    return dict(row) if row else {}


def _user_cues(con, lib_id):
    return [r for r in map(dict, con.execute(
        'SELECT id, type, hotcue, position, length, label FROM cues WHERE track_id=?', (lib_id,)))
        if is_user_cue(r)]


def _cue_set(cues):
    return {(c['type'], c['hotcue'], round(c['position'] or 0), round(c['length'] or 0), c['label'] or '')
            for c in cues}


def duplicate_conflicts(con, keep, duplicate, fewer_cues=None):
    """Why two records of one file cannot be combined without losing user data ([] - they can).

    `fewer_cues`: the file was chosen by the number of cues or the bitrate, and the other
    one had this many cues, not more. Its cues may be dropped as long as that is still true.
    """
    if keep.get('lib_id') is None or duplicate.get('lib_id') is None:
        return [] if duplicate.get('lib_id') is None else [tr('no library row')]
    a, b = _library_row(con, keep['lib_id']), _library_row(con, duplicate['lib_id'])
    problems = []
    if b.get('mixxx_deleted'):
        problems.append(tr('marked as deleted'))
    for field, label in (('rating', tr('rating')), ('color', tr('color')), ('comment', tr('comment'))):
        first, second = a.get(field) or '', b.get(field) or ''
        if first and second and first != second:
            problems.append(label)
    if b.get('bpm_lock') and a.get('bpm') and a.get('beats') != b.get('beats'):
        problems.append('BPM')
    ours, theirs = _user_cues(con, keep['lib_id']), _user_cues(con, duplicate['lib_id'])
    chosen = fewer_cues is not None and len(theirs) <= fewer_cues and len(theirs) <= len(ours)
    if ours and theirs and not chosen and not _cue_set(theirs) <= _cue_set(ours):
        problems.append(tr('cues'))
    return problems


def user_data_summary(con, track):
    """User data of a record, in words: what has to be moved before deleting it."""
    if track.get('lib_id') is None:
        return []
    counts, row, out = track_counts(con, track), _library_row(con, track['lib_id']), []
    cues = len(_user_cues(con, track['lib_id']))
    for label, number in ((tr('cues'), cues), (tr('playlists'), counts['playlists']),
                          (tr('crates'), counts['crates']), (tr('play count'), row.get('timesplayed'))):
        if number:
            out.append(f'{label}: {number}')
    for field, label in (('rating', tr('rating')), ('color', tr('color')), ('comment', tr('comment'))):
        if row.get(field):
            out.append(label)
    return out


# Generated by Mixxx together: copied as a group, and only if the original has none of it.
_ANALYSIS_GROUPS = (
    ('bpm', ('bpm', 'beats', 'beats_version', 'beats_sub_version', 'bpm_lock')),
    ('key', ('key', 'key_id', 'keys', 'keys_version', 'keys_sub_version')),
    ('replaygain', ('replaygain', 'replaygain_peak')),
)


def absorb_duplicate(con, keep, duplicate, same_audio=True):
    """Move the data of a second record of the same file to the original and delete the record.

    With `same_audio=False` (two versions of a track) the analysis is not moved: it does not fit.
    """
    keep_lib, dup_lib = keep.get('lib_id'), duplicate.get('lib_id')
    if keep_lib is not None and dup_lib is not None:
        a, b = _library_row(con, keep_lib), _library_row(con, dup_lib)
        values = {}
        for field in ('rating', 'color', 'comment'):
            if b.get(field) and not a.get(field):
                values[field] = b[field]
        for anchor, fields in _ANALYSIS_GROUPS:
            if same_audio and b.get(anchor) and not a.get(anchor):
                values.update({f: b[f] for f in fields if f in b})
        if b.get('timesplayed'):
            values['timesplayed'] = (a.get('timesplayed') or 0) + b['timesplayed']
            values['played'] = 1 if a.get('played') or b.get('played') else 0
        if b.get('last_played_at') and str(b['last_played_at']) > str(a.get('last_played_at') or ''):
            values['last_played_at'] = b['last_played_at']
        if values:
            con.execute('UPDATE library SET ' + ', '.join(f'"{f}"=?' for f in values) + ' WHERE id=?',
                        [*values.values(), keep_lib])
        if same_audio and not _user_cues(con, keep_lib):
            for cue in _user_cues(con, dup_lib):
                con.execute('UPDATE cues SET track_id=? WHERE id=?', (keep_lib, cue['id']))
        con.execute('UPDATE PlaylistTracks SET track_id=? WHERE track_id=?', (keep_lib, dup_lib))
        con.execute('UPDATE OR IGNORE crate_tracks SET track_id=? WHERE track_id=?', (keep_lib, dup_lib))
    if same_audio and not con.execute('SELECT 1 FROM track_analysis WHERE track_id=? LIMIT 1', (keep['loc_id'],)).fetchone():
        con.execute('UPDATE track_analysis SET track_id=? WHERE track_id=?',
                    (keep['loc_id'], duplicate['loc_id']))
    return mx.delete_track_rows(con, duplicate['loc_id'])


# Rows that point to a track that does not exist: Mixxx cannot show or use them.
_ORPHANS = (
    ('cues', 'track_id NOT IN (SELECT id FROM library)'),
    ('PlaylistTracks', 'track_id NOT IN (SELECT id FROM library)'),
    ('crate_tracks', 'track_id NOT IN (SELECT id FROM library)'),
    ('track_analysis', 'track_id NOT IN (SELECT id FROM track_locations)'),
)


def count_orphans(con):
    return sum(con.execute(f'SELECT COUNT(*) FROM {table} WHERE {where}').fetchone()[0]
               for table, where in _ORPHANS)


# --------------------------------------------------------------------------- report


STATUS_LABEL = {
    'delete_merged': N_('DELETE RECORD (MERGE)'),
    'delete_auto_duplicate': N_('DELETE DUPLICATE CREATED BY MIXXX'),
    'update': N_('UPDATE PATH'),
    'metadata': N_('UPDATE METADATA'),
    'repair': N_('RESTORE: the file is in place but marked as missing'),
    'conflict_path_taken': N_('CONFLICT: path taken in the database'),
    'conflict_hash': N_('CONFLICT: file audio does not match'),
    'conflict_ambiguous': N_('CONFLICT: several candidates'),
    'conflict_duplicate_target': N_('CONFLICT: two tracks for one path'),
    'conflict_path_claimed': N_('CONFLICT: file already matched to another track'),
    'conflict_read_error': N_('NEW FILE READ ERROR'),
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
    elif st in ('update', 'metadata', 'repair'):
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
    if plan.get('orphans'):
        lines.append(tr('Rows that refer to tracks that no longer exist, to be removed: {orphans}', orphans=plan['orphans']))
        lines.append('')
    if not items:
        if not plan.get('orphans'):
            lines.append(tr('No changes and no conflicts.'))
        return '\n'.join(lines)
    cur_group = None
    for it in items:
        st = it.get('status')
        grp = 'conflict' if str(st).startswith('conflict') else ('not_found' if st == 'not_found' else
                                                                   ('change' if st in ('update', 'metadata', 'repair', 'delete_merged',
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
                    not_found=counts['not_found'])
                 + (tr('; marks restored: {repair}', repair=counts['repair']) if counts['repair'] else ''))
    return '\n'.join(lines)


def plan_counts(plan):
    c = {'update': 0, 'metadata': 0, 'repair': 0, 'delete_merged': 0, 'delete_auto_duplicate': 0,
         'conflicts': 0, 'not_found': 0, 'orphans': plan.get('orphans') or 0}
    for it in plan.get('items') or []:
        st = it.get('status', '')
        if st in ('update', 'metadata', 'repair', 'delete_merged', 'delete_auto_duplicate'):
            c[st] += 1
        elif st == 'not_found':
            c['not_found'] += 1
        elif str(st).startswith('conflict'):
            c['conflicts'] += 1
    return c


# --------------------------------------------------------------------------- applying


def backup_path_for(backup_dir, ts=None):
    """Database backup path: mixxxdb_<date>_<time>.sqlite (never overwrites an existing one)."""
    backup_dir = os.path.abspath(backup_dir)
    ts = ts or time.strftime('%Y%m%d_%H%M%S')
    base = os.path.join(backup_dir, f'mixxxdb_{ts}')
    cand = base + '.sqlite'
    k = 2
    while os.path.exists(cand):
        cand = f'{base}_{k}.sqlite'
        k += 1
    return cand, ts


def _check_integrity(con):
    try:
        row = con.execute('PRAGMA integrity_check').fetchone()
        return row[0] if row else tr('no response')
    except sqlite3.DatabaseError as ex:
        return tr('check error: {ex}', ex=ex)


def _require_closed_mixxx():
    if mx.is_mixxx_running() is not False:
        raise RuntimeError(tr('Mixxx is running (or its state is unknown). Close Mixxx and repeat '
                              'the database update.'))


def plan_changes(plan):
    """How many changes the plan makes (conflicts and missing files are not changes)."""
    counts = plan_counts(plan)
    return sum(counts[k] for k in ('update', 'metadata', 'repair', 'delete_merged',
                                   'delete_auto_duplicate', 'orphans'))


def apply_plan(plan, move_old=False, backup_dir=None, old_dupes_dir=None, log=None, ts=None):
    """Apply the plan in one transaction.

    Everything is written, checked (integrity, no new orphan rows, Mixxx still
    closed) and only then committed; on any problem the database stays as it was.
    A copy of the database is made only if `backup_dir` is given.
    """
    log = log or print
    result = {'applied': 0, 'metadata_only': 0, 'repaired': 0, 'deleted': 0, 'orphans': 0, 'moved_old': [],
              'warnings': [], 'backup': '', 'report': '', 'integrity': NOT_REQUIRED}
    if plan_changes(plan) == 0:
        return result
    with work_lock():
        return _apply(plan, move_old, backup_dir, old_dupes_dir, log, ts, result)


def _apply(plan, move_old, backup_dir, old_dupes_dir, log, ts, result):
    _require_closed_mixxx()
    db_path = plan['db_path']
    old_dupes_dir = os.path.abspath(old_dupes_dir or mx.default_old_dupes_dir())
    ts = ts or time.strftime('%Y%m%d_%H%M%S')
    backup_dir = backup_dir or mx.default_db_backup_dir()
    if backup_dir:
        backup_file, ts = backup_path_for(backup_dir, ts)
        mx.sqlite_backup(db_path, backup_file)
        result['backup'] = backup_file
        log(tr('Database backup: {backup_file}', backup_file=backup_file))

    con = sqlite3.connect(db_path, timeout=30, isolation_level=None)
    try:
        con.row_factory = sqlite3.Row
        con.execute('PRAGMA foreign_keys=OFF')
        con.execute('BEGIN IMMEDIATE')
        before = _check_integrity(con)
        if before != 'ok':
            raise RuntimeError(tr('the database was damaged before the update, nothing was changed: '
                                  '{integrity}', integrity=before))
        _apply_deletions(con, plan, result, log)
        applied_items = _apply_updates(con, plan, result, log)
        for table, where in _ORPHANS:
            result['orphans'] += max(con.execute(f'DELETE FROM {table} WHERE {where}').rowcount, 0)
        _forget_folder_hashes(con, plan, applied_items)
        result['integrity'] = _check_integrity(con)
        if result['integrity'] != 'ok':
            raise RuntimeError(tr('the check failed, all changes were cancelled: {integrity}',
                                  integrity=result['integrity']))
        _require_closed_mixxx()  # it may have been started meanwhile
        con.execute('COMMIT')
    except BaseException:
        if con.in_transaction:
            con.execute('ROLLBACK')
        raise
    finally:
        con.close()

    _log_moved_files(plan, applied_items, result)
    if move_old and applied_items:
        _move_old_files(db_path, applied_items, old_dupes_dir, result, log)
    _write_report(plan, result, ts)
    return result


def _apply_deletions(con, plan, result, log):
    for it in plan['items']:
        if it.get('status') not in ('delete_merged', 'delete_auto_duplicate'):
            continue
        # Revalidate all user data under BEGIN IMMEDIATE. Never trust the
        # preview snapshot for destructive operations.
        if not con.execute("SELECT 1 FROM track_locations WHERE id=?", (it['loc_id'],)).fetchone():
            result['warnings'].append(tr('deletion: record loc.id={loc_id} no longer exists', loc_id=it['loc_id']))
            continue
        safe_to_delete, reason = can_delete_track_now(con, it)
        if not safe_to_delete:
            result['warnings'].append(
                tr('skipped id={loc_id}: deletion cancelled: {reason}', loc_id=it['loc_id'], reason=reason))
            continue
        if it.get('keep_loc_id') is not None:
            info = absorb_duplicate(con, _track_ids(con, it['keep_loc_id']), _track_ids(con, it['loc_id']),
                                    it.get('same_audio', True))
        else:
            info = mx.delete_track_rows(con, it['loc_id'])
        result['deleted'] += 1
        log(tr('[DELETED] loc.id={loc_id} ({artist} — {title}); cues={cues}, '
               'playlists={playlists}, crates={crates}',
               loc_id=it['loc_id'], artist=it.get('artist', ''), title=it.get('title', ''),
               cues=info['cues'], playlists=info['playlists'], crates=info['crates']))


def _track_ids(con, loc_id):
    row = con.execute('SELECT id FROM library WHERE location=? ORDER BY id LIMIT 1', (loc_id,)).fetchone()
    return {'loc_id': loc_id, 'lib_id': row['id'] if row else None}


def _apply_updates(con, plan, result, log):
    """Write paths, flags and metadata. Returns the applied items."""
    updates = []
    for it in plan['items']:
        if it.get('status') not in ('update', 'metadata', 'repair'):
            continue
        row = con.execute("SELECT location FROM track_locations WHERE id=?", (it['loc_id'],)).fetchone()
        if not os.path.isfile(it['new_path_os']):
            result['warnings'].append(tr('skipped id={loc_id}: the new file is not in place: {new_os}',
                                         loc_id=it['loc_id'], new_os=it['new_path_os']))
        elif not row:
            result['warnings'].append(tr('skipped id={loc_id}: the track_locations row no longer exists',
                                         loc_id=it['loc_id']))
        elif row['location'] != it['old_path']:
            result['warnings'].append(tr('skipped id={loc_id}: {reason}', loc_id=it['loc_id'],
                                         reason=tr('the record path changed after the preview')))
        else:
            updates.append(it)
    # A path may be taken by a record that moves away in this same update, so
    # leave out only those whose path stays taken.
    owners = {}
    for r in con.execute("SELECT id, location FROM track_locations"):
        owners.setdefault(mx.norm_key(r['location']), set()).add(r['id'])
    while True:
        moving = {it['loc_id'] for it in updates if mx.norm_key(it['old_path']) != mx.norm_key(it['new_path'])}
        stuck = [it for it in updates
                 if owners.get(mx.norm_key(it['new_path']), set()) - moving - {it['loc_id']}]
        if not stuck:
            break
        for it in stuck:
            updates.remove(it)
            taken = owners[mx.norm_key(it['new_path'])] - {it['loc_id']}
            result['warnings'].append(
                tr('skipped id={loc_id}: the new path is already taken by id={taken_id}: {new_db}',
                   loc_id=it['loc_id'], taken_id=min(taken), new_db=it['new_path']))
    for it in updates:
        if it['status'] == 'update':  # `location` is unique: free all the old paths first
            con.execute('UPDATE track_locations SET location=? WHERE id=?',
                        (f"mp3std-moving:{it['loc_id']}", it['loc_id']))
    for it in updates:
        new_db = it['new_path']
        filesize = it.get('filesize')
        con.execute("""UPDATE track_locations
                       SET location=?, filename=?, directory=?, filesize=COALESCE(?, filesize),
                           fs_deleted=0, needs_verification=0
                       WHERE id=?""",
                    (new_db, mx.path_basename(new_db), mx.path_dirname(new_db), filesize, it['loc_id']))
        meta = it.get('meta_updates') or {}
        fields = [f for f in ALLOWED_META if f in meta]
        if fields and it.get('lib_id') is not None:
            con.execute('UPDATE library SET ' + ', '.join(f'"{f}"=?' for f in fields) + ' WHERE id=?',
                        [meta[f] for f in fields] + [it['lib_id']])
        result[{'update': 'applied', 'metadata': 'metadata_only', 'repair': 'repaired'}[it['status']]] += 1
        log(tr('[UPDATED] id={loc_id}: {old_path} -> {new_db}',
               loc_id=it['loc_id'], old_path=it['old_path'], new_db=new_db)
            + (tr(' | metadata: {items}', items=', '.join(fields)) if fields else ''))
    return updates


def _forget_folder_hashes(con, plan, applied_items):
    """Drop the scanner hashes of the changed folders, so that Mixxx reads those folders again."""
    if 'directory_path' not in _columns(con, 'LibraryHashes'):
        return
    folders = {mx.path_dirname(p) for it in applied_items for p in (it['old_path'], it['new_path'])}
    for folder in folders:
        con.execute('DELETE FROM LibraryHashes WHERE directory_path=?', (folder,))


def _log_moved_files(plan, items, result):
    """Write the found places of moved files to the log, so that it stays true."""
    for it in items:
        if it.get('mode') != 'other_dir':
            continue
        event = it['entry']
        try:
            mx.append_jsonl(plan['log_path'], {
                'ts': time.strftime('%Y-%m-%d %H:%M:%S'), 'run_id': 'moved', 'action': 'rename',
                'old_path': event['new_path'], 'new_path': it['new_path'],
                'old_basename': mx.path_basename(event['new_path']),
                'new_basename': mx.path_basename(it['new_path']), 'audio_md5': it.get('audio_md5'),
                'old_size': event.get('new_size'), 'new_size': it.get('filesize'), 'status': 'updated',
                'moved': True})
        except OSError as ex:
            result['warnings'].append(tr('Could not write the rename log: {ex}', ex=ex))
            return


def _move_old_files(db_path, applied_items, old_dupes_dir, result, log):
    """Move old duplicate files after a successful commit."""
    con = sqlite3.connect(db_path)
    try:
        refs = {mx.norm_key(r[0]) for r in con.execute("SELECT location FROM track_locations")}
    finally:
        con.close()
    for it in applied_items:
        old_os, new_os = it['old_path_os'], it['new_path_os']
        old_key = mx.norm_key(old_os)
        if old_key == mx.norm_key(new_os) or not os.path.isfile(old_os):
            continue
        if old_key in refs:
            result['warnings'].append(
                tr('old file not moved, the database still refers to it: {old_os}', old_os=old_os))
            continue
        try:
            same = mx.audio_md5_file(old_os)[0] == mx.audio_md5_file(new_os)[0]
        except Exception as ex:
            result['warnings'].append(
                tr('old file not moved, its audio could not be checked: {old_os}: {ex}', old_os=old_os, ex=ex))
            continue
        if not same:
            result['warnings'].append(
                tr('old file not moved, its audio differs from the new one: {old_os}', old_os=old_os))
            continue
        try:
            dst = mx.move_file_to_folder(old_os, old_dupes_dir)
            result['moved_old'].append((old_os, dst))
            log(tr('[OLD FILE MOVED] {old_os} -> {dst}', old_os=old_os, dst=dst))
        except Exception as ex:
            result['warnings'].append(tr('could not move the old file {old_os}: {ex}', old_os=old_os, ex=ex))


def _write_report(plan, result, ts):
    try:
        folder = reports_dir()
        os.makedirs(folder, exist_ok=True)
        path = mx.unique_dest_path(folder, f'update_report_{ts}.txt')
        lines = [tr('Mixxx path update: {time}', time=time.strftime('%d.%m.%Y %H:%M:%S')), '',
                 format_plan(plan), '', format_apply_result(result)]
        with open(path, 'w', encoding='utf-8-sig') as f:
            f.write('\n'.join(lines))
        result['report'] = path
    except Exception as ex:
        result['warnings'].append(tr('could not write the report: {ex}', ex=ex))


def format_apply_result(res):
    lines = []
    lines.append(tr('=== RESULT ==='))
    lines.append(tr('Paths updated: {applied}', applied=res['applied']))
    lines.append(tr('Metadata only: {metadata_only}', metadata_only=res['metadata_only']))
    lines.append(tr('Records deleted (merge/Mixxx duplicates): {deleted}', deleted=res['deleted']))
    if res.get('repaired'):
        lines.append(tr('Missing marks removed: {repaired}', repaired=res['repaired']))
    if res.get('orphans'):
        lines.append(tr('Rows without a track removed: {orphans}', orphans=res['orphans']))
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
