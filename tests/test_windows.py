# -*- coding: utf-8 -*-
"""Smoke tests of the windows. Skipped without Tkinter or a display."""
import os
import shutil
import sqlite3
import sys
import tempfile
import threading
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
from mp3standardizer.core import pipeline  # noqa: E402
from mp3standardizer.core import standardize as sd  # noqa: E402
from mp3standardizer.core.session import unfinished_sessions  # noqa: E402
from mp3standardizer.ui import heal_dialog, pipeline_app, standardizer_app, window_state  # noqa: E402
from tests.helpers import free_windows_in_this_thread, make_library, make_mp3  # noqa: E402


SHOWN = 'normal'
VISIBLE = ('normal', 'zoomed') if sys.platform == 'darwin' else ('normal',)


class WindowTests(unittest.TestCase):
    def setUp(self):
        free_windows_in_this_thread(self)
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
        self.addCleanup(self.close_root, root)
        app = pipeline_app.PipelineApp(root)
        app.source_type, app.source_folder = 'folder', self.music
        app.online_var.set(False)
        app._rescan_source()
        return root, app

    @staticmethod
    def close_root(root):
        try:
            root.destroy()
        except tk.TclError:
            pass  # closed by the test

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
        app.check_state()
        root.update()
        self.assertTrue(app.banner.winfo_manager())
        app.banner_continue.invoke()
        self.wait(root, app)
        self.assertEqual(sorted(os.listdir(self.music)), [f'Artist - Song {n}.mp3' for n in range(3)])
        app._on_close()

    def test_export_of_the_report(self):
        for number, name in enumerate(sorted(os.listdir(self.music)), 1):
            con = sqlite3.connect(os.environ['MIXXX_DB_PATH'])
            con.execute('INSERT INTO track_locations (id, location, filename, directory) VALUES (?, ?, ?, ?)',
                        (number, mx.to_db_path(os.path.join(self.music, name)), name, mx.to_db_path(self.music)))
            con.commit()
            con.close()
        root, app = self.open_pipeline()
        names, database = app.export_names_btn, app.export_database_btn
        self.assertTrue(names.instate(['disabled']) and database.instate(['disabled']))
        release, real = threading.Event(), pipeline.up.build_plan

        def slow_plan(*args, **kwargs):
            release.wait(20)
            return real(*args, **kwargs)

        def save(button):
            target = os.path.join(self.dir, 'report.txt')
            with mock.patch('tkinter.filedialog.asksaveasfilename', return_value=target), \
                    mock.patch('tkinter.messagebox.showinfo'):
                button.invoke()
            with open(target, encoding='utf-8-sig') as f:
                return f.read()
        with mock.patch.object(pipeline.up, 'build_plan', side_effect=slow_plan):
            app._start_run()
            self.assertTrue(names.instate(['disabled']))
            self.pump(root, lambda: app.database_busy)
            # the first stage is finished, the second one is running
            self.assertIn('f0.mp3 -> Artist - Song 0.mp3', save(names))
            self.assertTrue(database.instate(['disabled']))
            release.set()
            self.wait(root, app)
        app._rebuild()  # the buttons work after a change of the language too
        self.assertIn('f0.mp3 -> Artist - Song 0.mp3', save(app.export_names_btn))
        text = save(app.export_database_btn)
        self.assertIn('Paths updated: 3', text)
        self.assertTrue(text.startswith('Mixxx database report'))
        self.assertEqual([n for n in os.listdir(self.dir) if n.startswith('.mp3std_tmp')], [])
        with mock.patch('tkinter.filedialog.asksaveasfilename', return_value=''):
            app.export_database_btn.invoke()  # cancelled
        app._restart()
        app.db_var.set(False)
        app.source_type, app.source_folder = 'folder', self.music
        app._rescan_source()
        app._start_run()
        self.wait(root, app)
        self.assertTrue(app.export_names_btn.instate(['!disabled']) and app.export_database_btn.instate(['disabled']))
        app._on_close()

    def test_window_cannot_be_closed_during_the_database_update(self):
        root, app = self.open_pipeline()
        release, entered = threading.Event(), threading.Event()

        def slow_apply(*_args, **_kwargs):
            entered.set()
            release.wait(20)
            raise RuntimeError('stopped by the test')
        with mock.patch('mp3standardizer.core.pipeline.up.build_plan', side_effect=slow_apply), \
                mock.patch('tkinter.messagebox.showwarning') as warning:
            app._start_run()
            self.pump(root, lambda: entered.is_set() and app.database_busy)
            self.assertEqual(app.final_title_var.get(), 'The Mixxx database is being updated')
            self.assertIn('Do not close', app.final_msg_var.get())
            self.assertTrue(app.stop_btn.instate(['disabled']))
            app._on_close()
            warning.assert_called_once()
            self.assertFalse(app.closed or app.close_requested or app.stop_event.is_set())
            app._rebuild()  # the language can still be changed
            self.assertIn('Do not close', app.final_msg_var.get())
            release.set()
            self.wait(root, app)
        app._restart()
        self.assertIn('The files are ready', app.banner_var.get())  # what the next launch shows too
        self.assertIn('power goes out', warning.call_args[0][1])
        app.banner_continue.invoke()
        self.wait(root, app)
        self.assertEqual(unfinished_sessions(), [])
        app._on_close()
        self.assertTrue(app.closed)

    def pump(self, root, condition, seconds=20):
        deadline = time.time() + seconds
        while not condition() and time.time() < deadline:
            root.update()
            time.sleep(0.01)
        self.assertTrue(condition())

    def test_healing_window(self):
        for name in os.listdir(self.music):  # a database that lags behind the log
            con = sqlite3.connect(os.environ['MIXXX_DB_PATH'])
            con.execute('INSERT INTO track_locations (location, filename, directory) VALUES (?, ?, ?)',
                        (mx.to_db_path(os.path.join(self.music, name)), name, mx.to_db_path(self.music)))
            con.commit()
            con.close()
        sd.process_folder(self.music, online=False, log=lambda _m: None)
        root, app = self.open_pipeline()
        app.check_state()
        self.pump(root, lambda: app.q.empty())
        root.update()
        self.assertFalse(app.banner.winfo_manager())  # the next run updates the database by itself
        app._refresh_banner('steps')
        self.assertTrue(app.banner.winfo_manager())
        self.assertFalse(app.banner_continue.winfo_manager())
        app.banner_heal.invoke()
        dialog = next(w for w in root.winfo_children() if w.winfo_class() == 'Toplevel')
        heal_button = next(w for w in _all_widgets(dialog) if w.winfo_class() == 'TButton'
                           and w.cget('text') == 'Heal')
        text = next(w for w in _all_widgets(dialog) if w.winfo_class() == 'Text')
        self.pump(root, lambda: str(heal_button.cget('state')) == 'normal')
        heal_button.invoke()
        self.pump(root, lambda: 'Healing is finished' in text.get('1.0', 'end'))
        self.assertTrue(heal_dialog.heal.is_healthy(heal_dialog.heal.diagnose()))
        dialog.destroy()
        app._on_close()

    def test_language_can_be_switched_on_any_step(self):
        root, app = self.open_pipeline()
        app.db_var.set(False)

        def switch(code):
            self.assertFalse(app.language.box.instate(['disabled']))
            app.language.box.current([c for c, _ in app.language.languages].index(code))
            app.language.box.event_generate('<<ComboboxSelected>>')
            self.pump(root, lambda: i18n.current_language() == code)
            root.update()
        for step in (1, 2, 3):
            app._show_step(step)
            switch('ru' if step % 2 else 'en')
            self.assertEqual((app.current_step, len(app.checked)), (step, 3))
        app._start_run()
        switch('en')  # during the run
        self.assertEqual(app.current_step, 4)
        self.wait(root, app)
        self.assertEqual(app.final_title_var.get(), 'All done!')
        self.assertEqual(len(os.listdir(self.music)), 3)
        app._toggle_details()
        text = app.details_text.get('1.0', 'end')
        switch('ru')
        self.assertEqual(app.final_title_var.get(), i18n.tr('All done!'))
        self.assertNotEqual(app.final_title_var.get(), 'All done!')
        self.assertEqual((app.details_visible, app.details_text.get('1.0', 'end')), (True, text))
        self.assertEqual(app.next_btn.cget('text'), i18n.tr('Start over'))
        app._on_close()

    def test_conflict_dialog_of_a_minimized_window_is_shown(self):
        make_mp3(os.path.join(self.music, 'f8.mp3'), 'Artist', 'song 1', 8)
        root, app = self.open_pipeline()
        app.db_var.set(False)
        root.update()
        root.iconify()
        root.update()
        if root.state() != 'iconic':
            self.skipTest('the display cannot minimize windows')
        seen, deadline = [], time.time() + 10

        def answer():
            dialog = root.grab_current()
            # macOS animates the restoring
            if dialog is None or (root.state() == 'iconic' and time.time() < deadline):
                root.after(50, answer)
                return
            root.update()
            seen.append((SHOWN if root.state() in VISIBLE else root.state(), bool(dialog.winfo_viewable())))
            next(w for w in _all_widgets(dialog) if w.winfo_class() == 'TButton'
                 and w.cget('text').startswith('Keep both')).invoke()
        root.after(50, answer)
        app._start_run()
        self.wait(root, app)
        self.assertEqual(seen, [(SHOWN, True)])
        self.assertEqual(len(os.listdir(self.music)), 4)
        app._on_close()

    @unittest.skipIf(sys.platform == 'darwin', 'macOS reports any window that fills the screen as zoomed')
    def test_window_is_restored_the_way_it_was(self):
        root, app = self.open_pipeline()
        window_state.remember_state(root)
        for state in ('normal', 'zoomed'):
            try:
                root.state(state)
            except tk.TclError:
                continue  # X11 has no such state
            root.update()
            for _ in range(10):
                root.iconify()
                root.update()
                window_state.bring_to_front(root)
                self.pump(root, lambda: root.state() == state, 5)
        app._on_close()

    def test_stop_button(self):
        root, app = self.open_pipeline()
        app._start_run()
        app.stop_btn.invoke()
        self.wait(root, app)
        self.assertEqual(len(unfinished_sessions()), 1)
        self.assertEqual(app.next_btn.cget('text'), 'Continue from where it stopped')
        app.next_btn.invoke()
        self.wait(root, app)
        self.assertEqual(unfinished_sessions(), [])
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
