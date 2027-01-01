# -*- coding: utf-8 -*-
"""Проверка слоёв: ядро импортируется без Tkinter; старые обёртки импортируются."""
import os
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class LayerTests(unittest.TestCase):
    def test_core_does_not_import_tkinter(self):
        code = (
            'import sys\n'
            'import mp3standardizer.core.pipeline\n'
            'import mp3standardizer.core.standardize\n'
            'import mp3standardizer.core.updater\n'
            'import mp3standardizer.core.mixxx\n'
            'import mp3standardizer.core.paths\n'
            'import mp3standardizer.cli\n'
            'print("tkinter" in sys.modules)\n'
        )
        res = subprocess.run([sys.executable, '-c', code], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stdout.strip(), 'False')

    def test_legacy_wrappers_import(self):
        code = (
            'import standardize_names, mixxx_path_updater, mixxx_lib, ui_theme\n'
            'import mp3_pipeline\n'
            'assert callable(mixxx_lib.norm_key)\n'
            'assert callable(standardize_names.process_folder)\n'
            'assert callable(mixxx_path_updater.build_plan)\n'
            'assert callable(mp3_pipeline.run_pipeline)\n'
            'print("ok")\n'
        )
        res = subprocess.run([sys.executable, '-c', code], cwd=ROOT, capture_output=True, text=True)
        if 'No module named \'tkinter\'' in res.stderr:
            self.skipTest('tkinter недоступен')
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stdout.strip(), 'ok')

    def test_legacy_version_flags(self):
        expected_version = __import__('mp3standardizer').__version__
        for script in ('standardize_names.py', 'mixxx_path_updater.py', 'mp3_pipeline.py'):
            res = subprocess.run([sys.executable, os.path.join(ROOT, script), '--version'],
                                 cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, f'{script}: {res.stderr}')
            self.assertIn(expected_version, res.stdout)


if __name__ == '__main__':
    unittest.main()
