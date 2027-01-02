# -*- coding: utf-8 -*-
"""Catching up the Mixxx database and healing after an interruption or a Mixxx rescan."""
import contextlib
import io
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ['MP3STANDARDIZER_LANG'] = 'en'

from mp3standardizer import cli  # noqa: E402
from mp3standardizer.core import fsutil as fs  # noqa: E402
from mp3standardizer.core import heal  # noqa: E402
from mp3standardizer.core import mixxx as mx  # noqa: E402
from mp3standardizer.core import standardize as sd  # noqa: E402
from mp3standardizer.core import updater as up  # noqa: E402
from mp3standardizer.core.session import RunInterrupted, Session, unfinished_sessions  # noqa: E402
from tests.helpers import audio_md5, make_library, make_mp3  # noqa: E402


class LibraryCase(unittest.TestCase):
    """Music, a Mixxx database that knows it, and isolated application data."""

    TRACKS = {
        'one.mp3': {'cues': [(2, -1), (1, 0), (1, 1)], 'bpm': 120.0, 'playlist': True},
        'two.mp3': {'bpm': 100.0},
        'three.mp3': {},
    }
    NAMES = {'one.mp3': 'Artist - Song One.mp3', 'two.mp3': 'Artist - Song Two.mp3',
             'three.mp3': 'Artist - Song Three.mp3'}

    def setUp(self):
        self.dir = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.root = os.path.join(self.dir, 'lib')
        self.music = os.path.join(self.root, '90s')
        os.makedirs(self.music)
        for number, name in enumerate(self.TRACKS, 1):
            make_mp3(os.path.join(self.music, name), 'Artist', 'song ' + name[:-4], number)
        self.db = os.path.join(self.dir, 'mixxxdb.sqlite')
        make_library(self.db, mx.to_db_path(self.music), self.TRACKS)
        self.sql('UPDATE directories SET directory=?', mx.to_db_path(self.root))
        self.sql('CREATE TABLE LibraryHashes (directory_path TEXT PRIMARY KEY, hash INTEGER)')
        self.sql("UPDATE library SET rating=4, timesplayed=7, comment='mine' WHERE id=1")
        for name in self.TRACKS:
            self.sql('UPDATE track_locations SET filesize=? WHERE filename=?',
                     os.path.getsize(os.path.join(self.music, name)), name)
        env = {'MP3STANDARDIZER_DATA_DIR': os.path.join(self.dir, 'data'), 'MIXXX_DB_PATH': self.db,
               'MIXXX_OLD_DUPES_DIR': os.path.join(self.dir, 'old')}
        self.running = mock.patch.object(mx, 'is_mixxx_running', return_value=False)
        for patcher in (mock.patch.dict(os.environ, env), self.running):
            patcher.start()
            self.addCleanup(patcher.stop)
        os.environ.pop('MIXXX_BACKUP_DIR', None)
        self.log = mx.default_rename_log()

    def sql(self, query, *values):
        con = sqlite3.connect(self.db)
        try:
            rows = con.execute(query, values).fetchall()
            con.commit()
            return rows
        finally:
            con.close()

    def dump(self):
        con = sqlite3.connect(self.db)
        try:
            return '\n'.join(con.iterdump())
        finally:
            con.close()

    def standardize(self, folder=None, **options):
        return sd.process_folder(folder or self.music, online=False, log=lambda _m: None,
                                 library=mx.MixxxLibrary(self.db), **options)

    def update(self):
        return up.apply_plan(up.build_plan(self.db, self.log), log=lambda _m: None)

    def heal(self):
        return heal.heal(heal.diagnose(self.db, self.log))

    def paths(self):
        """{library id: path relative to the library}."""
        root = mx.to_db_path(self.root) + '/'
        return {lib: location.replace(root, '') for lib, location in self.sql(
            'SELECT l.id, t.location FROM library l JOIN track_locations t ON t.id=l.location')}

    def expected(self, folder='90s'):
        return {number: f'{folder}/{name}' for number, name in enumerate(self.NAMES.values(), 1)}

    def assert_user_data_kept(self):
        self.assertEqual(self.sql('SELECT rating, timesplayed, comment, bpm FROM library WHERE id=1'),
                         [(4, 7, 'mine', 120.0)])
        self.assertEqual(self.sql('SELECT COUNT(*) FROM cues WHERE track_id=1 AND type=1'), [(2,)])
        self.assertEqual(self.sql('SELECT track_id FROM PlaylistTracks'), [(1,)])

    def assert_healthy(self):
        diagnosis = heal.diagnose(self.db, self.log)
        self.assertTrue(heal.is_healthy(diagnosis), heal.format_diagnosis(diagnosis))
        before, log_size = self.dump(), os.path.getsize(self.log)
        heal.heal(diagnosis)
        self.assertEqual(self.dump(), before)
        self.assertEqual(os.path.getsize(self.log), log_size)

    def rescan(self, **extra):
        """What Mixxx does to the files it does not know: new rows, the old ones are marked missing."""
        known = {row[0] for row in self.sql('SELECT location FROM track_locations')}
        for location in known:
            if not os.path.exists(mx.from_db_path(location)):
                self.sql('UPDATE track_locations SET fs_deleted=1, needs_verification=1 WHERE location=?', location)
        for folder, _, names in os.walk(self.root):
            self.sql('INSERT OR REPLACE INTO LibraryHashes VALUES (?, 1)', mx.to_db_path(folder))
            for name in names:
                location = mx.to_db_path(os.path.join(folder, name))
                if location in known:
                    continue
                self.sql('INSERT INTO track_locations (location, filename, directory, filesize, fs_deleted, '
                         'needs_verification) VALUES (?, ?, ?, ?, 0, 0)', location, name,
                         mx.to_db_path(folder), os.path.getsize(os.path.join(folder, name)))
                loc_id = self.sql('SELECT id FROM track_locations WHERE location=?', location)[0][0]
                values = dict({'location': loc_id, 'artist': 'x', 'title': name}, **extra)
                self.sql(f"INSERT INTO library ({', '.join(values)}) VALUES ({', '.join('?' * len(values))})",
                         *values.values())
                lib_id = self.sql('SELECT id FROM library WHERE location=?', loc_id)[0][0]
                self.sql('INSERT INTO cues (track_id, type, hotcue) VALUES (?, 2, -1)', lib_id)
                self.sql("INSERT INTO track_analysis (track_id, type) VALUES (?, 'waveform')", loc_id)


