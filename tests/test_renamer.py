# -*- coding: utf-8 -*-
"""The standalone renamer: no Mixxx code, its own files, the same result."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from mp3standardizer.core import paths, product  # noqa: E402
from mp3standardizer.core import selfupdate as su  # noqa: E402
from tests.helpers import make_mp3  # noqa: E402

MIXXX_MODULES = ('mixxx', 'updater', 'pipeline', 'heal', 'audit')


def run(module, *args, data):
    env = dict(os.environ, MP3STANDARDIZER_DATA_DIR=data, MP3STANDARDIZER_LANG='en',
               MIXXX_DB_PATH=os.path.join(data, 'no-such.sqlite'))
    return subprocess.run([sys.executable, '-m', module, *args], cwd=ROOT, env=env,
                          capture_output=True, text=True, encoding='utf-8')


class RenamerTests(unittest.TestCase):
    def test_does_not_import_mixxx_modules(self):
        code = ('import sys, mp3standardizer.renamer.cli\n'
                'try:\n    import mp3standardizer.renamer.app\n'
                'except ModuleNotFoundError as ex:\n    assert ex.name == "tkinter", ex\n'
                'print([m for m in sys.modules if m.startswith("mp3standardizer")])')
        out = subprocess.run([sys.executable, '-c', code], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        for name in MIXXX_MODULES:
            self.assertNotIn(f"'mp3standardizer.core.{name}'", out.stdout)

    def test_standardizes_without_mixxx(self):
        with tempfile.TemporaryDirectory() as root:
            music = os.path.join(root, 'music')
            os.makedirs(music)
            make_mp3(os.path.join(music, '01_song.mp3'), 'Artist', 'my song', 1)
            args = ('standardize', music, '--no-online', '--json')
            res = run('mp3standardizer.renamer', *args, data=os.path.join(root, 'data'))
            self.assertIn(res.returncode, (0, 3), res.stderr)
            self.assertEqual(os.listdir(music), ['Artist - My Song.mp3'])
            record, = json.loads(res.stdout)['records']
            self.assertFalse(record['outside_library'])
            self.assertNotIn('Mixxx', res.stdout + res.stderr)
            # the full program refuses to work without the Mixxx database
            self.assertEqual(run('mp3standardizer', *args, data=os.path.join(root, 'data')).returncode, 1)

    def test_programs_keep_separate_data(self):
        self.addCleanup(product.activate, product.STANDARDIZER)
        env = os.environ.pop('MP3STANDARDIZER_DATA_DIR', None)
        try:
            full = paths.app_data_dir()
            product.activate(product.RENAMER)
            self.assertNotEqual(full, paths.app_data_dir())
        finally:
            if env is not None:
                os.environ['MP3STANDARDIZER_DATA_DIR'] = env

    def test_each_program_updates_from_its_own_releases(self):
        self.addCleanup(product.activate, product.STANDARDIZER)
        releases = [{'tag_name': tag, 'assets': []} for tag in ('doctor-v9.9.0', 'renamer-v9.0.0', 'v1.5.0', 'renamer-v1.4.0')]

        def latest():
            return su.fetch_latest_release(fetcher=lambda _url, _timeout: releases)['version']
        self.assertEqual(latest(), '1.5.0')
        product.activate(product.RENAMER)
        self.assertEqual(latest(), '9.0.0')
        product.activate(product.DOCTOR)
        self.assertEqual(latest(), '9.9.0')
        product.activate(product.RENAMER)
        self.assertEqual(su.target_asset_name(r'C:\Apps\mp3renamer_gui.exe'), 'mp3renamer_gui.exe')
        self.assertEqual(su.target_asset_name(r'C:\Apps\mp3std_gui.exe'), '')
        product.activate(product.DOCTOR)
        for name in ('mp3doctor_gui.exe', 'mixxx_db_doctor_gui_1.4.0.exe', 'mixxx_db_doctor_gui_1.4.0 (1).exe'):
            self.assertEqual(su.target_asset_name('C:\\Apps\\' + name), 'mp3doctor_gui.exe')


if __name__ == '__main__':
    unittest.main()
