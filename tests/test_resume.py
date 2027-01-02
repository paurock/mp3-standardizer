# -*- coding: utf-8 -*-
"""An interrupted run must continue from the same file and give the same result."""
import errno
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ['MP3STANDARDIZER_LANG'] = 'en'

from mp3standardizer.core import fsutil as fs  # noqa: E402
from mp3standardizer.core import standardize as sd  # noqa: E402
from mp3standardizer.core.session import RunInterrupted, Session, unfinished_sessions  # noqa: E402
from tests.helpers import audio_md5, make_library, make_mp3  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Kills the process (no cleanup code runs, like a power cut) at step number KILL_AT.
WORKER = '''
import json, os, sys
sys.path.insert(0, {root!r})
from mp3standardizer.core import fsutil as fs, mixxx as mx, session as ses, standardize as sd
mx.is_mixxx_running = lambda: False
folder, db, kill_at, resume = sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4] == '1'
steps = 0
def killing(func):
    def wrapper(*args, **kwargs):
        global steps
        for moment in range(2):
            steps += 1
            if steps == kill_at:
                os._exit(77)
            if moment == 0:
                result = func(*args, **kwargs)
        return result
    return wrapper
fs.append_jsonl = killing(fs.append_jsonl)
os.replace, os.rename, os.remove = killing(os.replace), killing(os.rename), killing(os.remove)
options = dict(log=lambda m: None, library=mx.MixxxLibrary(db))
if resume:
    sessions = ses.unfinished_sessions()
    if sessions:
        sd.process_folder('', session=sessions[0], **options)
        sys.exit(0)
    if os.environ.get('STARTED'):
        sys.exit(0)
sd.process_folder(folder, files=[os.path.join(folder, n) for n in ('b_1.mp3', 'a_2.mp3', 'c_3.mp3', 'd_4.mp3')],
                  online=False, prefer_cued=True, **options)
'''


