# -*- coding: utf-8 -*-
"""Interface languages and language packs."""
import json
import os
import re
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'tools'))

from mp3standardizer import i18n  # noqa: E402
import i18n_tool  # noqa: E402


class LanguageTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(i18n.set_language, 'en')
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        patcher = mock.patch.dict(os.environ, {'MP3STANDARDIZER_DATA_DIR': self.dir.name})
        patcher.start()
        self.addCleanup(patcher.stop)

    def add_pack(self, code, messages, name='Test'):
        folder = os.path.join(self.dir.name, 'locales')
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, code + '.json'), 'w', encoding='utf-8') as f:
            json.dump({'language': {'code': code, 'name': name}, 'messages': messages}, f)

    def test_shipped_packs_are_complete(self):
        self.assertEqual(i18n_tool.check(), [])

    def test_switching(self):
        self.assertEqual(i18n.set_language('ru_RU.UTF-8'), 'ru')
        self.assertEqual(i18n.tr('Next'), 'Далее')
        self.assertEqual(i18n.set_language('xx'), 'en')
        self.assertEqual(i18n.tr('Next'), 'Next')

    def test_third_party_pack(self):
        self.add_pack('de', {'Next': 'Weiter', 'MP3 files found: {n}': 'MP3-Dateien: {n}'}, 'Deutsch')
        self.assertIn(('de', 'Deutsch'), i18n.available_languages())
        i18n.set_language('de')
        self.assertEqual(i18n.tr('Next'), 'Weiter')
        self.assertEqual(i18n.tr('MP3 files found: {n}', n=3), 'MP3-Dateien: 3')
        self.assertEqual(i18n.tr('Back'), 'Back')

    def test_user_pack_overrides_shipped_messages(self):
        self.add_pack('ru', {'Next': 'Вперёд'}, 'Русский')
        i18n.set_language('ru')
        self.assertEqual(i18n.tr('Next'), 'Вперёд')
        self.assertEqual(i18n.tr('Back'), 'Назад')

    def test_bad_placeholders_and_broken_files_are_ignored(self):
        self.add_pack('de', {'MP3 files found: {n}': '{n.__class__} {x}', 'Next': 5})
        with open(os.path.join(self.dir.name, 'locales', 'fr.json'), 'w') as f:
            f.write('{broken')
        i18n.set_language('de')
        self.assertEqual(i18n.tr('MP3 files found: {n}', n=3), 'MP3 files found: 3')
        self.assertEqual(i18n.tr('Next'), 'Next')
        self.assertNotIn('fr', dict(i18n.available_languages()))

    def test_saved_choice_wins_over_the_system_language(self):
        with mock.patch.object(i18n, 'system_language', return_value='ru_RU'), \
                mock.patch.dict(os.environ, {'MP3STANDARDIZER_LANG': ''}):
            self.assertEqual(i18n.init_language(), 'ru')
            i18n.save_language('en')
            self.assertEqual(i18n.init_language(), 'en')

    def test_source_code_is_in_english(self):
        """Cyrillic is allowed only where Russian track names are processed."""
        allowed = {os.path.join('mp3standardizer', 'core', 'standardize.py'),
                   os.path.join('mp3standardizer', 'core', 'cyrillic.py'),
                   os.path.join('mp3standardizer', 'i18n.py'), os.path.join('mp3standardizer', 'cli_common.py')}
        for path in i18n_tool.source_files():
            name = os.path.relpath(path, ROOT)
            with open(path, encoding='utf-8') as f:
                text = f.read()
            if name not in allowed:
                self.assertIsNone(re.search('[А-Яа-яЁё]', text), name)


if __name__ == '__main__':
    unittest.main()
