# -*- coding: utf-8 -*-
"""Tests of cross-platform paths and system checks (mp3standardizer.core.paths)."""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ['MP3STANDARDIZER_LANG'] = 'en'  # expected texts are in English

from mp3standardizer.core import paths  # noqa: E402


class EnvOverrideTests(unittest.TestCase):
    def test_data_dir_override(self):
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.dict(os.environ, {'MP3STANDARDIZER_DATA_DIR': d}):
                self.assertEqual(paths.app_data_dir(), os.path.abspath(d))
                self.assertEqual(paths.settings_path(), os.path.join(os.path.abspath(d), 'settings.json'))
                self.assertEqual(paths.backup_base_dir(), os.path.join(os.path.abspath(d), 'backup'))

    def test_rename_log_override(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, 'my_log.jsonl')
            with mock.patch.dict(os.environ, {'MP3STANDARDIZER_LOG': p}):
                self.assertEqual(paths.default_rename_log(), os.path.abspath(p))

    def test_db_path_override(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, 'mixxxdb.sqlite')
            open(p, 'wb').close()
            with mock.patch.dict(os.environ, {'MIXXX_DB_PATH': p}):
                self.assertEqual(paths.default_mixxx_db(), os.path.abspath(p))

    def test_backup_and_dupes_dirs_override(self):
        with tempfile.TemporaryDirectory() as d:
            b = os.path.join(d, 'bak')
            o = os.path.join(d, 'old')
            with mock.patch.dict(os.environ, {'MIXXX_BACKUP_DIR': b, 'MIXXX_OLD_DUPES_DIR': o}):
                self.assertEqual(paths.default_db_backup_dir(), os.path.abspath(b))
                self.assertEqual(paths.default_old_dupes_dir(), os.path.abspath(o))

    def test_win32_defaults(self):
        env = {k: v for k, v in os.environ.items()
               if k not in ('MP3STANDARDIZER_DATA_DIR', 'MP3STANDARDIZER_LOG', 'MIXXX_DB_PATH',
                            'MIXXX_BACKUP_DIR', 'MIXXX_OLD_DUPES_DIR', 'LOCALAPPDATA')}
        with mock.patch.dict(os.environ, env, clear=True):
            with mock.patch.object(paths, 'PLATFORM', 'win32'):
                with mock.patch.object(paths, '_home', return_value=r'C:\Users\DJ'):
                    self.assertEqual(paths.default_mixxx_db(), os.path.join(r'C:\Users\DJ', 'AppData', 'Local', 'Mixxx', 'mixxxdb.sqlite'))
                    self.assertEqual(paths.default_rename_log(), os.path.join(r'C:\Users\DJ', 'AppData', 'Local', 'MP3Standardizer', 'rename_log.jsonl'))
                    self.assertEqual(paths.default_db_backup_dir(), os.path.join(r'C:\Users\DJ', 'Desktop', 'MixxxDB_backup'))

    def test_linux_defaults(self):
        env = {k: v for k, v in os.environ.items()
               if k not in ('XDG_DATA_HOME', 'MP3STANDARDIZER_DATA_DIR', 'MP3STANDARDIZER_LOG', 'MIXXX_DB_PATH',
                            'MIXXX_BACKUP_DIR', 'MIXXX_OLD_DUPES_DIR')}
        with mock.patch.dict(os.environ, env, clear=True):
            with mock.patch.object(paths, 'PLATFORM', 'linux'):
                with mock.patch.object(paths, '_home', return_value='/home/dj'):
                    self.assertEqual(os.path.normpath(paths.default_mixxx_db()),
                                     os.path.normpath('/home/dj/.mixxx/mixxxdb.sqlite'))
                    self.assertEqual(os.path.normpath(paths.default_rename_log()),
                                     os.path.normpath('/home/dj/.local/share/MP3Standardizer/rename_log.jsonl'))
                    self.assertEqual(os.path.basename(paths.default_db_backup_dir()), 'MixxxDB_backup')

    def test_macos_defaults(self):
        env = {k: v for k, v in os.environ.items()
               if k not in ('MP3STANDARDIZER_DATA_DIR', 'MP3STANDARDIZER_LOG', 'MIXXX_DB_PATH',
                            'MIXXX_BACKUP_DIR', 'MIXXX_OLD_DUPES_DIR')}
        with mock.patch.dict(os.environ, env, clear=True):
            with mock.patch.object(paths, 'PLATFORM', 'darwin'):
                with mock.patch.object(paths, '_home', return_value='/Users/dj'):
                    self.assertEqual(os.path.normpath(paths.default_mixxx_db()),
                                     os.path.normpath('/Users/dj/Library/Application Support/Mixxx/mixxxdb.sqlite'))
                    self.assertEqual(os.path.normpath(paths.default_rename_log()),
                                     os.path.normpath('/Users/dj/Library/Application Support/MP3Standardizer/rename_log.jsonl'))
                    self.assertEqual(os.path.normpath(paths.default_db_backup_dir()),
                                     os.path.normpath('/Users/dj/Desktop/MixxxDB_backup'))


class HelpersTests(unittest.TestCase):
    def test_file_added_ns_returns_value(self):
        with tempfile.NamedTemporaryFile() as f:
            self.assertGreater(paths.file_added_ns(f.name), 0)
            self.assertEqual(paths.file_added_ns(f.name + '_missing'), 0)

    def test_is_mixxx_name(self):
        self.assertTrue(paths._is_mixxx_name('mixxx'))
        self.assertTrue(paths._is_mixxx_name('C:\\Program Files\\Mixxx\\mixxx.exe'))
        self.assertTrue(paths._is_mixxx_name('/usr/bin/mixxx'))
        self.assertFalse(paths._is_mixxx_name('python'))
        self.assertFalse(paths._is_mixxx_name(''))


if __name__ == '__main__':
    unittest.main()
