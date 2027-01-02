# -*- coding: utf-8 -*-
"""Tests of Windows VERSIONINFO and the updater CLI version."""
import io
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ['MP3STANDARDIZER_LANG'] = 'en'  # expected texts are in English

from mp3standardizer import __version__  # noqa: E402
from mp3standardizer.core.win_version import version_info_text, write_version_file  # noqa: E402
from mp3standardizer.core import selfupdate as su  # noqa: E402


class WindowsVersionInfoTests(unittest.TestCase):
    def test_version_resource_contains_package_version_and_fields(self):
        text = version_info_text('CLI description', 'mp3std_cli', 'mp3std_cli.exe')
        self.assertIn(repr(__version__), text)
        compile(text, '<generated-version-info>', 'exec')
        for field in ('CompanyName', 'FileDescription', 'FileVersion', 'InternalName',
                      'OriginalFilename', 'ProductName', 'ProductVersion', 'LegalCopyright'):
            self.assertIn(field, text)
        self.assertIn('CLI description', text)
        self.assertIn('mp3std_cli.exe', text)

    def test_write_version_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'version.txt')
            result = write_version_file(path, 'GUI description', 'mp3std_gui', 'mp3std_gui.exe')
            self.assertEqual(result, os.path.abspath(path))
            with open(path, 'r', encoding='utf-8') as stream:
                text = stream.read()
            self.assertIn('GUI description', text)
            self.assertIn(__version__, text)

    def test_updater_version_option(self):
        out_buf = io.BytesIO()
        err_buf = io.BytesIO()
        out = io.TextIOWrapper(out_buf, encoding='cp1252', errors='strict')
        err = io.TextIOWrapper(err_buf, encoding='cp1252', errors='strict')
        with mock.patch.object(sys, 'stdout', out), mock.patch.object(sys, 'stderr', err):
            with self.assertRaises(SystemExit) as cm:
                su.run_updater_cli(['--version'])
        self.assertEqual(cm.exception.code, 0)
        out.flush()
        self.assertIn(('mp3std_updater ' + __version__).encode('utf-8'), out_buf.getvalue())

    def test_updater_version_option_with_none_streams(self):
        with mock.patch.object(sys, 'stdout', None), mock.patch.object(sys, 'stderr', None):
            with self.assertRaises(SystemExit) as cm:
                su.run_updater_cli(['--version'])
        self.assertEqual(cm.exception.code, 0)


if __name__ == '__main__':
    unittest.main()
