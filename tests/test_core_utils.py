# -*- coding: utf-8 -*-
"""Tests of common core functions: Mixxx paths, JSONL log, SQLite backup, row deletion."""
import os
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ['MP3STANDARDIZER_LANG'] = 'en'  # expected texts are in English

from mp3standardizer.core import mixxx as mx  # noqa: E402
from mp3standardizer.core import standardize as sd  # noqa: E402


class PathHelpersTests(unittest.TestCase):
    def test_norm_key(self):
        self.assertEqual(mx.norm_key('C:\\Music\\ABBA\\X.mp3'), mx.norm_key('c:/music/abba/x.mp3'))
        self.assertEqual(mx.norm_key(''), '')
        self.assertEqual(mx.norm_key('/Music/ABBA/X.mp3'), '/Music/ABBA/X.mp3')
        self.assertNotEqual(mx.norm_key('/Music/ABBA/X.mp3'), mx.norm_key('/music/abba/x.mp3'))
        self.assertNotEqual(mx.norm_key('/Music\\Live/a.mp3'), mx.norm_key('/music/live/a.mp3'))
        self.assertNotEqual(mx.norm_key(r'C:\Music\Straße.mp3'), mx.norm_key(r'C:\Music\STRASSE.mp3'))

    def test_to_db_path(self):
        self.assertIn('/', mx.to_db_path(os.path.join('C:\\', 'Music', 'x.mp3')))
        p = mx.to_db_path(os.path.join('C:\\', 'Music', 'x.mp3'))
        if os.name == 'nt':
            self.assertTrue(p.startswith('C:/'))

    def test_basename_dirname(self):
        self.assertEqual(mx.path_basename('C:/Music/ABBA/X.mp3'), 'X.mp3')
        self.assertEqual(mx.path_basename('/music/abba/x.mp3'), 'x.mp3')
        self.assertTrue(mx.path_dirname('C:/Music/ABBA/X.mp3').endswith('C:/Music/ABBA'))

    def test_under_root(self):
        self.assertTrue(mx.is_under_root('C:/Music/ABBA/X.mp3', 'C:/Music'))
        self.assertFalse(mx.is_under_root('C:/Music2/ABBA/X.mp3', 'C:/Music'))


class JsonlTests(unittest.TestCase):
    def test_append_and_load(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, 'sub', 'log.jsonl')
            mx.append_jsonl(p, {'a': 'Привет', 'n': 1})
            mx.append_jsonl(p, {'a': 'мир', 'n': 2})
            rows = mx.load_jsonl(p)
            self.assertEqual(rows, [{'a': 'Привет', 'n': 1}, {'a': 'мир', 'n': 2}])
            self.assertEqual(mx.load_jsonl(os.path.join(d, 'missing.jsonl')), [])


