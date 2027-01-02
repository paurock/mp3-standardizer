# -*- coding: utf-8 -*-
"""Short integration tests of key features without the full Mixxx schema."""
import os
import sqlite3
import sys
import tempfile
import unittest
import json as _json

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ['MP3STANDARDIZER_LANG'] = 'en'  # expected texts are in English

from mp3standardizer.core import mixxx as mx
from mp3standardizer.core import updater as up


from unittest import mock


def _make_minimal_db(path):
    """Minimal database: track_locations + library with the full schema for load_db_tracks."""
    con = sqlite3.connect(path)
    con.executescript('''
        CREATE TABLE track_locations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            location TEXT, filename TEXT, directory TEXT,
            filesize INTEGER, fs_deleted INTEGER, needs_verification INTEGER);
        CREATE TABLE library (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            location INTEGER REFERENCES track_locations(id),
            artist TEXT, title TEXT, album TEXT, year TEXT, genre TEXT, tracknumber TEXT,
            comment TEXT, color INTEGER, bpm FLOAT, key TEXT DEFAULT '',
            beats TEXT DEFAULT '', rating INTEGER DEFAULT 0, timesplayed INTEGER DEFAULT 0,
            last_played_at DATETIME, mixxx_deleted INTEGER DEFAULT 0,
            duration FLOAT, bitrate INTEGER, samplerate INTEGER, replaygain FLOAT,
            coverart_hash INTEGER, beats_version TEXT, coverart_source INTEGER, coverart_type INTEGER,
            key_id INTEGER, grouping TEXT, composer TEXT, album_artist TEXT, datetime_added DATETIME,
            played INTEGER DEFAULT 0);
        CREATE TABLE cues (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            track_id INTEGER REFERENCES library(id),
            type INTEGER DEFAULT 0, position INTEGER DEFAULT -1,
            length INTEGER DEFAULT 0, hotcue INTEGER DEFAULT -1,
            label TEXT DEFAULT '', color INTEGER DEFAULT 0);
        CREATE TABLE Playlists (
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT);
        CREATE TABLE PlaylistTracks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            playlist_id INTEGER REFERENCES Playlists(id),
            track_id INTEGER REFERENCES library(id),
            position INTEGER);
        CREATE TABLE crates (
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE NOT NULL);
        CREATE TABLE crate_tracks (
            crate_id INTEGER REFERENCES crates(id),
            track_id INTEGER REFERENCES library(id),
            UNIQUE (crate_id, track_id));
        CREATE TABLE track_analysis (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            track_id INTEGER REFERENCES track_locations(id),
            type TEXT, description TEXT, version TEXT);
    ''')
    con.commit()
    return con


def _insert_track(con, loc_id, lib_id=None, artist='A', title='T', comment=None,
                  color=0, bpm=None, key_='', beats=None, rating=0, timesplayed=0,
                  last_played=None, mixxx_deleted=0, cues=False, playlists=False, crates=False,
                  analysis=False):
    location = mx.to_db_path(f'C:/Music/{title}.mp3')
    directory = mx.path_dirname(location)
    con.execute(
        "INSERT INTO track_locations (id, location, filename, directory, filesize, fs_deleted, needs_verification) "
        "VALUES (?, ?, ?, ?, ?, 0, 0)",
        (loc_id, location, f'{title}.mp3', directory, 1024))
    if lib_id is not None:
        con.execute(
            "INSERT INTO library (id, location, artist, title, comment, color, bpm, key, beats, "
            "rating, timesplayed, mixxx_deleted) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (lib_id, loc_id, artist, title, comment or '', color, bpm, key_, beats or None,
             rating, timesplayed, mixxx_deleted))
    if cues:
        con.execute("INSERT INTO cues (track_id, type, hotcue, label) VALUES (?, 1, 0, 'cue')", (lib_id,))
    if playlists:
        con.execute("INSERT INTO Playlists (id, name) VALUES (1, 'P1')")
        con.execute("INSERT INTO PlaylistTracks (playlist_id, track_id, position) VALUES (1, ?, 0)", (lib_id,))
    if crates:
        con.execute("INSERT INTO crates (id, name) VALUES (1, 'Cr1')")
        con.execute("INSERT INTO crate_tracks (crate_id, track_id) VALUES (1, ?)", (lib_id,))
    if analysis:
        con.execute("INSERT INTO track_analysis (track_id, type, description) VALUES (?, 'bpm', 'analysis')", (loc_id,))
    con.commit()


