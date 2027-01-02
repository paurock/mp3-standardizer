# -*- coding: utf-8 -*-
"""Mixxx DB Doctor: the database against the files without the log, and the separate program."""
import json
import os
import shutil
import subprocess
import sys
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ['MP3STANDARDIZER_LANG'] = 'en'

from mp3standardizer.core import fsutil as fs  # noqa: E402
from mp3standardizer.core import heal, instance, paths, product  # noqa: E402
from mp3standardizer.core import mixxx as mx  # noqa: E402
from tests import test_heal  # noqa: E402
from tests.helpers import free_windows_in_this_thread, make_mp3  # noqa: E402


class AuditTests(test_heal.LibraryCase):
    def counts(self, **options):
        return heal.counts(heal.diagnose(self.db, self.log, **options))

    def move(self, name, folder):
        target = os.path.join(self.root, folder)
        os.makedirs(target, exist_ok=True)
        shutil.move(os.path.join(self.music, name), os.path.join(target, name))

    def test_healthy_library(self):
        self.assertTrue(heal.is_healthy(heal.diagnose(self.db, self.log)))
        self.assertFalse(os.path.exists(self.log))

    def test_file_moved_by_hand(self):
        self.move('one.mp3', 'Moved')
        titles = self.sql('SELECT id, artist, title FROM library')
        self.assertEqual(self.counts()['moved'], 1)
        self.heal()
        self.assertEqual(self.paths()[1], 'Moved/one.mp3')
        self.assert_user_data_kept()
        self.assertEqual(self.sql('SELECT id, artist, title FROM library'), titles)
        before = self.dump()
        self.assertTrue(heal.is_healthy(heal.diagnose(self.db, self.log)))
        self.heal()
        self.assertEqual(self.dump(), before)
        # it was only moved, so a later run still standardizes it
        self.standardize(os.path.join(self.root, 'Moved'), skip_processed=True)
        self.assertEqual(os.listdir(os.path.join(self.root, 'Moved')), ['Artist - Song One.mp3'])

    def test_file_moved_by_hand_and_rescanned_by_mixxx(self):
        self.move('one.mp3', 'Moved')
        folder = mx.to_db_path(os.path.join(self.root, 'Moved'))
        self.sql('UPDATE track_locations SET fs_deleted=1 WHERE id=1')
        self.sql('INSERT INTO track_locations (id, location, filename, directory, filesize, fs_deleted, '
                 'needs_verification) VALUES (9, ?, ?, ?, ?, 0, 0)', folder + '/one.mp3', 'one.mp3', folder,
                 os.path.getsize(os.path.join(self.root, 'Moved', 'one.mp3')))
        self.sql("INSERT INTO library (id, location, artist, title) VALUES (9, 9, 'x', 'y')")
        self.heal()
        self.assertEqual(self.paths()[1], 'Moved/one.mp3')
        self.assertEqual(self.sql('SELECT COUNT(*) FROM library'), [(3,)])
        self.assert_user_data_kept()

    def test_two_possible_places_are_not_guessed(self):
        self.move('one.mp3', 'A')
        os.makedirs(os.path.join(self.root, 'B'))
        shutil.copy(os.path.join(self.root, 'A', 'one.mp3'), os.path.join(self.root, 'B'))
        before = self.dump()
        numbers = self.counts()
        self.assertEqual((numbers['moved'], numbers['missing'], numbers['not_in_database']), (0, 1, 2))
        self.heal()
        self.assertEqual(self.dump(), before)

    def test_missing_file_and_unavailable_drive(self):
        os.remove(os.path.join(self.music, 'two.mp3'))
        self.assertEqual(self.counts()['missing'], 1)
        os.rename(self.root, self.root + ' off')
        numbers = self.counts()
        self.assertEqual((numbers['missing'], numbers['offline']), (0, 3))

    def test_deep_check_finds_damaged_files(self):
        with open(os.path.join(self.music, 'bad.mp3'), 'wb') as f:
            f.write(b'\0' * 5000)
        self.assertEqual(self.counts()['damaged'], 0)
        frame = b'\xff\xfb\x90\x00' + bytes(413)
        with open(os.path.join(self.music, 'good.mp3'), 'wb') as f:
            f.write(frame * 4)
        damaged = heal.diagnose(self.db, self.log, deep=True)['library']['damaged']
        self.assertTrue([p for p in damaged if 'bad.mp3' in p])
        self.assertFalse([p for p in damaged if 'good.mp3' in p])

    def replace_file(self, old, new, artist='Artist', title='Song One', seconds=10):
        """The track is now another file: other name, size and sound data."""
        os.remove(os.path.join(self.music, old))
        make_mp3(os.path.join(self.music, new), artist, title, 77, kbps=192, seconds=seconds)

    def set_track(self, artist, title, duration):
        self.sql('UPDATE library SET artist=?, title=?, duration=? WHERE id=1', artist, title, duration)
        self.sql('UPDATE track_locations SET fs_deleted=1 WHERE id=1')

    def test_lost_track_is_found_by_artist_title_and_length(self):
        for artist, title, new_artist, new_title, name in (
                ('Artist feat. Guest', 'Song One (Original Mix)', 'Artist', 'Song One', 'Artist - Song One.mp3'),
                ('Kino', 'Gruppa krovi', '\u041a\u0438\u043d\u043e', '\u0413\u0440\u0443\u043f\u043f\u0430 '
                 '\u043a\u0440\u043e\u0432\u0438', '\u041a\u0438\u043d\u043e - \u0413\u0440\u0443\u043f\u043f\u0430 '
                 '\u043a\u0440\u043e\u0432\u0438.mp3')):
            with self.subTest(title=title):
                self.tearDown()
                self.doCleanups()
                self.setUp()
                self.set_track(artist, title, 10.4)
                self.replace_file('one.mp3', name, new_artist, new_title)
                found = self.counts()
                self.assertEqual((found['renamed'], found['missing'], found['database']['update']), (1, 0, 1))
                self.heal()
                self.assertEqual(self.paths()[1], '90s/' + name)
                self.assert_user_data_kept()
                self.assertEqual(self.sql('SELECT title FROM library WHERE id=1'), [(title,)])
                self.assertEqual(self.sql('SELECT fs_deleted FROM track_locations WHERE id=1'), [(0,)])
                before = self.dump()
                self.assertTrue(heal.is_healthy(heal.diagnose(self.db, self.log)))
                self.heal()
                self.assertEqual(self.dump(), before)

    def test_lost_track_that_mixxx_has_added_again(self):
        self.set_track('Artist', 'Song One', 10.0)
        self.replace_file('one.mp3', 'new.mp3')
        folder = mx.to_db_path(self.music)
        self.sql('INSERT INTO track_locations (id, location, filename, directory, filesize, fs_deleted, '
                 'needs_verification) VALUES (9, ?, ?, ?, ?, 0, 0)', folder + '/new.mp3', 'new.mp3', folder,
                 os.path.getsize(os.path.join(self.music, 'new.mp3')))
        self.sql("INSERT INTO library (id, location, artist, title, duration) VALUES (9, 9, 'Artist', 'Song One', 10.0)")
        self.heal()
        self.assertEqual(self.paths()[1], '90s/new.mp3')
        self.assertNotIn(9, self.paths())
        self.assert_user_data_kept()
        self.assertTrue(heal.is_healthy(heal.diagnose(self.db, self.log)))

    def test_lost_track_after_a_logged_rename(self):
        """The log knows the new name, but the file was replaced by another copy since then."""
        self.standardize()
        self.sql('UPDATE library SET duration=10.0, artist=?, title=? WHERE id=1', 'Artist', 'Song One')
        os.remove(os.path.join(self.music, 'Artist - Song One.mp3'))
        make_mp3(os.path.join(self.music, 'Artist - Song One (new).mp3'), 'Artist', 'Song One', 78, kbps=192)
        self.heal()
        self.assertEqual(self.paths()[1], '90s/Artist - Song One (new).mp3')
        self.assert_user_data_kept()
        self.assertTrue(heal.is_healthy(heal.diagnose(self.db, self.log)))

    def test_doubtful_matches_are_only_listed(self):
        self.set_track('Artist', 'Song One', 10.0)
        self.replace_file('one.mp3', 'Artist - Song One.mp3', seconds=20)       # another length
        shutil.copy(os.path.join(self.music, 'two.mp3'), os.path.join(self.music, 'Artist - Song One (Remix).mp3'))
        diagnosis = heal.diagnose(self.db, self.log)
        self.assertEqual(heal.counts(diagnosis)['missing'], 1)
        self.assertIn('check it yourself: ' + os.path.join(self.music, 'Artist - Song One.mp3'),
                      heal.format_diagnosis(diagnosis))
        before = self.dump()
        self.heal()
        self.assertEqual(self.dump(), before)
        # two equal candidates: the program does not choose
        for name in ('a.mp3', 'b.mp3'):
            make_mp3(os.path.join(self.music, name), 'Artist', 'Song One', name, kbps=192)
        self.sql("UPDATE library SET title='Song One' WHERE id=1")
        for name in ('a.mp3', 'b.mp3'):
            os.rename(os.path.join(self.music, name), os.path.join(self.music, 'Song One ' + name))
        self.assertEqual(self.counts()['missing'], 1)

    def test_copies_in_two_folders_keep_their_records(self):
        """The file was standardized elsewhere, and its copies are in two library folders."""
        source, other = os.path.join(self.dir, 'source'), os.path.join(self.root, 'Set')
        os.makedirs(source)
        os.makedirs(other)
        make_mp3(os.path.join(source, 'Raw - Name.mp3'), 'Raw', 'name', 91)
        self.standardize(source)
        for folder in (self.music, other):
            shutil.copy(os.path.join(source, 'Raw - Name.mp3'), folder)
        for number, folder in ((21, self.music), (22, other)):
            self.sql('INSERT INTO track_locations (id, location, filename, directory, filesize, fs_deleted, '
                     'needs_verification) VALUES (?, ?, ?, ?, ?, 0, 0)', number, mx.to_db_path(folder) + '/Raw - Name.mp3',
                     'Raw - Name.mp3', mx.to_db_path(folder), os.path.getsize(os.path.join(folder, 'Raw - Name.mp3')))
            self.sql("INSERT INTO library (id, location, artist, title) VALUES (?, ?, 'Raw', 'Name')", number, number)
        shutil.rmtree(source)
        for _ in range(2):
            self.heal()
            self.assertEqual((self.paths()[21], self.paths()[22]), ('90s/Raw - Name.mp3', 'Set/Raw - Name.mp3'))

    def test_two_files_that_differ_only_in_letter_case(self):
        make_mp3(os.path.join(self.music, 'ONE.mp3'), 'Other', 'Other', 55)
        if len(os.listdir(self.music)) == 3:
            self.skipTest('this disk ignores the letter case')
        self.sql('UPDATE track_locations SET fs_deleted=1 WHERE id=1')
        self.heal()
        self.assertEqual(self.paths()[1], '90s/one.mp3')
        self.assertEqual(self.sql('SELECT fs_deleted FROM track_locations WHERE id=1'), [(0,)])

    def test_letter_case_of_a_track_marked_as_missing(self):
        self.sql('UPDATE track_locations SET fs_deleted=1 WHERE id=1')
        os.rename(os.path.join(self.music, 'one.mp3'), os.path.join(self.music, 'tmp'))
        os.rename(os.path.join(self.music, 'tmp'), os.path.join(self.music, 'ONE.mp3'))
        self.heal()
        self.assertEqual(self.paths()[1], '90s/ONE.mp3')
        self.assertTrue(heal.is_healthy(heal.diagnose(self.db, self.log)))