class SqliteHelpersTests(unittest.TestCase):
    def _make_db(self, path):
        con = sqlite3.connect(path)
        con.executescript('''
            CREATE TABLE track_locations (id INTEGER PRIMARY KEY, location TEXT, filename TEXT,
                directory TEXT, filesize INTEGER, fs_deleted INTEGER, needs_verification INTEGER);
            CREATE TABLE library (id INTEGER PRIMARY KEY, location INTEGER, artist TEXT, title TEXT);
            CREATE TABLE cues (id INTEGER PRIMARY KEY, track_id INTEGER, type INTEGER, position REAL, length REAL, hotcue INTEGER, label TEXT, color INTEGER);
            CREATE TABLE PlaylistTracks (id INTEGER PRIMARY KEY, playlist_id INTEGER, track_id INTEGER, position INTEGER);
            CREATE TABLE Playlists (id INTEGER PRIMARY KEY, name TEXT);
            CREATE TABLE crate_tracks (crate_id INTEGER, track_id INTEGER);
            CREATE TABLE crates (id INTEGER PRIMARY KEY, name TEXT);
            CREATE TABLE track_analysis (id INTEGER PRIMARY KEY, track_id INTEGER, type TEXT);
            INSERT INTO track_locations VALUES (1, 'C:/Music/a.mp3', 'a.mp3', 'C:/Music', 10, 0, 0);
            INSERT INTO library VALUES (1, 1, 'A', 'T');
            INSERT INTO cues VALUES (1, 1, 1, 123.0, 0, 0, 'cue', 0);
            INSERT INTO PlaylistTracks VALUES (1, 1, 1, 0);
            INSERT INTO crate_tracks VALUES (1, 1);
            INSERT INTO track_analysis VALUES (1, 1, 't');
        ''')
        con.commit()
        con.close()

    def test_delete_track_rows(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, 'db.sqlite')
            self._make_db(p)
            con = sqlite3.connect(p)
            info = mx.delete_track_rows(con, 1)
            con.commit()
            self.assertEqual(info['cues'], 1)
            self.assertEqual(info['playlists'], 1)
            self.assertEqual(info['crates'], 1)
            self.assertEqual(info['library'], 1)
            self.assertEqual(info['location'], 1)
            self.assertEqual(info['analysis'], 1)
            self.assertEqual(con.execute('SELECT COUNT(*) FROM library').fetchone()[0], 0)
            con.close()

    def test_sqlite_backup(self):
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, 'src.sqlite')
            dst = os.path.join(d, 'nested', 'copy.sqlite')
            self._make_db(src)
            mx.sqlite_backup(src, dst)
            self.assertTrue(os.path.isfile(dst))
            con = sqlite3.connect(dst)
            self.assertEqual(con.execute('SELECT COUNT(*) FROM library').fetchone()[0], 1)
            con.close()

    def test_mixxx_db_read_only(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, 'db.sqlite')
            self._make_db(p)
            db = mx.MixxxDB(p)
            try:
                self.assertTrue(db.exists)
                self.assertEqual(db.get_track(path='C:/Music/a.mp3')['lib_id'], 1)
                self.assertIsNone(db.get_track(path='C:/Music/none.mp3'))
            finally:
                db.close()

    def test_mixxx_db_missing(self):
        db = mx.MixxxDB(os.path.join(tempfile.gettempdir(), 'no-such-mixxx-db.sqlite'))
        self.assertFalse(db.exists)
        self.assertTrue(db.error)