class CatchUpTests(LibraryCase):
    def test_library_roots_keep_the_letter_case(self):
        con = sqlite3.connect(self.db)
        con.execute('DELETE FROM directories')
        con.executemany('INSERT INTO directories (directory) VALUES (?)',
                        [('F:\\Music',), ('f:/music/',), ('G:/',)])
        con.commit()
        con.close()
        library = mx.MixxxLibrary(self.db)
        self.addCleanup(library.close)
        self.assertEqual(library.roots(), ['F:/Music/', 'G:/'])

    def test_update_is_idempotent_and_leaves_no_copies(self):
        self.standardize()
        self.assertEqual(self.update()['applied'], 3)
        self.assertEqual(self.paths(), self.expected())
        self.assert_user_data_kept()
        before = self.dump()
        self.assertEqual(up.plan_changes(up.build_plan(self.db, self.log)), 0)
        self.assertEqual(self.dump(), before)
        self.assertEqual([n for n in os.listdir(self.dir) if 'sqlite' in n], ['mixxxdb.sqlite'])

    def test_database_rolled_back_behind_several_runs(self):
        self.standardize()
        old_copy = self.db + '.old'
        shutil.copy(self.db, old_copy)
        self.update()
        for name in self.NAMES.values():  # the second run renames the same files again
            path = os.path.join(self.music, name)
            title = name[:-4].split(' - ')[1]
            number = list(self.NAMES.values()).index(name) + 1
            make_mp3(path, 'Artist', title + ' (mix)', number)
        self.standardize()
        shutil.move(old_copy, self.db)
        self.heal()
        self.assertEqual(self.paths(), {k: v.replace('.mp3', ' (Mix).mp3') for k, v in self.expected().items()})
        self.assert_user_data_kept()
        self.assert_healthy()

    def test_folder_moved_before_the_update(self):
        self.standardize()
        os.makedirs(os.path.join(self.root, '2000s+'))
        os.rename(self.music, os.path.join(self.root, '2000s+', '_90s'))
        self.update()
        self.assertEqual(self.paths(), self.expected('2000s+/_90s'))
        self.assert_user_data_kept()
        self.assert_healthy()

    def test_folder_moved_after_the_update_and_rescanned(self):
        self.standardize()
        self.update()
        os.rename(self.music, os.path.join(self.root, 'C-Block'))
        self.rescan()
        self.heal()
        self.assertEqual(self.paths(), self.expected('C-Block'))
        self.assert_user_data_kept()
        self.assert_healthy()

    def swap_names(self):
        one, two = (os.path.join(self.music, n) for n in ('one.mp3', 'two.mp3'))
        md5 = {p: audio_md5(p) for p in (one, two)}
        os.rename(one, one + '.x')
        os.rename(two, one)
        os.rename(one + '.x', two)
        for old, new in ((one, two), (two, one)):
            fs.append_jsonl(self.log, {
                'action': 'rename', 'status': 'updated', 'old_path': mx.to_db_path(old),
                'new_path': mx.to_db_path(new), 'old_basename': os.path.basename(old),
                'new_basename': os.path.basename(new), 'audio_md5': md5[old],
                'old_size': self.sql('SELECT filesize FROM track_locations WHERE location=?',
                                     mx.to_db_path(old))[0][0],
                'new_size': os.path.getsize(new)})

    def test_names_swapped_between_two_tracks(self):
        make_mp3(os.path.join(self.music, 'two.mp3'), 'Artist', 'a longer title', 2)
        self.sql("UPDATE track_locations SET filesize=? WHERE filename='two.mp3'",
                 os.path.getsize(os.path.join(self.music, 'two.mp3')))
        self.swap_names()
        plan = up.build_plan(self.db, self.log)
        self.assertEqual(up.plan_counts(plan)['conflicts'], 0, up.format_plan(plan))
        self.update()
        self.assertEqual(self.paths(), {1: '90s/two.mp3', 2: '90s/one.mp3', 3: '90s/three.mp3'})
        self.assertEqual(up.plan_changes(up.build_plan(self.db, self.log)), 0)

    def test_swapped_names_are_never_taken_for_duplicates(self):
        self.swap_names()
        self.sql('UPDATE track_locations SET filesize=0')  # no way to tell the files apart
        self.update()
        self.assertEqual(len(self.paths()), 3)

    def test_untouched_track_with_the_same_old_name_is_left_alone(self):
        other = os.path.join(self.root, 'other')
        os.makedirs(other)
        make_mp3(os.path.join(other, 'one.mp3'), 'Somebody', 'Else', 99)
        self.rescan()
        self.standardize()
        self.update()
        self.assertEqual(self.paths()[4], 'other/one.mp3')
        self.assertEqual(self.paths()[1], '90s/Artist - Song One.mp3')

    def test_failed_check_rolls_everything_back(self):
        self.standardize()
        before = self.dump()
        plan = up.build_plan(self.db, self.log)
        with mock.patch.object(up, '_check_integrity', side_effect=['ok', 'broken']):
            with self.assertRaises(RuntimeError):
                up.apply_plan(plan, log=lambda _m: None)
        self.assertEqual(self.dump(), before)

    def test_mixxx_running_or_started_meanwhile(self):
        self.standardize()
        before = self.dump()
        plan = up.build_plan(self.db, self.log)
        for states in ([True], [False, True], [None]):
            with mock.patch.object(mx, 'is_mixxx_running', side_effect=states):
                with self.assertRaises(RuntimeError):
                    up.apply_plan(plan, log=lambda _m: None)
            self.assertEqual(self.dump(), before)
        self.update()
        self.assertEqual(self.paths(), self.expected())

    def test_mixxx_started_during_standardization_stops_the_run(self):
        library = mx.MixxxLibrary(self.db)
        with mock.patch.object(mx, 'is_mixxx_running', side_effect=[False, True]):
            with self.assertRaises(RunInterrupted):
                sd.process_folder(self.music, online=False, log=lambda _m: None, library=library)
        session, = unfinished_sessions()
        self.standardize(session=session)
        self.update()
        self.assertEqual(self.paths(), self.expected())