class SharedLogTests(test_heal.LibraryCase):
    def test_files_renamed_by_the_standalone_renamer(self):
        """MP3 Renamer first, Mixxx DB Doctor second: the same result as with MP3 Standardizer."""
        base = os.path.join(self.dir, 'apps')
        variables = {'LOCALAPPDATA': base, 'XDG_DATA_HOME': base, 'HOME': base, 'USERPROFILE': base}
        with mock.patch.dict(os.environ, variables):
            del os.environ['MP3STANDARDIZER_DATA_DIR']
            self.addCleanup(product.activate, product.STANDARDIZER)
            product.activate(product.RENAMER)
            from mp3standardizer.core import standardize
            standardize.process_folder(self.music, online=False, log=lambda _m: None)
            renamer_log = paths.default_rename_log()
            size = os.path.getsize(renamer_log)
            product.activate(product.DOCTOR)
            self.assertEqual(heal.counts(heal.diagnose(self.db))['database']['update'], 3)
            heal.heal(heal.diagnose(self.db))
            self.assertTrue(heal.is_healthy(heal.diagnose(self.db)))
            self.assertEqual(os.path.getsize(renamer_log), size)
        self.assertEqual(self.paths(), self.expected())
        self.assert_user_data_kept()

    def test_logs_are_read_in_the_order_of_time(self):
        logs = [os.path.join(self.dir, name) for name in ('main.jsonl', 'other.jsonl')]
        for path, rows in zip(logs, ([('2027-01-01 10:00:00', 1), ('', 2), ('2027-01-03 10:00:00', 4)],
                                     [('2027-01-02 10:00:00', 3)])):
            for ts, number in rows:
                fs.append_jsonl(path, {'ts': ts, 'n': number})
        fs.append_jsonl(logs[1], {'ts': '2027-01-04 10:00:00', 'status': 'pending', 'n': 5})
        with mock.patch.object(paths, 'other_rename_logs', return_value=logs[1:]):
            self.assertEqual([e['n'] for e in fs.load_logs(logs[0])], [1, 2, 3, 4])


