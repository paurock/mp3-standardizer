# -*- coding: utf-8 -*-
"""Broken Russian tags and transliteration."""
import os
import shutil
import struct
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ['MP3STANDARDIZER_LANG'] = 'en'

from mp3standardizer.core.cyrillic import fix_text, looks_translit, same_name, split_title, to_cyrillic  # noqa: E402
from mp3standardizer.core import standardize as sd  # noqa: E402
from mp3standardizer.core.standardize import title_case  # noqa: E402
from tests.helpers import make_mp3  # noqa: E402


def broken(text):
    return text.encode('cp1251').decode('latin-1')


class EncodingTests(unittest.TestCase):
    NAMES = ('Кино', 'Группа крови', 'ДДТ', 'Ночь', 'Яблоко', 'Я свободен', 'Ёлка', 'Руки Вверх', 'Чужие губы',
             'Кино feat. DJ Smash', 'Любэ - Батяня комбат', 'ЧЁРНЫЕ ГЛАЗА', 'Моя любовь (Remix 2005)', 'Мумий Тролль')

    def test_cp1251_read_as_latin(self):
        for name in self.NAMES:
            self.assertEqual(fix_text(broken(name)), name)

    def test_case_changed_by_an_earlier_version(self):
        for name in self.NAMES:
            # exactly what versions before 1.3.0 wrote to the file
            self.assertEqual(title_case(fix_text(title_case(broken(name)))), title_case(name), name)

    def test_name_reported_by_a_user(self):
        self.assertEqual(title_case(fix_text('Â Ëåñó Ðîäèëàñü ¸Ëî÷Êà. - Ðåìèêñ')), 'В Лесу Родилась Ёлочка. - Ремикс')

    def test_utf16_with_swapped_bytes(self):
        self.assertEqual(fix_text('一䤀䰀䔀吀吀伀 - ᬄ䌄䜄 䄄㸄㬄㴄䘄〄 㜄㸄㬄㸄䈄㸄㌄㸄'), 'NILETTO - Луч солнца золотого')
        self.assertEqual(fix_text('䜀攀漀爀最攀 䬀愀氀氀椀猀 - ᄄ㔄㬄㸄㌄㸄䀄䰄㔄'), 'George Kallis - Белогорье')
        for name in self.NAMES:
            if len(name) > 2:
                self.assertEqual(fix_text(name.encode('utf-16-be').decode('utf-16-le')), name)
        for name in ('坂本龍一', '一二三', '王菲 - 红豆', '椎名林檎', '방탄소년단', 'Ёлки ♥', '宇多田ヒカル - First Love', '一', '丁'):
            self.assertEqual(fix_text(name), name)
        body = b'\x01' + 'Луч солнца'.encode('utf-16-be')  # without the mark of the byte order
        self.assertEqual(fix_text(sd.decode_text(body)), 'Луч солнца')

    def test_utf8_read_as_something_else(self):
        for name in self.NAMES:
            if len(name) > 4:
                self.assertEqual(fix_text(name.encode('utf-8').decode('latin-1')), name)
        self.assertEqual(fix_text('Кино группа'.encode('utf-8').decode('cp1251')), 'Кино группа')

    def test_other_text_is_not_touched(self):
        for name in ('Beyoncé', 'Mötley Crüe', 'Sigur Rós', 'Björk', 'Motörhead', 'Céline Dion', 'Où Est Le Soleil',
                     'Café Del Mar', 'Señorita', 'Röyksopp', 'À La Folie', 'Mylène Farmer', 'Ünal', 'Группа крови', 'Кино',
                     'Рэп РС', 'РАСПРОДАЖА', 'Россия', 'Ёлка', 'Abc', '', 'Straße', 'Größe', 'naïve', 'Ás', 'Até Já'):
            self.assertEqual(fix_text(name), name)


class TransliterationTests(unittest.TestCase):
    def test_same_name(self):
        for latin, russian in (('Gruppa krovi', 'Группа крови'), ('Ruki Vverh', 'Руки Вверх!'), ('Lyubov', 'Любовь'),
                               ('Lubov', 'Любовь'), ('Ljubov', 'Любовь'), ('Zvezda po imeni Solntse', 'Звезда по имени Солнце'),
                               ('Chernyy bumer', 'Чёрный бумер'), ('Cherniy bumer', 'Чёрный бумер'), ('Mumiy Troll', 'Мумий Тролль'),
                               ('Nochnye snaypery', 'Ночные снайперы'), ('Zhuki', 'Жуки'), ('Batareyka', 'Батарейка'),
                               ('Batarejka', 'Батарейка'), ('4ernaya', 'Чёрная'), ('Schast\'e', 'Счастье')):
            self.assertTrue(same_name(latin, russian), (latin, russian))
        for latin, other in (('Gruppa krovi', 'Группа любви'), ('Kino', 'Kino'), ('Zhuki', 'Руки'), ('Love', 'Любовь')):
            self.assertFalse(same_name(latin, other), (latin, other))

    def test_which_titles_are_looked_up(self):
        for title in ('Gruppa krovi', 'Batareyka', 'Krasavchik (DJ Remix)', 'Kukushka', 'Vladimirskiy tsentral'):
            self.assertTrue(looks_translit(title), title)
        for title in ('Back In Black', 'The Final Countdown', "Don't Stop", 'Everytime We Touch', 'Группа крови', 'Mr. Vain (You)',
                      'Kiss Me', 'Ai', 'Running', 'Forever Young', 'Queen', '123'):
            self.assertFalse(looks_translit(title), title)

    def test_helpers(self):
        self.assertEqual(split_title('Krasavchik (DJ Remix)'), ('Krasavchik', ' (DJ Remix)'))
        self.assertEqual(split_title('(Intro)'), ('(Intro)', ''))
        self.assertEqual(to_cyrillic('Gruppa krovi'), 'группа крови')
        self.assertEqual(to_cyrillic('Zhuki'), 'жуки')