class RescanTests(LibraryCase):
    def test_rescan_duplicates_are_removed(self):
        self.standardize()
        self.rescan(bpm=121.0)
        self.assertEqual(len(self.paths()), 6)
        before = self.dump()
        diagnosis = heal.diagnose(self.db, self.log)
        self.assertEqual(heal.counts(diagnosis)['database']['delete_auto_duplicate'], 3)
        self.assertEqual(self.dump(), before, 'the check must not change anything')
        heal.heal(diagnosis)
        self.assertEqual(self.paths(), self.expected())
        self.assert_user_data_kept()
        self.assertEqual(self.sql('SELECT COUNT(*) FROM track_locations WHERE fs_deleted OR needs_verification'),
                         [(0,)])
        self.assertEqual(self.sql('SELECT COUNT(*) FROM cues WHERE track_id > 3'), [(0,)])
        self.assertEqual(self.sql('SELECT bpm FROM library WHERE id=3'), [(121.0,)])  # had none of its own
        self.assertEqual(self.sql('SELECT COUNT(*) FROM LibraryHashes WHERE directory_path=?',
                                  mx.to_db_path(self.music)), [(0,)])
        self.assert_healthy()

    def test_user_data_of_a_duplicate_moves_to_the_original(self):
        self.standardize()
        self.rescan()
        dup = self.sql("SELECT l.id FROM library l WHERE title='Artist - Song Three.mp3'")[0][0]
        self.sql('UPDATE library SET rating=5, timesplayed=2, color=255 WHERE id=?', dup)
        self.sql('INSERT INTO cues (track_id, type, hotcue, position) VALUES (?, 1, 0, 5)', dup)
        self.sql("INSERT INTO crates (id, name) VALUES (1, 'New')")
        self.sql('INSERT INTO crate_tracks VALUES (1, ?)', dup)
        self.heal()
        self.assertEqual(self.paths(), self.expected())
        self.assertEqual(self.sql('SELECT rating, timesplayed, color FROM library WHERE id=3'), [(5, 2, 255)])
        self.assertEqual(self.sql('SELECT hotcue FROM cues WHERE track_id=3 AND type=1'), [(0,)])
        self.assertEqual(self.sql('SELECT track_id FROM crate_tracks'), [(3,)])
        self.assert_healthy()

    def test_contradicting_user_data_is_left_to_the_user(self):
        self.standardize()
        self.rescan()
        dup = self.sql("SELECT l.id FROM library l WHERE title='Artist - Song One.mp3'")[0][0]
        self.sql('INSERT INTO cues (track_id, type, hotcue, position) VALUES (?, 1, 0, 777)', dup)
        self.heal()
        self.assertEqual(len(self.paths()), 4)
        self.assert_user_data_kept()
        diagnosis = heal.diagnose(self.db, self.log)
        self.assertFalse(heal.can_heal(diagnosis))
        self.assertEqual(heal.counts(diagnosis)['manual'], 1)

    def test_file_marked_missing_and_orphans(self):
        self.standardize()
        self.update()
        self.sql('UPDATE track_locations SET fs_deleted=1 WHERE id=2')
        self.sql('INSERT INTO cues (track_id, type) VALUES (999, 1)')
        self.heal()
        self.assertEqual(self.sql('SELECT fs_deleted FROM track_locations WHERE id=2'), [(0,)])
        self.assertEqual(self.sql('SELECT COUNT(*) FROM cues WHERE track_id=999'), [(0,)])
        self.assert_healthy()

    def test_quick_check(self):
        self.standardize()
        self.assertTrue(heal.quick_check())
        self.rescan()
        self.heal()
        self.assertFalse(heal.quick_check())


