# -*- coding: utf-8 -*-
"""Tests for choosing the conflict side by Mixxx cues."""
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ['MP3STANDARDIZER_LANG'] = 'en'  # expected texts are in English

from mp3standardizer.core.standardize import automatic_winner  # noqa: E402
from mp3standardizer.core import mixxx as mx  # noqa: E402
from mp3standardizer.core import pipeline  # noqa: E402
from tests.helpers import make_library, make_mp3  # noqa: E402


def preferred_cue_winner(current, existing):
    return automatic_winner(current, existing, by_cues=True)


class CueConflictPreferenceTests(unittest.TestCase):
    def test_current_wins_when_only_current_has_cues(self):
        current = {'full': {'cues': [{'position': 12.5}]}}
        existing = {'full': {'cues': []}}
        self.assertEqual(preferred_cue_winner(current, existing), 'current')

    def test_existing_wins_when_only_existing_has_cues(self):
        current = {'full': {'cues': []}}
        existing = {'full': {'cues': [{'position': 12.5}]}}
        self.assertEqual(preferred_cue_winner(current, existing), 'existing')

    def test_no_automatic_winner_when_both_have_or_lack_cues(self):
        with_cues = {'full': {'cues': [{'position': 1}]}}
        without_cues = {'full': {'cues': []}}
        self.assertIsNone(preferred_cue_winner(with_cues, with_cues))
        self.assertIsNone(preferred_cue_winner(without_cues, without_cues))

    def test_missing_database_record_is_treated_as_no_cues(self):
        with_cues = {'full': {'cues': [{'position': 1}]}}
        self.assertEqual(preferred_cue_winner(None, with_cues), 'existing')
        self.assertIsNone(preferred_cue_winner(None, None))

    def test_cues_set_by_mixxx_itself_do_not_count(self):
        automatic = {'full': {'cues': [{'type': 2, 'hotcue': -1}, {'type': 6, 'hotcue': -1},
                                       {'type': 7, 'hotcue': -1}, {'type': 8, 'hotcue': -1}]}}
        hotcue = {'full': {'cues': automatic['full']['cues'] + [{'type': 1, 'hotcue': 0}]}}
        self.assertEqual(preferred_cue_winner(automatic, hotcue), 'existing')
        self.assertIsNone(preferred_cue_winner(automatic, {'full': {'cues': []}}))

    def test_side_with_more_cues_wins(self):
        def side(count, **library):
            return {'full': {'cues': [{'type': 1, 'hotcue': n} for n in range(count)], 'library': library}}
        self.assertEqual(preferred_cue_winner(side(4), side(2)), 'current')
        self.assertEqual(preferred_cue_winner(side(2), side(4)), 'existing')
        self.assertIsNone(preferred_cue_winner(side(3), side(3)))
        self.assertEqual(preferred_cue_winner(side(4, rating=5), side(2, rating=5)), 'current')
        for field in ('rating', 'color', 'comment'):
            self.assertIsNone(preferred_cue_winner(side(4, **{field: 1}), side(2, **{field: 2})), field)
        self.assertIsNone(preferred_cue_winner(side(4, bpm=1, beats=b'a'), side(2, bpm_lock=1, beats=b'b')))


class BitratePreferenceTests(unittest.TestCase):
    @staticmethod
    def side(cues=0, kbps=320, seconds=300, in_db=True, **full):
        return {'full': dict({'cues': [{'type': 1, 'hotcue': n} for n in range(cues)]}, **full) if in_db else None,
                'in_db': in_db, 'info': {'duration': seconds, 'audio': bytes(kbps * 125 * seconds)}}

    def check(self, expected, current, existing, by_cues=True, by_bitrate=True):
        self.assertEqual(automatic_winner(current, existing, by_cues, by_bitrate), expected)
        mirrored = {'current': 'existing', 'existing': 'current', None: None}[expected]
        self.assertEqual(automatic_winner(existing, current, by_cues, by_bitrate), mirrored)

    def test_same_cues_higher_bitrate(self):
        for cues in (0, 3):
            self.check('current', self.side(cues, 320), self.side(cues, 192))
            self.check('current', self.side(cues, 320), self.side(cues, 192), by_cues=False)
            self.check(None, self.side(cues, 320), self.side(cues, 192), by_bitrate=False)

    def test_more_cues_but_lower_bitrate_is_up_to_the_user(self):
        self.check(None, self.side(5, 128), self.side(2, 320))
        self.check('current', self.side(5, 128), self.side(2, 320), by_bitrate=False)
        self.check('current', self.side(5, 320), self.side(2, 320))
        self.check('current', self.side(5, 320), self.side(2, 128))

    def test_different_cues_are_not_decided_by_bitrate_alone(self):
        self.check(None, self.side(5, 320), self.side(2, 128), by_cues=False)

    def test_different_length_is_always_up_to_the_user(self):
        self.check(None, self.side(5, 320, 300), self.side(0, 128, 200))
        self.check(None, self.side(5, 320, 300), self.side(0, 128, 200), by_bitrate=False)
        self.check(None, self.side(0, 320, 300), self.side(0, 128, 304))
        self.check('current', self.side(0, 320, 300), self.side(0, 128, 302))

    def test_equal_files(self):
        self.assertEqual(automatic_winner(self.side(2), self.side(2), by_bitrate=True), 'existing')
        self.assertEqual(automatic_winner(self.side(2, 320), self.side(2, 318), by_bitrate=True), 'existing')
        self.check('current', self.side(0), self.side(in_db=False))
        self.check(None, self.side(2), self.side(2), by_bitrate=False)

    def test_playlists_are_not_lost_with_a_better_file_mixxx_does_not_know(self):
        self.check(None, self.side(0, 320, in_db=False), self.side(0, 128, playlists=['Set']))
        self.check('current', self.side(0, 320, in_db=False), self.side(0, 128))


