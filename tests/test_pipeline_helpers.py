# -*- coding: utf-8 -*-
"""Тесты вспомогательных функций пайплайна и итоговых кодов возврата."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from mp3standardizer.core import pipeline as pipe  # noqa: E402


def _touch(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'wb') as f:
        f.write(b'ID3')


class CollectTests(unittest.TestCase):
    def test_collect_folder_and_recursive(self):
        with tempfile.TemporaryDirectory() as d:
            _touch(os.path.join(d, 'b.mp3'))
            _touch(os.path.join(d, 'a.MP3'))
            _touch(os.path.join(d, 'readme.txt'))
            _touch(os.path.join(d, 'sub', 'c.mp3'))
            _touch(os.path.join(d, 'sub', '.hidden', 'x.mp3'))
            flat = [os.path.basename(p) for p in pipe.collect_folder_mp3s(d)]
            self.assertEqual(sorted(flat), ['a.MP3', 'b.mp3'])
            rec = [os.path.basename(p) for p in pipe.collect_folder_mp3s(d, recursive=True)]
            self.assertEqual(sorted(rec), ['a.MP3', 'b.mp3', 'c.mp3'])
            self.assertEqual(pipe.collect_folder_mp3s(os.path.join(d, 'nope')), [])

    def test_collect_selected(self):
        with tempfile.TemporaryDirectory() as d:
            f1 = os.path.join(d, 'x.mp3')
            f2 = os.path.join(d, 'y.txt')
            _touch(f1)
            _touch(f2)
            got = pipe.collect_selected_mp3s([f1, f2, f1, os.path.join(d, 'missing.mp3')])
            self.assertEqual(got, [os.path.abspath(f1)])

    def test_common_folder(self):
        self.assertEqual(pipe.common_folder([r'C:\Music\a\1.mp3', r'C:\Music\a\2.mp3']),
                         os.path.commonpath([os.path.dirname(r'C:\Music\a\1.mp3'), os.path.dirname(r'C:\Music\a\2.mp3')]))
        self.assertEqual(pipe.common_folder([]), '')


class PayloadTests(unittest.TestCase):
    def test_exit_codes(self):
        self.assertEqual(pipe.payload_exit_code({'std': {'errors': 0, 'check': 0}, 'do_db': False}), 0)
        self.assertEqual(pipe.payload_exit_code({'std': {'errors': 1, 'check': 0}, 'do_db': False}), 1)
        self.assertEqual(pipe.payload_exit_code({'std': {'errors': 0, 'check': 2}, 'do_db': False}), 3)
        self.assertEqual(pipe.payload_exit_code({'std': {'errors': 0}, 'do_db': True, 'db_error': 'boom'}), 1)
        self.assertEqual(pipe.payload_exit_code(
            {'std': {'errors': 0, 'check': 0}, 'do_db': True, 'plan_counts': {'conflicts': 1}}), 3)
        self.assertEqual(pipe.payload_exit_code(
            {'std': {'errors': 0, 'check': 0}, 'do_db': True, 'db_result': {'integrity': 'ok'}}), 0)

    def test_summary_text(self):
        payload = {'std': {'updated': 2, 'skipped': 1, 'check': 0, 'errors': 0, 'backup': 'B'},
                   'do_db': False}
        text = pipe.format_payload_summary(payload)
        self.assertIn('обработано 2', text)
        self.assertIn('B', text)

        payload = {'std': {'updated': 1, 'skipped': 0, 'check': 0, 'errors': 0},
                   'do_db': True, 'db_result': {'applied': 1, 'metadata_only': 0, 'deleted': 0,
                                                'integrity': 'ok', 'backup': 'db.bak'},
                   'plan_counts': {'conflicts': 0, 'not_found': 0}}
        text = pipe.format_payload_summary(payload)
        self.assertIn('База Mixxx: обновлено путей 1', text)
        self.assertIn('db.bak', text)

        payload = {'std': {'updated': 1}, 'do_db': True, 'db_error': 'Mixxx запущен'}
        self.assertIn('не обновлена', pipe.format_payload_summary(payload))


if __name__ == '__main__':
    unittest.main()