class StandardizeHelpersTests(unittest.TestCase):
    def test_clean_text_and_sanitize(self):
        self.assertEqual(sd.clean_text('  ABBA  -  Dancing Queen  '), 'ABBA - Dancing Queen')
        self.assertEqual(sd.clean_text('Песня (muzmo.ru)'), 'Песня')
        name = sd.sanitize_name('ABBA - Dancing Queen.mp3')
        self.assertNotIn('"', name)
        self.assertTrue(name.lower().endswith('.mp3'))

    def test_text_frame_roundtrip(self):
        frame = sd.make_text('TIT2', 'Dancing Queen')
        self.assertTrue(frame.startswith(b'TIT2'))
        # decode the frame body
        size = int.from_bytes(frame[4:8], 'big')
        body = frame[10:10 + size]
        self.assertEqual(sd.decode_text(body), 'Dancing Queen')

    def test_make_syncsafe_roundtrip(self):
        self.assertEqual(sd.read_syncsafe(sd.make_syncsafe(123456)), 123456)

    def test_all_caps_detection(self):
        self.assertTrue(sd.is_all_caps('THE BEATLES'))
        self.assertTrue(sd.is_all_caps('ПЕСНЯ'))
        self.assertTrue(sd.is_all_caps('AC/DC'))
        self.assertFalse(sd.is_all_caps('The Beatles'))
        self.assertFalse(sd.is_all_caps('12345'))

    def test_title_case_normalizes_all_caps_titles(self):
        self.assertEqual(sd.title_case('DANCING QUEEN'), 'Dancing Queen')
        self.assertEqual(sd.title_case('ПЕСНЯ О ЛЮБВИ'), 'Песня О Любви')
        self.assertEqual(sd.title_case("DON'T STOP"), "Don't Stop")
        self.assertEqual(sd.title_case('The Beatles'), 'The Beatles')
        self.assertEqual(sd.title_case('the show must go on'), 'The Show Must Go On')

    def test_artist_case_uses_total_letter_count(self):
        self.assertEqual(sd.artist_case('ABBA'), 'ABBA')
        self.assertEqual(sd.artist_case('AC'), 'AC')
        self.assertEqual(sd.artist_case('AC/DC'), 'AC/DC')
        self.assertEqual(sd.artist_case('THE BEATLES'), 'The Beatles')
        self.assertEqual(sd.artist_case('METALLICA'), 'Metallica')
        self.assertEqual(sd.artist_case('LINKIN PARK'), 'Linkin Park')
        self.assertEqual(sd.artist_case('GUNS N ROSES'), 'Guns N Roses')

    def test_artist_case_preserves_dotted_initials(self):
        self.assertEqual(sd.artist_case('U.S.A.'), 'U.S.A.')
        self.assertEqual(sd.artist_case('A.B.C.D.'), 'A.B.C.D.')

    def test_already_standard_requires_normalized_artist_and_title_tags(self):
        info = {
            'ver': 3, 'had_id3v1': False,
            'frame_ids': ['TIT2', 'TPE1', 'TALB', 'TDRC', 'TCON'],
            'apic': None, 'path': '/music/The Beatles - Yesterday.mp3',
            'title': 'YESTERDAY', 'artist': 'THE BEATLES',
        }
        fields = {
            'album_clean': 'Album', 'year': '1965', 'genre_clean': 'Pop',
            'track': '', 'title_clean': 'Yesterday', 'artist_clean': 'The Beatles',
        }
        self.assertFalse(sd.already_standard(
            info, fields, 'The Beatles - Yesterday.mp3', None))
        info['title'] = 'Yesterday'
        info['artist'] = 'The Beatles'
        self.assertTrue(sd.already_standard(
            info, fields, 'The Beatles - Yesterday.mp3', None))

    def test_canonical_title_requires_same_text(self):
        self.assertEqual(sd.canonical_title('YESTERDAY', 'Yesterday'), 'Yesterday')
        self.assertEqual(sd.canonical_title('YESTERDAY', 'Something'), 'YESTERDAY')
        self.assertEqual(sd.canonical_title('ПЕСНЯ', 'Song'), 'ПЕСНЯ')
        self.assertEqual(sd.canonical_title('P!NK', 'Pink'), 'P!NK')

    def test_musicbrainz_returns_official_credit_and_title(self):
        resolver = sd.MetadataResolver()
        resolver._get_json = lambda url: {
            'recordings': [{
                'title': 'Yesterday',
                'length': 180000,
                'score': 100,
                'artist-credit': [{'name': 'The Beatles', 'joinphrase': ''}],
            }]
        }
        with mock.patch.object(sd.time, 'sleep'):
            result = resolver.lookup_names('THE BEATLES', 'YESTERDAY', 180)
        self.assertEqual(result['artist'], 'The Beatles')
        self.assertEqual(result['title'], 'Yesterday')
        self.assertEqual(result['source'], 'musicbrainz')

    def test_musicbrainz_rejects_wrong_track_duration(self):
        resolver = sd.MetadataResolver()
        resolver._get_json = lambda url: {
            'recordings': [{
                'title': 'Yesterday',
                'length': 240000,
                'score': 100,
                'artist-credit': [{'name': 'The Beatles', 'joinphrase': ''}],
            }]
        }
        with mock.patch.object(sd.time, 'sleep'):
            self.assertIsNone(resolver.lookup_names('THE BEATLES', 'YESTERDAY', 180))

    def test_musicbrainz_rejects_ambiguous_spellings(self):
        resolver = sd.MetadataResolver()
        resolver._get_json = lambda url: {
            'recordings': [
                {'title': 'Yesterday', 'length': 180000, 'score': 100,
                 'artist-credit': [{'name': 'The Beatles', 'joinphrase': ''}]},
                {'title': 'YESTERDAY', 'length': 180000, 'score': 100,
                 'artist-credit': [{'name': 'THE BEATLES', 'joinphrase': ''}]},
            ]
        }
        with mock.patch.object(sd.time, 'sleep'):
            self.assertIsNone(resolver.lookup_names('THE BEATLES', 'YESTERDAY', 180))

    def test_musicbrainz_cache_preserves_punctuation(self):
        resolver = sd.MetadataResolver()
        calls = []
        resolver._get_json = lambda url: calls.append(url) or {'recordings': []}
        with mock.patch.object(sd.time, 'sleep'):
            self.assertIsNone(resolver.lookup_names('A-B', 'TRACK', 180))
            self.assertIsNone(resolver.lookup_names('A B', 'TRACK', 180))
        self.assertEqual(len(calls), 2)


if __name__ == '__main__':
    unittest.main()