class CuePreferencePipelineTests(unittest.TestCase):
    """Two analyzed tracks claim one name; the whole run including the database update."""

    def run_case(self, current, existing, audio=({}, {}), **options):
        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        music = os.path.join(root, 'music')
        os.makedirs(music)
        make_mp3(os.path.join(music, 'raw_name.mp3'), 'Artist', 'Song', 1, **audio[0])
        make_mp3(os.path.join(music, 'Artist - Song.mp3'), 'Artist', 'Song', 2, **audio[1])
        db = os.path.join(root, 'mixxxdb.sqlite')
        make_library(db, mx.to_db_path(music), {'raw_name.mp3': current, 'Artist - Song.mp3': existing})
        with mock.patch.dict(os.environ, {'MP3STANDARDIZER_DATA_DIR': os.path.join(root, 'data')}), \
                mock.patch.object(mx, 'is_mixxx_running', return_value=False):
            payload = pipeline.run_pipeline(
                [os.path.join(music, 'raw_name.mp3')], do_db=True, online=False, **(options or {'prefer_cued': True}),
                db_path=db, backup_dir=os.path.join(root, 'bak'), old_dupes_dir=os.path.join(root, 'old'))
        self.assertEqual(payload['db_error'], '')
        self.sizes = [os.path.getsize(os.path.join(music, name)) for name in sorted(os.listdir(music))]
        con = sqlite3.connect(db)
        rows = con.execute('SELECT t.filename, l.id, (SELECT COUNT(*) FROM cues WHERE track_id=l.id '
                           'AND type=1) FROM track_locations t JOIN library l ON l.location=t.id').fetchall()
        self.playlist = con.execute('SELECT track_id FROM PlaylistTracks').fetchall()
        con.close()
        return sorted(os.listdir(music)), rows

    ANALYZED = {'bpm': 120.0, 'cues': [(2, -1), (6, -1), (7, -1)]}
    CUED = {'bpm': 120.0, 'cues': [(2, -1), (1, 0), (1, 1)]}

    def test_current_file_with_cues_keeps_them_under_the_new_name(self):
        files, rows = self.run_case(self.CUED, self.ANALYZED)
        self.assertEqual(files, ['Artist - Song.mp3'])
        self.assertEqual(rows, [('Artist - Song.mp3', 1, 2)])

    def test_existing_file_with_cues_stays(self):
        files, rows = self.run_case(self.ANALYZED, self.CUED)
        self.assertEqual(files, ['Artist - Song.mp3'])
        self.assertEqual(rows, [('Artist - Song.mp3', 2, 2)])

    def test_file_with_more_cues_stays_and_gets_the_playlist_of_the_other(self):
        more = {'bpm': 120.0, 'cues': [(2, -1), (1, 0), (1, 1), (1, 2)]}
        for current, existing, winner in ((more, dict(self.CUED, playlist=True), 1),
                                          (dict(self.CUED, playlist=True), more, 2)):
            files, rows = self.run_case(current, existing)
            self.assertEqual(files, ['Artist - Song.mp3'])
            self.assertEqual(rows, [('Artist - Song.mp3', winner, 3)])
            self.assertEqual(self.playlist, [(winner,)])

    def test_higher_bitrate_with_the_same_number_of_cues(self):
        good, bad = {'kbps': 320}, {'kbps': 128}
        for audio, winner in (((good, bad), 1), ((bad, good), 2)):
            files, rows = self.run_case(dict(self.CUED, playlist=True), self.CUED, audio, prefer_bitrate=True)
            self.assertEqual(files, ['Artist - Song.mp3'])
            self.assertEqual(rows, [('Artist - Song.mp3', winner, 2)])
            self.assertEqual(self.playlist, [(winner,)])
            self.assertGreater(self.sizes[0], 380000)

    def test_equal_files_leave_one(self):
        files, rows = self.run_case(self.CUED, self.CUED, ({'kbps': 320}, {'kbps': 320}), prefer_bitrate=True)
        self.assertEqual((files, len(rows)), (['Artist - Song.mp3'], 1))

    def test_both_stay_without_an_answer_when_quality_and_cues_disagree(self):
        more = {'bpm': 120.0, 'cues': [(2, -1), (1, 0), (1, 1), (1, 2)]}
        files, _ = self.run_case(more, self.CUED, ({'kbps': 128}, {'kbps': 320}), prefer_cued=True, prefer_bitrate=True)
        self.assertEqual(len(files), 2)

    def test_both_files_stay_when_the_numbers_are_equal(self):
        files, rows = self.run_case(self.CUED, self.CUED)
        self.assertEqual(len(files), 2)
        self.assertEqual(len(rows), 2)


if __name__ == '__main__':
    unittest.main()