class OpenStepTests(LibraryCase):
    """A log of an old version: 'pending' lines without an ending and no session."""

    def crash(self, **changes):
        """Log and files as if the program was killed right after renaming one.mp3."""
        self.standardize(files=[os.path.join(self.music, 'one.mp3')])
        entries = fs.load_jsonl(self.log)
        os.remove(self.log)
        for entry in entries:
            if entry['status'] == 'pending':
                entry.update(changes)
                fs.append_jsonl(self.log, entry)
        return os.path.join(self.music, 'one.mp3'), os.path.join(self.music, self.NAMES['one.mp3'])

    def test_renamed_but_not_logged(self):
        self.crash()
        self.heal()
        self.assertEqual(self.paths()[1], '90s/Artist - Song One.mp3')
        self.assert_user_data_kept()
        self.assert_healthy()

    def test_not_renamed_yet(self):
        old, new = self.crash()
        os.rename(new, old)
        result = self.heal()
        self.assertEqual(result['steps'], 1)
        self.assertEqual(self.paths()[1], '90s/one.mp3')
        self.assert_healthy()

    def test_renamed_and_then_moved(self):
        _, new = self.crash()
        os.makedirs(os.path.join(self.root, 'new'))
        os.rename(new, os.path.join(self.root, 'new', os.path.basename(new)))
        self.heal()
        self.assertEqual(self.paths()[1], 'new/Artist - Song One.mp3')
        self.assert_healthy()

    def test_vanished_file_is_reported_not_guessed(self):
        _, new = self.crash()
        os.remove(new)
        diagnosis = heal.diagnose(self.db, self.log)
        self.assertEqual(heal.counts(diagnosis)['unclear_steps'], 1)
        self.assertFalse(heal.is_healthy(diagnosis))

    def test_temporary_files(self):
        self.standardize()
        self.update()
        junk = [os.path.join(self.music, n) for n in (fs.TMP_PREFIX + '1_ab', 'Artist - Song Two.mp3.tmp')]
        mine = os.path.join(self.music, 'unknown.mp3.tmp')
        for path in junk + [mine]:
            with open(path, 'wb') as f:
                f.write(b'x')
        self.assertEqual(self.heal()['leftovers'], 2)
        self.assertFalse(any(map(os.path.exists, junk)))
        self.assertTrue(os.path.exists(mine))
        self.assert_healthy()

    def test_healing_is_refused_while_files_are_processed(self):
        session = Session.create('run', ['x.mp3'], self.music, {}, self.dir)
        self.addCleanup(session.release)
        diagnosis = heal.diagnose(self.db, self.log)
        self.assertTrue(diagnosis['active'])
        with self.assertRaises(RuntimeError):
            heal.heal(diagnosis)