class ProgramTests(test_heal.LibraryCase):
    def run_doctor(self, *args):
        return subprocess.run([sys.executable, '-m', 'mp3standardizer.doctor', *args], cwd=ROOT,
                              capture_output=True, text=True, encoding='utf-8')

    def test_command_line(self):
        self.standardize()
        out = self.run_doctor('check', '--json')
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(json.loads(out.stdout)['counts']['database']['update'], 3)
        self.assertEqual(self.paths()[1], '90s/one.mp3')
        self.assertEqual(self.run_doctor('check', '--apply').returncode, 2)
        out = self.run_doctor('heal', '--apply', '--yes')
        self.assertEqual(out.returncode, 0, out.stderr + out.stdout)
        self.assertEqual(self.paths(), self.expected())
        self.assertIn('Everything is in order', self.run_doctor('check').stdout)
        self.assertTrue(self.run_doctor('info').stdout.startswith('mixxxdoctor '))

    def test_works_beside_the_window_of_the_standardizer(self):
        self.addCleanup(product.activate, product.STANDARDIZER)
        standardizer = instance.Instance.acquire()
        self.addCleanup(standardizer.lock.release)
        log, settings = paths.default_rename_log(), paths.settings_path()
        product.activate(product.DOCTOR)
        self.assertFalse(instance.is_running())
        doctor = instance.Instance.acquire()
        self.assertIsNotNone(doctor)
        doctor.close()
        self.assertEqual(paths.default_rename_log(), log)
        self.assertNotEqual(paths.settings_path(), settings)

    def test_old_version_blocks_changes(self):
        with mock.patch.object(instance, 'is_running', return_value=False), \
                mock.patch.object(paths, 'count_processes', return_value=2), \
                mock.patch.dict(os.environ):
            del os.environ['MP3STANDARDIZER_DATA_DIR']
            os.environ.update(LOCALAPPDATA=self.dir, XDG_DATA_HOME=self.dir, HOME=self.dir)
            self.assertTrue(heal.diagnose(self.db, self.log)['active'])
            with self.assertRaises(SystemExit):
                with instance.work_lock():
                    pass
        with mock.patch.object(instance, 'is_running', return_value=True), \
                mock.patch.object(paths, 'count_processes', return_value=2), mock.patch.dict(os.environ):
            del os.environ['MP3STANDARDIZER_DATA_DIR']
            self.assertFalse(instance.old_version_running())

    def test_window(self):
        free_windows_in_this_thread(self)
        try:
            import tkinter as tk
            tk.Tk().destroy()
        except Exception as ex:
            self.skipTest(f'no display: {ex}')
        from mp3standardizer.ui import doctor_app
        self.addCleanup(product.activate, product.STANDARDIZER)
        self.standardize()
        real, seen = tk.Tk, []

        def make_root():
            root = real()
            deadline = time.time() + 20

            def step():
                panel = root._heal_panel
                if time.time() > deadline:
                    root.destroy()
                elif panel.busy:
                    root.after(50, step)
                elif not seen:
                    seen.append('checked')
                    panel.heal_button.invoke()
                    root.after(50, step)
                else:
                    seen.append('healed')
                    panel.close_button.invoke()
            root.after(300, step)
            return root
        with mock.patch.object(tk, 'Tk', make_root):
            doctor_app.run_gui()
        self.assertEqual(seen, ['checked', 'healed'])
        self.assertEqual(self.paths(), self.expected())


if __name__ == '__main__':
    unittest.main()