class QuickIntegrationTests(unittest.TestCase):

    # -------------------------------------------------------------------- clean duplicate → delete_merged

    def test_plain_merged_duplicate(self):
        with tempfile.TemporaryDirectory() as d:
            db = os.path.join(d, 'db.sqlite')
            con = _make_minimal_db(db)
            _insert_track(con, loc_id=10, lib_id=1, artist='A', title='Dub')
            con.close()
            log_path = os.path.join(d, 'log.jsonl')
            with open(log_path, 'w', encoding='utf-8') as f:
                f.write(_json.dumps({'action': 'merged_away', 'old_path': mx.to_db_path('C:/Music/Dub.mp3'),
                                    'merged_into': mx.to_db_path('C:/Music/Original.mp3'),
                                    'old_basename': 'Dub.mp3', 'new_basename': 'Original.mp3',
                                    'audio_md5': 'd41d8cd98f00b204e9800998ecf8427e',
                                    'status': 'merged'}) + '\n')
            plan = up.build_plan(db_path=db, log_path=log_path, scan_library=False)
            del_items = [i for i in plan['items'] if i['status'] == 'delete_merged']
            self.assertEqual(len(del_items), 1, f"Expected 1 delete_merged, got {[i['status'] for i in plan['items']]}")

    # -------------------------------------------------------------------- duplicate with cues → conflict_merge_has_user_data

    def test_merged_with_cues_conflict(self):
        with tempfile.TemporaryDirectory() as d:
            db = os.path.join(d, 'db.sqlite')
            con = _make_minimal_db(db)
            _insert_track(con, loc_id=11, lib_id=2, artist='B', title='WithCue', cues=True)
            con.close()
            log_path = os.path.join(d, 'log.jsonl')
            with open(log_path, 'w', encoding='utf-8') as f:
                f.write(_json.dumps({'action': 'merged_away', 'old_path': mx.to_db_path('C:/Music/WithCue.mp3'),
                                    'merged_into': mx.to_db_path('C:/Music/Original.mp3'), 'status': 'merged'}) + '\n')
            plan = up.build_plan(db_path=db, log_path=log_path, scan_library=False)
            has_user = [i for i in plan['items'] if i['status'] == 'conflict_merge_has_user_data']
            self.assertEqual(len(has_user), 1, f"Expected 1 conflict_merge_has_user_data, got {[i['status'] for i in plan['items']]}")

    # -------------------------------------------------------------------- duplicate with playlists → conflict_merge_has_user_data

    def test_merged_with_playlists_conflict(self):
        with tempfile.TemporaryDirectory() as d:
            db = os.path.join(d, 'db.sqlite')
            con = _make_minimal_db(db)
            _insert_track(con, loc_id=12, lib_id=3, artist='C', title='Pl', playlists=True)
            con.close()
            log_path = os.path.join(d, 'log.jsonl')
            with open(log_path, 'w', encoding='utf-8') as f:
                f.write(_json.dumps({'action': 'merged_away', 'old_path': mx.to_db_path('C:/Music/Pl.mp3'),
                                    'merged_into': mx.to_db_path('C:/Music/Original.mp3'), 'status': 'merged'}) + '\n')
            plan = up.build_plan(db_path=db, log_path=log_path, scan_library=False)
            has_user = [i for i in plan['items'] if i['status'] == 'conflict_merge_has_user_data']
            self.assertEqual(len(has_user), 1)

    # -------------------------------------------------------------------- conflict in the report

    def test_conflict_in_report(self):
        with tempfile.TemporaryDirectory() as d:
            db = os.path.join(d, 'db.sqlite')
            con = _make_minimal_db(db)
            _insert_track(con, loc_id=13, lib_id=4, artist='D', title='Data', comment='important note')
            con.close()
            log_path = os.path.join(d, 'log.jsonl')
            with open(log_path, 'w', encoding='utf-8') as f:
                f.write(_json.dumps({'action': 'merged_away', 'old_path': mx.to_db_path('C:/Music/Data.mp3'),
                                    'merged_into': mx.to_db_path('C:/Music/Original.mp3'), 'status': 'merged'}) + '\n')
            plan = up.build_plan(db_path=db, log_path=log_path, scan_library=False)
            conflicts = [i for i in plan['items'] if i['status'] == 'conflict_merge_has_user_data']
            self.assertEqual(len(conflicts), 1)
            joined = ' '.join(conflicts[0]['details'])
            self.assertIn('user data', joined)
            self.assertIn('comment', joined)

    # -------------------------------------------------------------------- applying a plan twice (idempotency)

    def test_apply_plan_idempotent(self):
        with tempfile.TemporaryDirectory() as d:
            db = os.path.join(d, 'db.sqlite')
            backup_dir = os.path.join(d, 'backup')
            con = _make_minimal_db(db)
            _insert_track(con, loc_id=14, lib_id=5, artist='E', title='Dup2')
            con.close()
            log_path = os.path.join(d, 'log.jsonl')
            with open(log_path, 'w', encoding='utf-8') as f:
                f.write(_json.dumps({'action': 'merged_away', 'old_path': mx.to_db_path('C:/Music/Dup2.mp3'),
                                    'merged_into': mx.to_db_path('C:/Music/Original.mp3'), 'status': 'merged'}) + '\n')
            plan = up.build_plan(db_path=db, log_path=log_path, scan_library=False)
            with mock.patch.object(mx, 'is_mixxx_running', return_value=False):
                res1 = up.apply_plan(plan, backup_dir=backup_dir, log=lambda _m: None)
            self.assertEqual(res1['deleted'], 1)
            plan2 = up.build_plan(db_path=db, log_path=log_path, scan_library=False)
            with mock.patch.object(mx, 'is_mixxx_running', return_value=False):
                res2 = up.apply_plan(plan2, backup_dir=backup_dir, log=lambda _m: None)
            self.assertEqual(res2['deleted'], 0)


    # -------------------------------------------------------------------- protection against a stale deletion plan

    def test_apply_plan_revalidates_user_data_added_after_preview(self):
        mutations = (
            ("bpm", "UPDATE library SET bpm=128 WHERE id=7"),
            ("rating", "UPDATE library SET rating=4 WHERE id=7"),
            ("comment", "UPDATE library SET comment='user note' WHERE id=7"),
            ("edited title", "UPDATE library SET title='Edited after preview' WHERE id=7"),
            ("play history", "UPDATE library SET timesplayed=1 WHERE id=7"),
            ("key", "UPDATE library SET key='Am' WHERE id=7"),
            ("beatgrid", "UPDATE library SET beats='user beatgrid' WHERE id=7"),
            ("last played", "UPDATE library SET last_played_at='2026-12-31 10:00:00' WHERE id=7"),
            ("cue/hotcue", "INSERT INTO cues (track_id, type, hotcue, label) VALUES (7, 1, 0, 'new cue')"),
            ("playlist", "INSERT INTO Playlists (id, name) VALUES (1, 'P1'); INSERT INTO PlaylistTracks (playlist_id, track_id, position) VALUES (1, 7, 0)"),
            ("crate", "INSERT INTO crates (id, name) VALUES (1, 'Cr1'); INSERT INTO crate_tracks (crate_id, track_id) VALUES (1, 7)"),
            ("analysis", "INSERT INTO track_analysis (track_id, type, description) VALUES (20, 'bpm', 'new analysis')"),
        )
        for label, mutation in mutations:
            with self.subTest(user_data=label), tempfile.TemporaryDirectory() as d:
                db = os.path.join(d, 'db.sqlite')
                con = _make_minimal_db(db)
                _insert_track(con, loc_id=20, lib_id=7, title='StalePlan')
                con.close()
                log_path = os.path.join(d, 'log.jsonl')
                with open(log_path, 'w', encoding='utf-8') as f:
                    f.write(_json.dumps({
                        'action': 'merged_away',
                        'old_path': mx.to_db_path('C:/Music/StalePlan.mp3'),
                        'merged_into': mx.to_db_path('C:/Music/Original.mp3'),
                        'status': 'merged',
                    }) + '\n')

                plan = up.build_plan(db_path=db, log_path=log_path, scan_library=False)
                self.assertEqual([i['status'] for i in plan['items']], ['delete_merged'])
                con = sqlite3.connect(db)
                con.executescript(mutation)
                con.commit()
                con.close()

                with mock.patch.object(mx, 'is_mixxx_running', return_value=False):
                    result = up.apply_plan(plan, backup_dir=os.path.join(d, 'backup'), log=lambda _m: None)

                self.assertEqual(result['deleted'], 0)
                self.assertTrue(any('deletion cancelled' in warning for warning in result['warnings']))
                con = sqlite3.connect(db)
                self.assertEqual(con.execute("SELECT COUNT(*) FROM track_locations WHERE id=20").fetchone()[0], 1)
                self.assertEqual(con.execute("SELECT COUNT(*) FROM library WHERE id=7").fetchone()[0], 1)
                con.close()

    # -------------------------------------------------------------------- WAL: pending entries are ignored

    def test_load_log_entries_ignores_pending_merges(self):
        with tempfile.TemporaryDirectory() as d:
            log_path = os.path.join(d, 'log.jsonl')
            with open(log_path, 'w', encoding='utf-8') as f:
                f.write(_json.dumps({'action': 'merged_away', 'old_path': mx.to_db_path('C:/Music/A.mp3'),
                                     'merged_into': mx.to_db_path('C:/Music/B.mp3'), 'status': 'pending'}) + '\n')
                f.write(_json.dumps({'action': 'merged_away', 'old_path': mx.to_db_path('C:/Music/C.mp3'),
                                     'merged_into': mx.to_db_path('C:/Music/D.mp3'), 'status': 'merged'}) + '\n')
            renames, merges = up.load_log_entries(log_path)
            self.assertEqual(len(merges), 1)
            self.assertEqual(merges[0]['old_path'], mx.to_db_path('C:/Music/C.mp3'))

    def test_load_log_entries_ignores_pending_renames(self):
        with tempfile.TemporaryDirectory() as d:
            log_path = os.path.join(d, 'log.jsonl')
            with open(log_path, 'w', encoding='utf-8') as f:
                f.write(_json.dumps({'action': 'rename', 'old_path': mx.to_db_path('C:/Music/A.mp3'),
                                     'new_path': mx.to_db_path('C:/Music/B.mp3'), 'status': 'pending'}) + '\n')
                f.write(_json.dumps({'action': 'rename', 'old_path': mx.to_db_path('C:/Music/C.mp3'),
                                     'new_path': mx.to_db_path('C:/Music/D.mp3'), 'status': 'updated'}) + '\n')
            renames, merges = up.load_log_entries(log_path)
            self.assertEqual(len(renames), 1)
            self.assertEqual(renames[0]['old_path'], mx.to_db_path('C:/Music/C.mp3'))

    def test_build_plan_ignores_pending_merge_entry(self):
        with tempfile.TemporaryDirectory() as d:
            db = os.path.join(d, 'db.sqlite')
            con = _make_minimal_db(db)
            _insert_track(con, loc_id=15, lib_id=6, artist='F', title='PendingDup')
            con.close()
            log_path = os.path.join(d, 'log.jsonl')
            with open(log_path, 'w', encoding='utf-8') as f:
                f.write(_json.dumps({'action': 'merged_away', 'old_path': mx.to_db_path('C:/Music/PendingDup.mp3'),
                                     'merged_into': mx.to_db_path('C:/Music/Original.mp3'),
                                     'status': 'pending'}) + '\n')
            plan = up.build_plan(db_path=db, log_path=log_path, scan_library=False)
            # a pending entry must not cause a deletion or a conflict
            self.assertEqual([i for i in plan['items'] if i['status'] in ('delete_merged', 'conflict_merge_has_user_data')], [])

    # -------------------------------------------------------------------- is_mixxx_running: UNKNOWN

    def test_is_mixxx_running_unknown_on_error(self):
        from mp3standardizer.core import paths
        with mock.patch.object(paths, 'subprocess') as fake_subprocess:
            fake_subprocess.run.side_effect = OSError('tasklist not available')
            with mock.patch.object(paths, 'PLATFORM', 'win32'):
                self.assertIsNone(paths.is_mixxx_running())

    def test_is_mixxx_running_true_and_false_states(self):
        from mp3standardizer.core import paths
        with mock.patch.object(paths, '_windows_mixxx_running', return_value=True):
            with mock.patch.object(paths, 'PLATFORM', 'win32'):
                self.assertIs(paths.is_mixxx_running(), True)
        with mock.patch.object(paths, '_windows_mixxx_running', return_value=False):
            with mock.patch.object(paths, 'PLATFORM', 'win32'):
                self.assertIs(paths.is_mixxx_running(), False)


if __name__ == '__main__':
    unittest.main()