class MergeTests(LibraryCase):
    TRACKS = {'a.mp3': {'bpm': 99.0}, 'b.mp3': {'cues': [(1, 0)], 'bpm': 98.0}}

    def setUp(self):
        super().setUp()
        for name, seed in (('a.mp3', 1), ('b.mp3', 2)):
            make_mp3(os.path.join(self.music, name), 'Artist', 'song', seed)

    def run_with(self, decision, same_audio=False, between=None):
        if same_audio:
            make_mp3(os.path.join(self.music, 'b.mp3'), 'Artist', 'song', 1)
        with mock.patch.object(sd, 'file_added_ns', side_effect=lambda p: p):
            self.standardize(conflict_resolver=lambda ctx: decision)
        if between:
            between()
        self.update()

    def test_every_decision(self):
        song = '90s/Artist - Song.mp3'
        for decision, expected in (
                ({'action': 'merge', 'winner': 'current'}, {2: song}),
                ({'action': 'merge', 'winner': 'existing'}, {1: song}),
                ({'action': 'skip'}, {1: song, 2: '90s/b.mp3'})):
            with self.subTest(decision=decision):
                self.setUp()
                self.run_with(decision)
                self.assertEqual(self.paths(), expected)
                self.assertEqual(self.sql('SELECT COUNT(*) FROM cues WHERE track_id NOT IN '
                                          '(SELECT id FROM library)'), [(0,)])
                self.assertEqual(up.plan_changes(up.build_plan(self.db, self.log)), 0)

    def test_keep_both(self):
        self.run_with({'action': 'keep_both'})
        self.assertEqual(len(self.paths()), 2)
        self.assertEqual(len(set(self.paths().values())), 2)

    def test_identical_audio_moves_the_user_data_to_the_winner(self):
        self.run_with({'action': 'merge', 'winner': 'existing'}, same_audio=True)
        self.assertEqual(self.paths(), {1: '90s/Artist - Song.mp3'})
        self.assertEqual(self.sql('SELECT track_id, type FROM cues'), [(1, 1)])

    def test_loser_renamed_by_an_earlier_run_that_was_not_applied(self):
        os.rename(os.path.join(self.music, 'b.mp3'), os.path.join(self.dir, 'b.mp3'))
        self.standardize()                                   # a.mp3 -> Artist - Song.mp3
        os.rename(os.path.join(self.dir, 'b.mp3'), os.path.join(self.music, 'b.mp3'))
        self.standardize(conflict_resolver=lambda ctx: {'action': 'merge', 'winner': 'current'})
        self.update()
        self.assertEqual(self.paths(), {2: '90s/Artist - Song.mp3'})
        self.assertEqual(up.plan_changes(up.build_plan(self.db, self.log)), 0)

    def test_rescan_after_a_merge(self):
        self.run_with({'action': 'merge', 'winner': 'current'}, between=self.rescan)
        self.assertEqual(self.paths(), {2: '90s/Artist - Song.mp3'})
        self.assert_healthy()