class Sandbox(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.music = os.path.join(self.dir, 'music')
        self.data = os.path.join(self.dir, 'data')
        os.makedirs(self.music)
        patcher = mock.patch.dict(os.environ, {'MP3STANDARDIZER_DATA_DIR': self.data})
        patcher.start()
        self.addCleanup(patcher.stop)

    def listing(self):
        return {name: audio_md5(os.path.join(self.music, name)) for name in sorted(os.listdir(self.music))}

    def log(self):
        entries = fs.load_jsonl(os.path.join(self.data, 'rename_log.jsonl'))
        return {(e['action'], os.path.basename(e['old_path']), e['new_basename'])
                for e in entries if e['status'] != 'pending'}


class KilledProcessTests(Sandbox):
    def prepare(self):
        for folder in (self.music, self.data):
            shutil.rmtree(folder, ignore_errors=True)
        os.makedirs(self.music)
        # b and c claim one name, and only c has a hotcue: b is merged away
        make_mp3(os.path.join(self.music, 'b_1.mp3'), 'Singer', 'same song', 1)
        make_mp3(os.path.join(self.music, 'a_2.mp3'), 'Other', 'first', 2)
        make_mp3(os.path.join(self.music, 'c_3.mp3'), 'Singer', 'same song', 3)
        make_mp3(os.path.join(self.music, 'd_4.mp3'), 'Last', 'track', 4)
        self.db = os.path.join(self.dir, 'mixxxdb.sqlite')
        if os.path.exists(self.db):
            os.remove(self.db)
        make_library(self.db, self.music.replace('\\', '/'), {
            'b_1.mp3': {'cues': [(2, -1), (6, -1)], 'bpm': 120}, 'a_2.mp3': {},
            'c_3.mp3': {'cues': [(1, 0)], 'bpm': 120}, 'd_4.mp3': {}})

    def run_worker(self, kill_at, resume):
        res = subprocess.run([sys.executable, '-c', WORKER.format(root=ROOT), self.music, self.db,
                              str(kill_at), '1' if resume else '0'], capture_output=True, text=True,
                             cwd=ROOT)
        self.assertIn(res.returncode, (0, 77), res.stderr)
        return res.returncode

    def test_kill_at_every_step(self):
        self.prepare()
        self.assertEqual(self.run_worker(0, False), 0)
        expected, expected_log = self.listing(), self.log()
        self.assertEqual(set(expected), {'Last - Track.mp3', 'Other - First.mp3', 'Singer - Same Song.mp3'})
        step = 1
        while True:
            self.prepare()
            killed = self.run_worker(step, False) == 77
            if killed:
                # the second kill checks that resuming can itself be interrupted
                self.run_worker(3, True)
                self.run_worker(0, True)
                if not os.path.exists(os.path.join(self.data, 'rename_log.jsonl')):
                    self.fail(f'step {step}: nothing was done')
            with self.subTest(step=step):
                self.assertEqual(self.listing(), expected)
                self.assertEqual(self.log(), expected_log)
                self.assertEqual(unfinished_sessions(), [])
            if not killed:
                break
            step += 1
        self.assertGreater(step, 30)


class InterruptedRunTests(Sandbox):
    def setUp(self):
        super().setUp()
        for number in range(1, 4):
            make_mp3(os.path.join(self.music, f'f_{number}.mp3'), 'Artist', f'song {number}', number)
        self.before = sorted(self.listing().values())

    def process(self, **options):
        return sd.process_folder(self.music, online=False, log=lambda _m: None, **options)

    def test_disk_full_then_resume_keeps_numbering(self):
        real, calls = fs.write_file_atomic, []

        def full_disk(path, data, tmp):
            calls.append(path)
            if len(calls) == 2:
                with open(tmp, 'wb') as f:
                    f.write(data[:100])
                raise OSError(errno.ENOSPC, 'No space left on device')
            return real(path, data, tmp)

        with mock.patch.object(fs, 'write_file_atomic', full_disk):
            with self.assertRaises(RunInterrupted) as caught:
                self.process(number=True)
        self.assertIn('No space left', str(caught.exception))
        self.assertEqual(sorted(v for k, v in self.listing().items() if k.endswith('.mp3')), self.before)
        session, = unfinished_sessions()
        self.assertEqual(len(session.done), 1)
        summary = self.process(session=session)
        self.assertEqual(summary['total'], 3)
        self.assertEqual(len(summary['records']), 3)
        names = sorted(os.listdir(self.music))
        self.assertEqual([n.split('.')[0] for n in names], ['10', '20', '30'])
        self.assertEqual(sorted(self.listing().values()), self.before)
        self.assertEqual(unfinished_sessions(), [])

    def test_low_space_is_detected_before_writing(self):
        with mock.patch.object(fs.shutil, 'disk_usage', return_value=mock.Mock(free=1000)):
            with self.assertRaises(SystemExit):
                self.process()
        self.assertEqual(sorted(os.listdir(self.music)), ['f_1.mp3', 'f_2.mp3', 'f_3.mp3'])
        self.assertEqual(unfinished_sessions(), [])

    def test_stop_request(self):
        answers = iter([False, True])
        with self.assertRaises(RunInterrupted):
            self.process(should_stop=lambda: next(answers))
        session, = unfinished_sessions()
        self.assertEqual(self.process(session=session)['updated'] + 0, 3 - self.reviewed(session))

    @staticmethod
    def reviewed(session):
        return sum(1 for entry in session.done.values() for r in entry['records'] if r['status'] == 'check')

    def test_locked_file_does_not_stop_the_run(self):
        real = fs.write_file_atomic

        def locked(path, data, tmp):
            if path.endswith('f_2.mp3'):
                raise PermissionError(errno.EACCES, 'in use')
            return real(path, data, tmp)

        with mock.patch.object(fs, 'write_file_atomic', locked):
            summary = self.process()
        self.assertEqual(summary['errors'], 1)
        self.assertEqual(summary['later'], 1)
        self.assertIn('f_2.mp3', os.listdir(self.music))
        # only the locked file is left in the queue, and it is tried again
        session, = unfinished_sessions()
        again = self.process(session=session)
        self.assertEqual((again['errors'], again['total'], len(again['records'])), (0, 3, 3))
        self.assertNotIn('f_2.mp3', os.listdir(self.music))
        self.assertEqual(unfinished_sessions(), [])

    def test_live_run_is_not_offered(self):
        session = Session.create('run', ['x.mp3'], self.music, {}, self.dir)
        self.assertEqual(unfinished_sessions(), [])
        session.release()
        self.assertEqual(len(unfinished_sessions()), 1)

    def test_preview_leaves_no_session(self):
        self.process(preview=True)
        self.assertFalse(os.path.exists(self.data))

    def test_torn_log_line_does_not_damage_the_next_one(self):
        path = os.path.join(self.dir, 'log.jsonl')
        with open(path, 'w', encoding='utf-8') as f:
            f.write('{"a": 1}\n{"b": ')
        fs.append_jsonl(path, {'c': 3})
        self.assertEqual(fs.load_jsonl(path), [{'a': 1}, {'c': 3}])

    def test_drive_lost_while_reading_keeps_the_file_in_the_queue(self):
        with mock.patch.object(sd, 'read_mp3_info', side_effect=OSError(errno.EIO, 'I/O error')), \
                mock.patch.object(sd.os, 'listdir', side_effect=OSError(errno.EIO, 'I/O error')):
            with self.assertRaises(RunInterrupted):
                self.process()
        session, = unfinished_sessions()
        self.assertEqual(session.done, {})

    def test_bad_sector_is_an_error_of_one_file(self):
        real = sd.read_mp3_info

        def read(path):
            if path.endswith('f_2.mp3'):
                raise OSError(errno.EIO, 'I/O error')
            return real(path)
        with mock.patch.object(sd, 'read_mp3_info', read):
            self.assertEqual(self.process()['errors'], 1)

    def test_live_session_cannot_be_discarded(self):
        session = Session.create('run', ['x.mp3'], self.music, {}, self.dir)
        other = Session.load(session.path)
        self.assertFalse(other.discard())
        self.assertTrue(os.path.exists(session.path))
        session.release()
        self.assertTrue(other.discard())

    def test_finished_files_are_skipped_by_a_new_run(self):
        self.process()
        make_mp3(os.path.join(self.music, 'f_9.mp3'), 'Artist', 'new song', 9)
        seen = []
        with mock.patch.object(sd, 'read_mp3_info', side_effect=lambda p, r=sd.read_mp3_info: (seen.append(p), r(p))[1]):
            summary = self.process(skip_processed=True)
        self.assertEqual((summary['skipped'], summary['total']), (3, 4))
        self.assertEqual({os.path.basename(p) for p in seen}, {'f_9.mp3'})

    def test_finished_files_are_skipped_after_the_folder_was_moved(self):
        self.process()
        os.rename(self.music, self.music + ' moved')
        self.music += ' moved'
        self.assertEqual(self.process(skip_processed=True)['skipped'], 3)

    def test_no_copies_and_no_temporary_files(self):
        self.process()
        for folder, _, names in os.walk(self.dir):
            for name in names:
                self.assertFalse(name.startswith(fs.TMP_PREFIX), name)
                if name.lower().endswith('.mp3'):
                    self.assertEqual(folder, self.music)
        self.assertNotIn('backup', os.listdir(self.data))

    def test_full_windows_disk(self):
        error = OSError(errno.EINVAL, 'disk full')
        error.winerror = 112
        with mock.patch.object(fs.os, 'replace', side_effect=error):
            with self.assertRaises(RunInterrupted):
                self.process()
        self.assertEqual(sorted(os.listdir(self.music)), ['f_1.mp3', 'f_2.mp3', 'f_3.mp3'])
        session, = unfinished_sessions()
        self.assertEqual(self.process(session=session)['total'], 3)
        self.assertEqual(sorted(self.listing().values()), self.before)


class ConflictTests(Sandbox):
    def setUp(self):
        super().setUp()
        make_mp3(os.path.join(self.music, 'a.mp3'), 'Artist', 'song', 1)
        make_mp3(os.path.join(self.music, 'b.mp3'), 'Artist', 'song', 2)
        make_mp3(os.path.join(self.music, 'c.mp3'), 'Artist', 'other', 3)
        self.a, self.b, _ = (self.listing()[n] for n in ('a.mp3', 'b.mp3', 'c.mp3'))

    def process(self, decision, **options):
        files = [os.path.join(self.music, n) for n in ('a.mp3', 'b.mp3', 'c.mp3')]
        with mock.patch.object(sd, 'file_added_ns', side_effect=lambda p: p):
            return sd.process_folder(self.music, files=files, online=False, log=lambda _m: None,
                                     conflict_resolver=lambda ctx: decision, **options)

    def test_questions_are_asked_last(self):
        order = []
        with mock.patch.object(sd, 'file_added_ns', side_effect=lambda p: p):
            sd.process_folder(self.music, online=False, conflicts_last=True, log=order.append,
                              conflict_resolver=lambda ctx: order.append('ASKED') or {'action': 'keep_both'})
        other = next(i for i, m in enumerate(order) if 'Artist - Other.mp3' in m)
        self.assertLess(other, order.index('ASKED'))
        self.assertEqual(len(self.listing()), 3)

    def test_decide_later_keeps_the_file_in_the_queue(self):
        summary = self.process({'action': 'defer'}, conflicts_last=True)
        self.assertEqual(summary['later'], 1)
        session, = unfinished_sessions()
        sd.process_folder('', session=session, log=lambda _m: None,
                          conflict_resolver=lambda ctx: {'action': 'merge', 'winner': 'current'})
        self.assertEqual(self.listing()['Artist - Song.mp3'], self.b)
        self.assertEqual(unfinished_sessions(), [])

    def test_merge_deletes_the_loser_without_a_copy(self):
        for winner, kept in (('current', self.b), ('existing', self.a)):
            with self.subTest(winner=winner):
                shutil.rmtree(self.music)
                self.setUp()
                self.process({'action': 'merge', 'winner': winner})
                self.assertEqual(self.listing()['Artist - Song.mp3'], kept)
                lost = self.a if kept == self.b else self.b
                for folder, _, names in os.walk(self.dir):
                    for name in names:
                        if name.endswith('.mp3'):
                            self.assertNotEqual(audio_md5(os.path.join(folder, name)), lost)


if __name__ == '__main__':
    unittest.main()
