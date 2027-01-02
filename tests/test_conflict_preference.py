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

from mp3standardizer.core.standardize import preferred_cue_winner  # noqa: E402
from mp3standardizer.core import mixxx as mx  # noqa: E402
from mp3standardizer.core import pipeline  # noqa: E402
from tests.helpers import make_library, make_mp3  # noqa: E402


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


class CuePreferencePipelineTests(unittest.TestCase):
    """Two analyzed tracks claim one name; the whole run including the database update."""

    def run_case(self, current, existing):
        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        music = os.path.join(root, 'music')
        os.makedirs(music)
        make_mp3(os.path.join(music, 'raw_name.mp3'), 'Artist', 'Song', 1)
        make_mp3(os.path.join(music, 'Artist - Song.mp3'), 'Artist', 'Song', 2)
        db = os.path.join(root, 'mixxxdb.sqlite')
        make_library(db, mx.to_db_path(music), {'raw_name.mp3': current, 'Artist - Song.mp3': existing})
        with mock.patch.dict(os.environ, {'MP3STANDARDIZER_DATA_DIR': os.path.join(root, 'data')}), \
                mock.patch.object(mx, 'is_mixxx_running', return_value=False):
            payload = pipeline.run_pipeline(
                [os.path.join(music, 'raw_name.mp3')], do_db=True, online=False, prefer_cued=True,
                db_path=db, backup_dir=os.path.join(root, 'bak'), old_dupes_dir=os.path.join(root, 'old'))
        self.assertEqual(payload['db_error'], '')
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

    def test_both_files_stay_when_the_numbers_are_equal(self):
        files, rows = self.run_case(self.CUED, self.CUED)
        self.assertEqual(len(files), 2)
        self.assertEqual(len(rows), 2)


if __name__ == '__main__':
    unittest.main()