class MoreCuesTests(LibraryCase):
    """Both files of a conflict have cues; the one with more is kept automatically."""

    def setUp(self):
        super().setUp()
        make_mp3(os.path.join(self.music, 'two.mp3'), 'Artist', 'song one', 2)  # the same name as one.mp3
        self.sql('INSERT INTO cues (track_id, type, hotcue, position) VALUES (2, 1, 0, 100)')
        self.sql('INSERT INTO PlaylistTracks (playlist_id, track_id, position) VALUES (1, 2, 1)')
        self.sql('UPDATE library SET timesplayed=5 WHERE id=2')
        self.standardize(prefer_cued=True)

    def test_record_with_more_cues_takes_over_playlists_and_play_count(self):
        self.assertEqual(sorted(os.listdir(self.music)), ['Artist - Song One.mp3', 'Artist - Song Three.mp3'])
        self.heal()
        self.assertEqual(self.sql('SELECT id FROM library ORDER BY id'), [(1,), (3,)])
        self.assertEqual(self.sql('SELECT timesplayed FROM library WHERE id=1'), [(12,)])
        self.assertEqual(self.sql('SELECT COUNT(*) FROM cues WHERE track_id=1 AND type=1'), [(2,)])
        self.assertEqual(self.sql('SELECT DISTINCT track_id FROM PlaylistTracks'), [(1,)])
        self.assert_healthy()

    def test_cues_added_to_the_deleted_file_later_are_not_lost(self):
        self.sql('INSERT INTO cues (track_id, type, hotcue, position) VALUES (2, 1, 1, 200)')
        diagnosis = heal.diagnose(self.db, self.log)
        self.assertEqual(heal.counts(diagnosis)['database']['conflicts'], 1)
        heal.heal(diagnosis)
        self.assertEqual(self.sql('SELECT COUNT(*) FROM cues WHERE track_id=2 AND type=1'), [(2,)])


