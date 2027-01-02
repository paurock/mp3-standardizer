# -*- coding: utf-8 -*-
"""Estimate of the remaining time."""
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ['MP3STANDARDIZER_LANG'] = 'en'

from mp3standardizer.core import standardize as sd  # noqa: E402
from mp3standardizer.core.eta import RunClock, format_clock, format_duration  # noqa: E402
from tests.helpers import make_mp3  # noqa: E402


class ClockTests(unittest.TestCase):
    def setUp(self):
        self.now = 0.0
        self.clock = RunClock(lambda: self.now)

    def work(self, left, files, seconds):
        for _ in range(files):
            self.clock.update(left)
            self.now += seconds
            left -= 1
        self.clock.update(left)
        return left

    def test_skipped_files_do_not_spoil_the_estimate(self):
        for _ in range(1800):  # files of an earlier run: an instant each
            self.clock.update(1000)
            self.now += 0.01
        self.assertIsNone(self.clock.remaining())
        left = self.work(1000, 20, 3)
        # the skipped files are before the first point that changes the number of files left
        self.assertAlmostEqual(self.clock.remaining() / (left * 3), 1, delta=0.35)
        left = self.work(left, 100, 3)
        self.assertAlmostEqual(self.clock.remaining() / (left * 3), 1, delta=0.01)

    def test_waiting_for_the_user_does_not_count(self):
        left = self.work(500, 30, 2)
        self.now += 1800
        self.clock.pause(1800)
        left = self.work(left, 10, 2)
        self.assertAlmostEqual(self.clock.remaining(), left * 2, delta=2)

    def test_estimate_follows_the_current_speed(self):
        left = self.work(1000, 100, 1)
        left = self.work(left, 100, 5)
        self.assertAlmostEqual(self.clock.remaining(), left * 5, delta=5)

    def test_time_goes_down_during_a_file_but_not_below_the_other_files(self):
        left = self.work(100, 20, 10)
        before = self.clock.remaining()
        self.now += 4
        self.assertAlmostEqual(self.clock.remaining(), before - 4)
        self.now += 400
        self.assertAlmostEqual(self.clock.remaining(), (left - 1) * 10)

    def test_text(self):
        self.assertEqual([format_duration(s) for s in (10, 150, 3900)], ['less than a minute', '3 min', '1 h 5 min'])
        self.assertIn('being estimated', format_clock(self.clock))
        self.work(130, 10, 30)
        self.assertEqual(format_clock(self.clock), 'Passed: 5 min. Left: about 1 h 0 min (about 1 h 5 min in total).')


class WorkLeftTests(unittest.TestCase):
    def test_files_of_an_earlier_run_are_not_counted_as_work(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        music = os.path.join(folder, 'music')
        os.makedirs(music)
        with mock.patch.dict(os.environ, {'MP3STANDARDIZER_DATA_DIR': os.path.join(folder, 'data')}):
            for number in range(3):
                make_mp3(os.path.join(music, f'a{number}.mp3'), 'Artist', f'a {number}', number)
            sd.process_folder(music, online=False, log=lambda _m: None)
            for number in range(2):
                make_mp3(os.path.join(music, f'b{number}.mp3'), 'Artist', f'b {number}', 10 + number)
            states = []
            sd.process_folder(music, online=False, log=lambda _m: None, skip_processed=True, observer=states.append)
        self.assertEqual(len(states), 5)
        self.assertEqual(states[0]['work_left'], 2)
        self.assertEqual(sorted({s['work_left'] for s in states}), [1, 2])


if __name__ == '__main__':
    unittest.main()
