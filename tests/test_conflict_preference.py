# -*- coding: utf-8 -*-
"""Тесты выбора стороны конфликта по наличию меток Mixxx."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from mp3standardizer.core.standardize import preferred_cue_winner  # noqa: E402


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


if __name__ == '__main__':
    unittest.main()