class LaggingDatabaseTests(LibraryCase):
    """A name conflict with a file that an earlier run renamed, before the database was updated."""

    def conflict(self, prepare=lambda: None):
        # the new file has one cue, the renamed one has two
        self.sql('INSERT INTO cues (track_id, type, hotcue, position) VALUES (2, 1, 0, 100)')
        two = os.path.join(self.music, 'two.mp3')
        os.rename(two, os.path.join(self.dir, 'two.mp3'))
        self.standardize()
        make_mp3(two, 'Artist', 'song one', 2)
        prepare()
        asked = []

        def resolver(context):
            asked.append(context)
            return {'action': 'skip'}
        self.standardize(prefer_cued=True, conflict_resolver=resolver, skip_processed=True)
        return len(asked)

    def assert_winner_is_one(self):
        self.assertEqual(audio_md5(os.path.join(self.music, 'Artist - Song One.mp3')), self.one)
        self.heal()
        self.assertEqual(self.paths()[1], '90s/Artist - Song One.mp3')
        self.assertNotIn(2, self.paths())
        self.assertEqual(self.sql('SELECT COUNT(*) FROM cues WHERE track_id=1 AND type=1'), [(2,)])

    def setUp(self):
        super().setUp()
        self.one = audio_md5(os.path.join(self.music, 'one.mp3'))

    def test_cues_are_found_under_the_earlier_path(self):
        self.assertEqual(self.conflict(), 0)
        self.assert_winner_is_one()

    def test_record_added_by_a_rescan_does_not_hide_the_cues(self):
        def rescan():
            folder, name = mx.to_db_path(self.music), 'Artist - Song One.mp3'
            self.sql('UPDATE track_locations SET fs_deleted=1 WHERE id=1')
            self.sql('INSERT INTO track_locations (id, location, filename, directory, filesize, fs_deleted, '
                     'needs_verification) VALUES (9, ?, ?, ?, ?, 0, 0)', f'{folder}/{name}', name, folder,
                     os.path.getsize(os.path.join(self.music, name)))
            self.sql("INSERT INTO library (id, location, artist, title) VALUES (9, 9, 'x', 'y')")
        self.assertEqual(self.conflict(rescan), 0)
        self.assert_winner_is_one()

    def test_unknown_cues_are_not_taken_for_none(self):
        """The file was moved by hand and there is no log: the program must ask."""
        self.sql('INSERT INTO cues (track_id, type, hotcue, position) VALUES (2, 1, 0, 100)')
        os.makedirs(os.path.join(self.root, 'new'))
        target = os.path.join(self.root, 'new', 'Artist - Song One.mp3')
        os.rename(os.path.join(self.music, 'one.mp3'), target)
        self.sql("UPDATE track_locations SET location=replace(location, 'one.mp3', 'Artist - Song One.mp3') WHERE id=1")
        make_mp3(os.path.join(self.root, 'new', 'x.mp3'), 'Artist', 'song one', 2)
        self.sql('UPDATE track_locations SET location=? WHERE id=2',
                 mx.to_db_path(os.path.join(self.root, 'new', 'x.mp3')))
        asked = []
        self.standardize(os.path.join(self.root, 'new'), prefer_cued=True,
                         conflict_resolver=lambda c: asked.append(c) or {'action': 'skip'})
        self.assertEqual(len(asked), 1)
        self.assertEqual(audio_md5(target), self.one)


class OlderVersionMergeTests(LibraryCase):
    """Merges in the log of versions before 1.2.0 do not say that the user confirmed them."""

    def merge(self, winner):
        make_mp3(os.path.join(self.music, 'two.mp3'), 'Artist', 'song one', 2)
        self.sql('INSERT INTO cues (track_id, type, hotcue, position) VALUES (2, 1, 0, 100)')
        order = ['one.mp3', 'two.mp3']
        side = {0: 'existing', 1: 'current'}[order.index(winner)]
        self.standardize(conflict_resolver=lambda _c: {'action': 'merge', 'winner': side})
        with open(self.log, encoding='utf-8') as f:
            lines = [json.loads(line) for line in f]
        with open(self.log, 'w', encoding='utf-8') as f:
            for line in lines:
                for key in ('confirmed', 'cue_preference', 'loser_cues'):
                    line.pop(key, None)
                f.write(json.dumps(line) + '\n')

    def test_record_with_fewer_cues_is_removed(self):
        self.merge('one.mp3')
        self.heal()
        self.assertEqual(sorted(self.paths()), [1, 3])
        self.assert_healthy()

    def test_record_with_more_cues_is_left_to_the_user(self):
        self.merge('two.mp3')
        self.assertGreaterEqual(heal.counts(heal.diagnose(self.db, self.log))['database']['conflicts'], 1)
        self.heal()
        self.assertIn(1, self.paths())


class CommandTests(LibraryCase):
    def command(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = cli.main([*args, '--no-update-check'])
        return code, out.getvalue()

    def test_heal_command(self):
        self.standardize()
        self.rescan()
        before = self.dump()
        code, out = self.command('heal', '--json')
        self.assertEqual((code, json.loads(out)['counts']['database']['update']), (0, 3))
        self.assertEqual(self.dump(), before)
        code, out = self.command('heal', '--apply', '--yes')
        self.assertEqual(code, 0, out)
        self.assertEqual(self.paths(), self.expected())
        code, out = self.command('check-and-heal')
        self.assertIn('nothing to fix', out)

    def test_resume_json_without_runs(self):
        code, out = self.command('resume', '--json')
        self.assertEqual((code, json.loads(out)), (0, {'resumed': False}))


if __name__ == '__main__':
    unittest.main()