class Catalog:
    """Answers of the three services for the tests."""

    def __init__(self, tracks):
        self.tracks, self.urls = tracks, []

    def __call__(self, url):
        self.urls.append(url)
        if 'itunes' in url:
            return {'results': [{'artistName': a, 'trackName': t, 'trackTimeMillis': s * 1000} for a, t, s in self.tracks]}
        raise OSError('not available')


class RunTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.music = os.path.join(self.dir, 'music')
        os.makedirs(self.music)
        patcher = mock.patch.dict(os.environ, {'MP3STANDARDIZER_DATA_DIR': os.path.join(self.dir, 'data')})
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_all(self, catalog=None, **options):
        with mock.patch.object(sd.MetadataResolver, '_get_json', side_effect=catalog or OSError('offline')), \
                mock.patch.object(sd.MetadataResolver, 'lookup', return_value=None), \
                mock.patch.object(sd.time, 'sleep'):
            return sd.process_folder(self.music, online=catalog is not None, log=lambda _m: None, skip_processed=True,
                                     **options)

    def names(self):
        return sorted(os.listdir(self.music))

    def info(self, name):
        return sd.read_mp3_info(os.path.join(self.music, name))

    def test_tags_in_cp1251(self):
        path = os.path.join(self.music, 'x.mp3')
        frames = b''.join(fid + struct.pack('>I', len(text) + 1) + b'\0\0\0' + text for fid, text in (
            (b'TIT2', 'Группа крови'.encode('cp1251')), (b'TPE1', 'Кино'.encode('cp1251')),
            (b'TPE2', 'Кино'.encode('cp1251')), (b'TCOM', 'Beyoncé'.encode('latin-1'))))
        with open(path, 'wb') as f:
            f.write(b'ID3\x03\0\0' + sd.make_syncsafe(len(frames)) + frames + b'\xff\xfb\x90\0' + b'a' * 3000)
        self.run_all()
        self.assertEqual(self.names(), ['Кино - Группа Крови.mp3'])
        info = self.info('Кино - Группа Крови.mp3')
        self.assertEqual((info['artist'], info['title'], info['repaired']), ('Кино', 'Группа Крови', []))
        self.assertEqual({fid: sd.decode_text(body) for fid, body in info['extras']}, {'TPE2': 'Кино', 'TCOM': 'Beyoncé'})

    def test_file_broken_by_an_earlier_version_is_repaired_by_the_next_run(self):
        make_mp3(os.path.join(self.music, 'x.mp3'), 'Â Ëåñó Ðîäèëàñü ¸Ëî÷Êà.', 'Ðåìèêñ', 1)
        with mock.patch.object(sd, 'fix_text', side_effect=lambda text: text):  # as before 1.3.0
            self.run_all()
        self.assertEqual(self.names(), ['Â Ëåñó Ðîäèëàñü ¸Ëî÷Êà. - Ðåìèêñ.mp3'])
        self.run_all()  # not skipped although the log says that it is done
        self.assertEqual(self.names(), ['В Лесу Родилась Ёлочка. - Ремикс.mp3'])
        summary = self.run_all()
        self.assertEqual(summary['skipped'], 1)

    def test_transliteration_needs_a_match_in_the_catalog(self):
        make_mp3(os.path.join(self.music, 'a.mp3'), 'Kino', 'Gruppa krovi', 1, kbps=128, seconds=10)
        make_mp3(os.path.join(self.music, 'b.mp3'), 'Zhuki', 'Batareyka', 2, kbps=128, seconds=10)
        make_mp3(os.path.join(self.music, 'c.mp3'), 'Madonna', 'Frozen', 3, kbps=128, seconds=10)
        make_mp3(os.path.join(self.music, 'd.mp3'), 'Ruki Vverh', 'Kroshka moya (DJ Remix)', 4, kbps=128, seconds=10)
        catalog = Catalog([('Кино', 'Группа крови', 10), ('Жуки', 'Батарейка', 200), ('Мадонна', 'Фрозен шоу', 10),
                           ('Руки Вверх!', 'Крошка моя', 250)])
        self.run_all(catalog)
        self.assertIn('Kino - Gruppa Krovi.mp3', self.names())  # the option is off
        self.assertEqual(catalog.urls, [])
        # with the option the same files are looked at again; the length of "Батарейка" does not match
        summary = self.run_all(catalog, fix_translit=True)
        self.assertEqual(self.names(), ['Madonna - Frozen.mp3', 'Zhuki - Batareyka.mp3', 'Кино - Группа Крови.mp3',
                                        'Руки Вверх! - Крошка Моя (Dj Remix).mp3'])
        guess, = [r['notes'] for r in summary['records'] if r['dst'].startswith('Zhuki')]
        self.assertIn('жуки - батарейка', ' '.join(guess))
        count = len(catalog.urls)
        self.run_all(catalog, fix_translit=True)
        self.assertEqual(len(catalog.urls), count)  # nothing is asked twice

    def test_artist_the_user_already_has_in_cyrillic(self):
        make_mp3(os.path.join(self.music, 'ДДТ - Дождь.mp3'), 'ДДТ', 'Дождь', 1)
        make_mp3(os.path.join(self.music, 'b.mp3'), 'DDT', 'Осень', 2)
        make_mp3(os.path.join(self.music, 'c.mp3'), 'Kino', 'Осень', 3)
        self.run_all(fix_translit=True)
        self.assertEqual(self.names(), ['Kino - Осень.mp3', 'ДДТ - Дождь.mp3', 'ДДТ - Осень.mp3'])


if __name__ == '__main__':
    unittest.main()
