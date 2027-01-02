# -*- coding: utf-8 -*-
"""Smoke tests of the windows. Skipped without Tkinter or a display."""
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ['MP3STANDARDIZER_LANG'] = 'en'

try:
    import tkinter as tk
    _root = tk.Tk()
    _root.destroy()
except Exception as ex:
    raise unittest.SkipTest(f'no display: {ex}')

from mp3standardizer import i18n  # noqa: E402
from mp3standardizer.core import mixxx as mx  # noqa: E402
from mp3standardizer.core.session import unfinished_sessions  # noqa: E402
from mp3standardizer.ui import pipeline_app, resume, standardizer_app  # noqa: E402
from tests.helpers import make_library, make_mp3  # noqa: E402


class WindowTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.addCleanup(i18n.set_language, 'en')
        self.music = os.path.join(self.dir, 'music')
        os.makedirs(self.music)
        for number in range(3):
            make_mp3(os.path.join(self.music, f'f{number}.mp3'), 'Artist', f'song {number}', number)
        db = os.path.join(self.dir, 'mixxxdb.sqlite')
        make_library(db, mx.to_db_path(self.music), {})
        env = {'MP3STANDARDIZER_DATA_DIR': os.path.join(self.dir, 'data'), 'MIXXX_DB_PATH': db,
               'MIXXX_BACKUP_DIR': os.path.join(self.dir, 'bak')}
        for patcher in (mock.patch.dict(os.environ, env),
                        mock.patch.object(mx, 'is_mixxx_running', return_value=False),
                        mock.patch.object(pipeline_app.messagebox, 'askyesno', return_value=True)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def open_pipeline(self):
        root = tk.Tk()
        app = pipeline_app.PipelineApp(root)
        app.source_type, app.source_folder = 'folder', self.music
        app.online_var.set(False)
        app._rescan_source()
        return root, app

    def wait(self, root, app):
        deadline = time.time() + 20
        while app.running and time.time() < deadline:
            root.update()
            time.sleep(0.01)
        self.assertFalse(app.running)

    def test_language_switch_keeps_the_selection(self):
        root, app = self.open_pipeline()
        app._toggle_row('f1')
        i18n.save_language('ru')
        app._rebuild()
        root.update()
        self.assertEqual(app.next_btn.cget('text'), 'Далее')
        self.assertEqual(app.checked, {'f0', 'f2'})
        app._on_close()

    def test_full_run(self):
        root, app = self.open_pipeline()
        app._start_run()
        self.wait(root, app)
        self.assertEqual(sorted(os.listdir(self.music)), [f'Artist - Song {n}.mp3' for n in range(3)])
        self.assertEqual(unfinished_sessions(), [])
        app._on_close()

    def test_closing_while_working_then_continuing(self):
        root, app = self.open_pipeline()
        app._start_run()
        app._on_close()  # confirmed by the mocked question
        deadline = time.time() + 20
        while not app.closed and time.time() < deadline:
            root.update()
            time.sleep(0.01)
        self.assertTrue(app.closed)
        self.assertEqual(len(unfinished_sessions()), 1)
        root, app = self.open_pipeline()
        with mock.patch.object(resume.messagebox, 'askyesnocancel', return_value=True):
            app.resume_if_interrupted()
        self.wait(root, app)
        self.assertEqual(sorted(os.listdir(self.music)), [f'Artist - Song {n}.mp3' for n in range(3)])
        app._on_close()

    def test_standalone_window(self):
        real = tk.Tk
        seen = []

        def make_root():
            root = real()

            def act():
                buttons = [w for w in _all_widgets(root) if w.winfo_class() in ('TButton', 'TCheckbutton')]
                seen.extend(str(w.cget('text')) for w in buttons)
                next(w for w in buttons if w.cget('text') == 'Look up album / year / genre / cover '
                     'in Deezer and iTunes').invoke()
                next(w for w in buttons if w.cget('text') == 'Standardize').invoke()
            root.after(300, act)
            return root

        def done(*_args, **_kwargs):
            self.shown = True
            root = tk._default_root
            root.after(50, root.destroy)

        with mock.patch.object(tk, 'Tk', make_root), \
                mock.patch('tkinter.messagebox.showinfo', side_effect=done):
            try:
                standardizer_app.run_gui(self.music)
            except tk.TclError:
                pass  # the window was destroyed by the test itself
        self.assertTrue(self.shown)
        self.assertFalse([text for text in seen if 'Mixxx' in text])
        self.assertEqual(sorted(os.listdir(self.music)), [f'Artist - Song {n}.mp3' for n in range(3)])


def _all_widgets(widget):
    for child in widget.winfo_children():
        yield child
        yield from _all_widgets(child)


if __name__ == '__main__':
    unittest.main()
