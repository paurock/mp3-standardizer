# -*- coding: utf-8 -*-
"""One window per data folder, activation by a second launch, one writer at a time."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ['MP3STANDARDIZER_LANG'] = 'en'

from mp3standardizer.core import instance as ins  # noqa: E402
from mp3standardizer.core import standardize as sd  # noqa: E402
from tests.helpers import make_mp3  # noqa: E402

try:
    import tkinter as tk
    _root = tk.Tk()
    _root.destroy()
    DISPLAY = True
except Exception:
    DISPLAY = False

# The real window; a file named "minimize" in the data folder makes it minimize itself.
WINDOW = '''
import os, sys
sys.path.insert(0, {root!r})
from mp3standardizer.ui import pipeline_app
real = pipeline_app.PipelineApp
class App(real):
    def _poll(self):
        flag = os.path.join(os.environ['MP3STANDARDIZER_DATA_DIR'], 'minimize')
        if os.path.exists(flag):
            os.remove(flag)
            self.root.iconify()
        real._poll(self)
pipeline_app.PipelineApp = App
pipeline_app.run_gui(paths=sys.argv[1:])
'''

HUNG = '''
import sys, time
sys.path.insert(0, {root!r})
from mp3standardizer.core import instance
owner = instance.Instance.acquire()
time.sleep(60)
'''


class InstanceCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        patcher = mock.patch.dict(os.environ, {'MP3STANDARDIZER_DATA_DIR': self.dir})
        patcher.start()
        self.addCleanup(patcher.stop)

    def launch(self, code, *args, data=None):
        env = dict(os.environ, MP3STANDARDIZER_DATA_DIR=data or self.dir,
                   MIXXX_DB_PATH=os.path.join(self.dir, 'none.sqlite'))
        process = subprocess.Popen([sys.executable, '-c', code.format(root=ROOT), *args], env=env)

        def stop():
            if process.poll() is None:
                process.kill()
            process.wait()
        self.addCleanup(stop)
        return process

    def wait_for(self, condition, seconds=30):
        deadline = time.time() + seconds
        while time.time() < deadline:
            value = condition()
            if value:
                return value
            time.sleep(0.1)
        self.fail('timed out')

    def events(self):
        with open(os.path.join(self.dir, 'events.log'), encoding='utf-8') as f:
            return f.read()


class ProtocolTests(InstanceCase):
    def test_second_owner_is_refused_until_the_first_exits(self):
        first = ins.Instance.acquire()
        self.assertIsNone(ins.Instance.acquire())
        self.assertTrue(ins.is_running())
        first.close()
        self.assertFalse(ins.is_running())
        second = ins.Instance.acquire()
        self.assertIsNotNone(second)
        second.close()

    def test_lock_of_a_killed_process_is_free(self):
        process = self.launch(HUNG)
        self.wait_for(ins.is_running)
        process.kill()
        process.wait()
        self.assertFalse(ins.is_running())

    def test_different_data_folders_are_independent(self):
        first = ins.Instance.acquire()
        self.addCleanup(first.close)
        with tempfile.TemporaryDirectory() as other:
            with mock.patch.dict(os.environ, {'MP3STANDARDIZER_DATA_DIR': other}):
                second = ins.Instance.acquire()
                self.assertIsNotNone(second)
                second.close()

    def test_wrong_key_is_ignored(self):
        owner = ins.Instance.acquire()
        self.addCleanup(owner.close)
        with mock.patch.object(ins, '_owner', return_value=dict(ins._owner(), key='wrong')):
            self.assertIsNone(ins.send('activate', wait=0.5))
        self.assertEqual(owner.take_requests(), [])

    def test_unresponsive_owner(self):
        self.launch(HUNG)
        self.wait_for(ins._owner)
        self.assertIsNone(ins.send('activate', wait=0.1))
        self.assertFalse(ins.status()['responding'])
        ins.terminate_owner()
        self.assertFalse(ins.is_running())

    def test_only_one_writer(self):
        music = os.path.join(self.dir, 'music')
        os.makedirs(music)
        make_mp3(os.path.join(music, 'a.mp3'), 'Artist', 'song', 1)
        entered, leave = threading.Event(), threading.Event()

        def hold():
            with ins.work_lock():
                entered.set()
                leave.wait(10)
        thread = threading.Thread(target=hold)
        thread.start()
        entered.wait(10)
        with self.assertRaises(SystemExit):
            sd.process_folder(music, online=False, log=lambda _m: None)
        out = subprocess.run([sys.executable, '-m', 'mp3standardizer.renamer', 'standardize', music, '--no-online'],
                             cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(out.returncode, 1, out.stdout)
        self.assertEqual(os.listdir(music), ['a.mp3'])
        leave.set()
        thread.join()
        sd.process_folder(music, online=False, log=lambda _m: None)
        self.assertEqual(os.listdir(music), ['Artist - Song.mp3'])


class DoctorTests(InstanceCase):
    def test_both_programs_print_the_report(self):
        for module in ('mp3standardizer', 'mp3standardizer.renamer'):
            out = subprocess.run([sys.executable, '-m', module, 'doctor'], cwd=ROOT,
                                 capture_output=True, text=True, encoding='utf-8')
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertIn('Open window:      none', out.stdout)


@unittest.skipUnless(DISPLAY, 'no display')
class WindowTests(InstanceCase):
    def window(self):
        return ins.status().get('window')

    def test_second_launch_shows_the_first_window(self):
        first = self.launch(WINDOW)
        self.wait_for(self.window)
        pid = ins.status()['pid']
        minimized = 0
        for _ in range(10):
            open(os.path.join(self.dir, 'minimize'), 'w').close()
            time.sleep(0.5)
            minimized += self.window() == 'minimized'
            second = self.launch(WINDOW)
            self.assertEqual(second.wait(30), 0)
            # macOS reports any window that fills the screen as zoomed
            shown = ('normal', 'zoomed') if sys.platform == 'darwin' else ('normal',)
            self.wait_for(lambda: self.window() in shown, 5)
            self.assertIsNone(first.poll())
            self.assertEqual(ins.status()['pid'], pid)
        if sys.platform == 'win32':
            self.assertEqual(minimized, 10)
        for event in ('START', 'ALREADY_RUNNING', 'ACTIVATE_SENT', 'ACTIVATE_RECEIVED', 'WINDOW_SHOWN'):
            self.assertIn(event, self.events())
        self.assertNotIn('WINDOW_ERROR', self.events())

    def test_many_launches_at_once_leave_one_window(self):
        processes = [self.launch(WINDOW) for _ in range(5)]
        self.wait_for(lambda: sum(p.poll() is None for p in processes) == 1, 60)
        self.wait_for(self.window)
        self.assertEqual(self.events().count(' START'), 1)

    def test_doctor_reports_the_window(self):
        self.launch(WINDOW)
        self.wait_for(self.window)
        out = subprocess.run([sys.executable, '-m', 'mp3standardizer', 'doctor', '--json'], cwd=ROOT,
                             capture_output=True, text=True, encoding='utf-8')
        info = json.loads(out.stdout)['instance']
        self.assertEqual((info['running'], info['responding'], info['processing']), (True, True, False))

    def test_hung_window_is_not_doubled(self):
        from mp3standardizer.ui import single_instance
        process = self.launch(HUNG)
        self.wait_for(ins._owner)
        with mock.patch.object(ins, 'ANSWER_TIMEOUT', 1.5), \
                mock.patch.object(ins.send, '__defaults__', ((), 0.2)):
            with mock.patch.object(single_instance, 'ask_about_hung', side_effect=['wait', '']) as ask:
                self.assertIsNone(single_instance.start())
                self.assertEqual(ask.call_count, 2)
            self.assertIsNone(process.poll())
            with mock.patch.object(single_instance, 'ask_about_hung', return_value='restart'):
                instance = single_instance.start()
        self.assertIsNotNone(instance)
        instance.close()
        self.assertIn('TERMINATE', self.events())


if __name__ == '__main__':
    unittest.main()
