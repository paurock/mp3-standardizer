#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Ядро стандартизации: имена MP3 и теги ID3 по стандарту библиотеки DJ.

Чистый Python (только стандартная библиотека), без Tkinter и без привязки к ОС:
  * имя файла -> "Исполнитель - Название.mp3" (без мусора, без _ и числовых хвостов);
  * теги -> ID3v2.3, UTF-16 с BOM и нулём, TIT2/TPE1/[TRCK]/TALB/[TPOS]/TDRC/TCON,
    полезные доп. кадры сохраняются, TYER/TDAT и ID3v1 удаляются, рекламный мусор чистится;
  * обложка-заглушка muzmo.ru заменяется настоящей, отсутствующая обложка добавляется;
  * если альбом/год/жанр отсутствуют или альбом — сборник, ищет оригинальный релиз
    в Deezer/iTunes по названию, исполнителю и длительности трека;
  * опционально нумерует файлы "10. ", "20. ", ... по времени добавления и пишет TRCK;
  * спорные файлы помечает для ручной проверки;
  * звук не трогает, оригиналы складывает в резервную копию.

Основная точка входа: process_folder(...). Окно — в mp3standardizer.ui.standardizer_app,
командная строка — mp3standardizer.cli (mp3std standardize ...).
"""
import glob
import hashlib
import io
import json
import os
import re
import shutil
import struct
import sys
import time
import urllib.parse
import urllib.request

from . import mixxx as mx
from .paths import backup_base_dir, file_added_ns
from .settings import load_settings, save_settings  # noqa: F401  (реэкспорт для совместимости)

USER_AGENT = 'MP3Standardizer/1.0.0 (https://github.com/paurock/mp3-standardizer)'
STUB_MD5S = {'dfb57101e4ec83f5cae72bc0f28d155f'}
STUB_PNG_SIZES = {85873}
GENRE_ALLOWED = ['Pop', 'Dance', 'Rock', 'Chanson', 'Folk', 'Hip-Hop/Rap', 'Soundtrack', 'Pop/Latin Music']
EXTRA_KEEP = ('TBPM', 'TLEN', 'TPE2', 'TCOM', 'TIT1', 'TPUB', 'TSRC', 'TKEY', 'TXXX', 'GEOB', 'POPM', 'PCNT')

_JUNK_SITE_RE = re.compile(
    r'[\[\(]?\s*(?:https?://)?(?:www\.)?'
    r'(?:muzmo\.ru|zaycev\.net|hotplayer\.ru|muzofond\.\w+|zvukoff\.ru|mp3party\.\w+|'
    r'top100\.\w+|kissfm\.\w+|detskie-pesni\.\w+|zvuq\.\w+|mp3\.\w+|music\.\w+)'
    r'\s*[\]\)]?', re.I)
_COMPILATION_RE = re.compile(
    r'сборник|сборн|лучши[хе](?:\s+\S+){0,3}\s+пес(?:ен|н)|золотые песни|золотая коллекция|караоке|хит|'
    r'best|collection|hits|greatest|essential|now that|gold|антология|легенды|дискотека|плейлист|'
    r'популярн|топ[- ]?\d|charts?|singles?|the very|все звёзды|все звезды|новогодн', re.I)

_TRANSLIT = {
    'а': 'a', 'б': 'b', 'в': 'v', 'г': 'g', 'д': 'd', 'е': 'e', 'ё': 'e', 'ж': 'zh', 'з': 'z',
    'и': 'i', 'й': 'y', 'к': 'k', 'л': 'l', 'м': 'm', 'н': 'n', 'о': 'o', 'п': 'p', 'р': 'r',
    'с': 's', 'т': 't', 'у': 'u', 'ф': 'f', 'х': 'kh', 'ц': 'ts', 'ч': 'ch', 'ш': 'sh',
    'щ': 'shch', 'ъ': '', 'ы': 'y', 'ь': '', 'э': 'e', 'ю': 'yu', 'я': 'ya',
}
_DANCE_ARTISTS = (
    'ace of base', 'aqua', 'e-type', 'dj bobo', 'ice mc', 'paradisio', 'tiggy', 'heath hunter',
    'amadin', 'cassandra', 'ragga 2 sunshine', '2 unlimited', 'snap', 'hadaway', 'la bouche',
    'masterboy', 'mr. president', 'real mccoy', 'scatman', 'vengaboys', 'eiffel 65', 'gala',
    'corona', 'capella', 'culture beat', 'magic affair', 'fun factory', 'dr. alban', 'army of lovers',
    'rednex', 'haddaway', 'ace of base', 'sash!', 'sash', 'modo', 'mr president', 'dj sammy',
)


def translit_ru(s):
    return ''.join(_TRANSLIT.get(ch, ch) for ch in s.lower())


def compact_key(s):
    return re.sub(r'\s+', '', norm_key(s))


def _setup_stdout():
    if sys.stdout is not None and hasattr(sys.stdout, 'buffer'):
        try:
            sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
        except Exception:
            pass


_setup_stdout()

# --------------------------------------------------------------------------- ID3


def read_syncsafe(b):
    return (b[0] << 21) | (b[1] << 14) | (b[2] << 7) | b[3]


def make_syncsafe(n):
    return bytes([(n >> 21) & 0x7F, (n >> 14) & 0x7F, (n >> 7) & 0x7F, n & 0x7F])


def parse_id3(raw):
    if raw[:3] != b'ID3' or len(raw) < 10:
        return 0, 0, []
    ver_major = raw[3]
    flags = raw[5]
    size = read_syncsafe(raw[6:10])
    end = min(10 + size, len(raw))
    pos = 10
    if flags & 0x40 and pos + 4 <= end:
        if ver_major == 4:
            pos += read_syncsafe(raw[pos:pos + 4])
        else:
            pos += 4 + struct.unpack('>I', raw[pos:pos + 4])[0]
    frames = []
    while pos + 10 <= end:
        fid = raw[pos:pos + 4]
        if fid == b'\x00\x00\x00\x00' or not re.match(rb'^[A-Z0-9]{4}$', fid):
            break
        if ver_major == 4:
            fsize = read_syncsafe(raw[pos + 4:pos + 8])
        else:
            fsize = struct.unpack('>I', raw[pos + 4:pos + 8])[0]
        fflags = raw[pos + 8:pos + 10]
        body = raw[pos + 10:pos + 10 + fsize]
        if len(body) < fsize:
            break
        frames.append({'id': fid.decode('latin-1'), 'flags': fflags, 'body': body})
        pos += 10 + fsize
    return end, ver_major, frames


def split_tail(raw, tag_end):
    tail = raw[tag_end:]
    had_v1 = len(tail) >= 128 and tail[-128:-125] == b'TAG'
    if had_v1:
        tail = tail[:-128]
    return tail, had_v1


def decode_text(body):
    enc = body[0]
    data = body[1:]
    if enc == 0:
        s = data.decode('latin-1', 'replace')
    elif enc == 1:
        s = data.decode('utf-16', 'replace')
    elif enc == 2:
        s = data.decode('utf-16-be', 'replace')
    else:
        s = data.decode('utf-8', 'replace')
    return s.rstrip('\x00')


def decode_apic_full(body):
    enc = body[0]
    me = body.index(b'\x00', 1)
    mime = body[1:me].decode('latin-1', 'replace')
    rest = body[me + 1:]
    ptype = rest[0]
    rest = rest[1:]
    if enc in (1, 2):
        i = 0
        while i + 1 < len(rest) and rest[i:i + 2] != b'\x00\x00':
            i += 2
        desc = rest[:i].decode('utf-16', 'replace').rstrip('\x00')
        img = rest[i + 2:]
    else:
        p = rest.find(b'\x00')
        desc = rest[:p].decode('latin-1', 'replace')
        img = rest[p + 1:]
    return {'mime': mime, 'ptype': ptype, 'desc': desc, 'img': img, 'body': body}


def make_text(fid, text):
    body = b'\x01\xff\xfe' + str(text).encode('utf-16-le') + b'\x00\x00'
    return fid.encode('ascii') + struct.pack('>I', len(body)) + b'\x00\x00' + body


def make_apic(img):
    if img[:3] == b'\xff\xd8\xff':
        mime = 'image/jpeg'
    elif img[:8] == b'\x89PNG\r\n\x1a\n':
        mime = 'image/png'
    else:
        raise ValueError('cover is neither JPEG nor PNG')
    body = b'\x00' + mime.encode('ascii') + b'\x00' + b'\x03' + b'cover\x00' + img
    return b'APIC' + struct.pack('>I', len(body)) + b'\x00\x00' + body


def apic_is_stub(apic):
    if not apic:
        return False
    img = apic.get('img') or b''
    if hashlib.md5(img).hexdigest() in STUB_MD5S:
        return True
    if apic.get('mime') == 'image/png' and len(img) in STUB_PNG_SIZES:
        return True
    return False


# --------------------------------------------------------------------------- audio


def mpeg_duration(audio):
    """Точная длительность по кадрам MPEG (Layer III), без ffmpeg."""
    n = len(audio)
    br_v1 = [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 0]
    br_v2 = [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160, 0]
    sr_tab = {3: [44100, 48000, 32000], 2: [22050, 24000, 16000], 0: [11025, 12000, 8000]}
    pos = 0
    while pos + 4 <= n and not (audio[pos] == 0xFF and (audio[pos + 1] & 0xE0) == 0xE0):
        pos += 1
    total = 0.0
    frames = 0
    first_br = None
    while pos + 4 <= n:
        b1 = audio[pos + 1]
        b2 = audio[pos + 2]
        if audio[pos] == 0xFF and (b1 & 0xE0) == 0xE0:
            ver = (b1 >> 3) & 3
            layer = (b1 >> 1) & 3
            br_idx = (b2 >> 4) & 0xF
            sr_idx = (b2 >> 2) & 3
            pad = (b2 >> 1) & 1
            if ver == 1 or layer != 1 or sr_idx == 3 or br_idx in (0, 15):
                pos += 1
                continue
            sr = sr_tab[ver][sr_idx]
            if ver == 3:
                br = br_v1[br_idx] * 1000
                samples = 1152
                flen = 144 * br // sr + pad
            else:
                br = br_v2[br_idx] * 1000
                samples = 576
                flen = 72 * br // sr + pad
            if flen < 24 or pos + flen > n:
                pos += 1
                continue
            total += samples / sr
            frames += 1
            if first_br is None:
                first_br = br
            pos += flen
        else:
            pos += 1
    if frames >= 10:
        return total
    if first_br:
        return n * 8 / first_br
    return None


# --------------------------------------------------------------------------- text utils


def clean_text(s):
    if not s:
        return ''
    s = str(s).replace('\x00', ' ').strip()
    s = _JUNK_SITE_RE.sub(' ', s)
    s = re.sub(r'^\s*\d{1,4}_\s*', '', s)
    s = re.sub(r'\s+', ' ', s).strip(' -_')
    s = re.sub(r'\s+([,.;:!?])', r'\1', s)
    return s


def sanitize_name(name):
    ext = ''
    if name.lower().endswith('.mp3'):
        name, ext = name[:-4], name[-4:]
    # '?' в именах Windows запрещён, но в названиях песен это обычный вопросительный знак —
    # убираем его (иначе на конце имени появлялся бы уродливый дефис)
    name = name.replace('?', ' ')
    name = re.sub(r'[<>:"/\\|*\x00-\x1f]', '-', name)
    name = re.sub(r'\s+', ' ', name)
    name = re.sub(r'[\s\-]+$', '', name)
    name = re.sub(r'^[\s\-]+', '', name)
    return name + ext


def is_junk_album(a):
    a = clean_text(a)
    low = a.lower()
    if not low:
        return True
    if low in ('сборник', 'сборник песен', 'разное', 'музыка', 'mp3', 'unknown', 'unknown album', '[unknown]', 'без альбома'):
        return True
    if _JUNK_SITE_RE.search(a):
        return True
    return False


def looks_like_compilation(a):
    a = clean_text(a)
    if not a:
        return False
    if _COMPILATION_RE.search(a):
        return True
    return False


def norm_key(s):
    s = clean_text(s).lower().replace('ё', 'е')
    s = re.sub(r'[^\w\s]', ' ', s)
    return re.sub(r'\s+', ' ', s).strip()


def _case_key(s):
    """Сравнение регистра без удаления значимой пунктуации."""
    return re.sub(r'\s+', ' ', clean_text(s)).lower()


def is_all_caps(s):
    """True, если строка содержит буквы и все они в верхнем регистре."""
    letters = [ch for ch in clean_text(s) if ch.isalpha()]
    return bool(letters) and all(ch.isupper() for ch in letters)



def title_case(s):
    """Привести название трека к регистру Названия Песни."""
    word_re = re.compile(r"[^\W\d_]+(?:['’][^\W\d_]+)*", re.UNICODE)
    return word_re.sub(lambda match: match.group(0).lower().capitalize(), clean_text(s))


_DOTTED_INITIALS_RE = re.compile(r'(?:[^\W\d_]\.){2,}', re.UNICODE)


def artist_case(s):
    """Нормализовать регистр полного имени исполнителя по числу букв."""
    artist = clean_text(s)
    if not artist:
        return ''
    letter_count = sum(char.isalpha() for char in artist)
    if letter_count <= 4 or _DOTTED_INITIALS_RE.fullmatch(artist):
        return artist
    return title_case(artist)


def title_keys(s):
    s = clean_text(s).lower().replace('ё', 'е')
    full = re.sub(r'[^\w\s]', ' ', s)
    full = re.sub(r'\s+', ' ', full).strip()
    base = re.sub(r'\s*[\(\[][^\)\]]*[\)\]]\s*', ' ', s)
    base = re.sub(r'[^\w\s]', ' ', base)
    base = re.sub(r'\s+', ' ', base).strip()
    return base, full


def artist_tokens(s):
    s = clean_text(s).lower().replace('ё', 'е')
    s = re.sub(r'[\(\[][^\)\]]*[\)\]]', ' ', s)
    parts = re.split(r'\s*(?:,|&|/|\bfeat\.?\b|\bft\.?\b|\bfeaturing\b|\bvs\.?\b|\sи\s|\bx\s)\s*', s)
    toks = set()
    for p in parts:
        p = re.sub(r'[^\w\s]', ' ', p)
        p = re.sub(r'\s+', ' ', p).strip()
        if p and p not in ('the', 'и'):
            toks.add(p)
    return toks


def normalize_genre(g):
    g = clean_text(g)
    if g in GENRE_ALLOWED:
        return g
    low = g.lower()
    if not low:
        return ''
    explicit = {'pop/rock': 'Pop', 'pop rock': 'Pop', 'pop-rock': 'Pop', 'pop/latin music': 'Pop/Latin Music',
                'rnb': 'Pop', 'r&b': 'Pop', 'rhythm and blues': 'Pop'}
    for k, v in explicit.items():
        if k in low:
            return v
    table = [('hip-hop', 'Hip-Hop/Rap'), ('hip hop', 'Hip-Hop/Rap'), ('rap', 'Hip-Hop/Rap'),
             ('chanson', 'Chanson'), ('шансон', 'Chanson'), ('soundtrack', 'Soundtrack'),
             ('latin', 'Pop/Latin Music'), ('latino', 'Pop/Latin Music'), ('folk', 'Folk'),
             ('world', 'Folk'), ('dance', 'Dance'), ('electronic', 'Dance'), ('electro', 'Dance'),
             ('house', 'Dance'), ('rock', 'Rock'), ('pop', 'Pop')]
    for sub, v in table:
        if sub in low:
            return v
    return ''


def map_deezer_genre(gid):
    return {132: 'Pop', 152: 'Rock', 116: 'Hip-Hop/Rap', 106: 'Dance', 85: 'Rock', 113: 'Pop',
            165: 'Pop', 129: 'Pop', 6: 'Pop', 129: 'Pop'}.get(gid, '')


def guess_genre(artist, album, title):
    text = f'{artist} {album} {title}'.lower()
    artist_low = artist.lower()
    if any(a in artist_low for a in _DANCE_ARTISTS):
        return 'Dance'
    if re.search(r'(^|[^а-яё])рок([^а-яё]|$)|рок-|рок\b|\brock\b|\bрок\b', text):
        return 'Rock'
    if 'шансон' in text or 'chanson' in text:
        return 'Chanson'
    if re.search(r'дискотек|dance|дэнс|данс|eurodance|евродэнс', text):
        return 'Dance'
    return 'Pop'

# --------------------------------------------------------------------------- online metadata


class MetadataResolver:
    def __init__(self, timeout=15):
        self.timeout = timeout
        self.album_cache = {}
        self.cover_cache = {}
        self.musicbrainz_cache = {}
        self.last_musicbrainz_request = 0.0
        self.last_error = ''

    def _get_json(self, url):
        req = urllib.request.Request(url, headers={'User-Agent': USER_AGENT, 'Accept': 'application/json'})
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            data = r.read()
        return json.loads(data.decode('utf-8'))

    def get_cover(self, url):
        if not url:
            return None
        if url in self.cover_cache:
            return self.cover_cache[url]
        try:
            req = urllib.request.Request(url, headers={'User-Agent': USER_AGENT})
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                img = r.read(2_500_000)
        except Exception:
            self.cover_cache[url] = None
            return None
        if img[:3] == b'\xff\xd8\xff' or img[:8] == b'\x89PNG\r\n\x1a\n':
            self.cover_cache[url] = img
            return img
        self.cover_cache[url] = None
        return None

    def _deezer_album(self, aid):
        if aid in self.album_cache:
            return self.album_cache[aid]
        det = None
        try:
            d = self._get_json(f'https://api.deezer.com/album/{aid}')
            if isinstance(d, dict) and 'error' not in d:
                det = d
        except Exception as e:
            self.last_error = str(e)
        self.album_cache[aid] = det
        return det

    def _match_texts(self, artist, title, cand_artist, cand_title):
        t_base, t_full = title_keys(title)
        c_base, c_full = title_keys(cand_title)
        title_ok = bool(t_base) and (c_base == t_base or c_full == t_full)
        if not title_ok and t_base and compact_key(title) == compact_key(cand_title):
            title_ok = True
        if not title_ok and len(t_base) >= 5 and (t_base in c_base or c_base in t_base):
            title_ok = True
        if not title_ok:
            return False
        a_tokens = artist_tokens(artist)
        c_tokens = artist_tokens(cand_artist)
        if a_tokens & c_tokens:
            return True
        a_tr = {translit_ru(t) for t in a_tokens}
        c_tr = {translit_ru(t) for t in c_tokens}
        if a_tr & c_tr:
            return True
        low = clean_text(cand_artist).lower()
        low_tr = translit_ru(low)
        return any(tok and (tok in low or translit_ru(tok) in low_tr) for tok in a_tokens)

    def _deezer(self, artist, title, duration):
        out = []
        raw = []
        queries = [f'{artist} {title}', title]
        comp = re.sub(r'\s+', '', title)
        if comp and comp != title:
            queries.append(comp)
        for q in queries:
            try:
                d = self._get_json('https://api.deezer.com/search?' + urllib.parse.urlencode({'q': q, 'limit': 30}))
            except Exception as e:
                self.last_error = str(e)
                continue
            raw.extend(d.get('data') or [])
            if raw:
                break
        picked = {}
        for t in raw:
            ta = (t.get('artist') or {}).get('name') or ''
            tt = t.get('title') or ''
            if not self._match_texts(artist, title, ta, tt):
                continue
            dur = t.get('duration')
            if duration and dur and abs(duration - dur) > 6.0:
                continue
            alb = t.get('album') or {}
            aid = alb.get('id')
            if not aid:
                continue
            if aid not in picked:
                picked[aid] = {'title': tt, 'artist': ta, 'duration': dur, 'album': alb.get('title') or '',
                               'cover': alb.get('cover_xl') or alb.get('cover_big') or alb.get('cover_medium'),
                               'source': 'deezer'}
        for aid, base in list(picked.items())[:10]:
            det = self._deezer_album(aid)
            if not det:
                continue
            c = dict(base)
            c['album'] = det.get('title') or base['album']
            y = (det.get('release_date') or '')[:4]
            c['year'] = y if y.isdigit() else ''
            c['cover'] = det.get('cover_xl') or det.get('cover_big') or base['cover']
            c['genre'] = map_deezer_genre(det.get('genre_id'))
            c['artist'] = (det.get('artist') or {}).get('name') or base['artist']
            c['nb_tracks'] = det.get('nb_tracks') or 0
            c['record_type'] = det.get('record_type') or ''
            out.append(c)
        return out

    def _itunes(self, artist, title, duration):
        out = []
        try:
            d = self._get_json('https://itunes.apple.com/search?' + urllib.parse.urlencode(
                {'term': f'{artist} {title}', 'entity': 'song', 'limit': 30, 'country': 'US'}))
        except Exception as e:
            self.last_error = str(e)
            return out
        for r in d.get('results') or []:
            ta = r.get('artistName') or ''
            tt = r.get('trackName') or ''
            if not self._match_texts(artist, title, ta, tt):
                continue
            ms = r.get('trackTimeMillis')
            dur = ms / 1000.0 if ms else None
            if duration and dur and abs(duration - dur) > 6.0:
                continue
            art = r.get('artworkUrl100') or ''
            cover = art.replace('100x100bb', '600x600bb').replace('100x100', '600x600') if art else ''
            y = (r.get('releaseDate') or '')[:4]
            out.append({'title': tt, 'artist': ta, 'duration': dur, 'album': r.get('collectionName') or '',
                        'year': y if y.isdigit() else '', 'cover': cover,
                        'genre': normalize_genre(r.get('primaryGenreName') or ''), 'source': 'itunes',
                        'nb_tracks': r.get('trackCount') or 0, 'record_type': ''})
        return out

    def _musicbrainz_names(self, artist, title, duration):
        """Найти точное совпадение записи в MusicBrainz и вернуть её официальные credit/title."""
        key = (_case_key(artist), _case_key(title), round(duration or 0))
        if key in self.musicbrainz_cache:
            return self.musicbrainz_cache[key]

        # MusicBrainz ограничивает частоту запросов одним запросом в секунду на IP.
        wait = 1.1 - (time.monotonic() - self.last_musicbrainz_request)
        if wait > 0:
            time.sleep(wait)

        def phrase(value):
            return '"' + str(value).replace('\\', '\\\\').replace('"', '\\"') + '"'

        query = f'recording:{phrase(title)} AND artist:{phrase(artist)}'
        url = 'https://musicbrainz.org/ws/2/recording/?' + urllib.parse.urlencode(
            {'query': query, 'fmt': 'json', 'limit': 10})
        try:
            self.last_musicbrainz_request = time.monotonic()
            data = self._get_json(url)
        except Exception as exc:
            self.last_error = str(exc)
            self.musicbrainz_cache[key] = None
            return None

        matches = []
        for recording in data.get('recordings') or []:
            candidate_title = clean_text(recording.get('title') or '')
            credits = recording.get('artist-credit') or []
            candidate_artist = ''.join(
                (credit.get('name') or (credit.get('artist') or {}).get('name') or '')
                + (credit.get('joinphrase') or '')
                for credit in credits if isinstance(credit, dict)
            ).strip()
            if not candidate_title or not candidate_artist:
                continue
            # Для автоматической замены регистра принимаем только точное совпадение
            # исполнителя и названия без учёта регистра, но с сохранением пунктуации.
            if _case_key(candidate_title) != _case_key(title):
                continue
            if _case_key(candidate_artist) != _case_key(artist):
                continue
            length = recording.get('length')
            seconds = length / 1000.0 if isinstance(length, (int, float)) else None
            if duration and seconds and abs(duration - seconds) > 8.0:
                continue
            matches.append({
                'title': candidate_title,
                'artist': candidate_artist,
                'duration': seconds,
                'score': recording.get('score') or 0,
                'source': 'musicbrainz',
            })

        if not matches:
            result = None
        else:
            best_score = max(item['score'] for item in matches)
            best_matches = [item for item in matches if item['score'] == best_score]
            spellings = {(item['artist'], item['title']) for item in best_matches}
            # Несколько вариантов написания с одинаковым лучшим score — неоднозначность.
            result = best_matches[0] if len(spellings) == 1 else None
        self.musicbrainz_cache[key] = result
        return result

    def lookup_names(self, artist, title, duration):
        """Возвращает написание исполнителя/композиции только при точном совпадении."""
        if not artist or not title:
            return None
        return self._musicbrainz_names(artist, title, duration)

    def lookup(self, artist, title, duration, existing_album=''):
        cands = []
        cands.extend(self._deezer(artist, title, duration))
        cands.extend(self._itunes(artist, title, duration))
        if not cands:
            return None
        t_base, t_full = title_keys(title)
        best_by_album = {}
        for c in cands:
            c_base, c_full = title_keys(c.get('title', ''))
            full_eq = bool(t_full) and (c_full == t_full or compact_key(title) == compact_key(c.get('title', '')))
            score = (10 if full_eq else 5) + 20
            c = dict(c)
            c['score'] = score
            key = (norm_key(c.get('album', '')), c.get('year', ''))
            if key not in best_by_album or score > best_by_album[key]['score']:
                best_by_album[key] = c
        items = list(best_by_album.values())
        if not items:
            return None
        ex_album = clean_text(existing_album)
        prefer_existing = bool(ex_album) and not is_junk_album(ex_album) and not looks_like_compilation(ex_album)
        if prefer_existing:
            ex_key = norm_key(ex_album)
            for c in sorted(items, key=lambda x: (-x['score'], x.get('year') or '9999')):
                if norm_key(c.get('album', '')) == ex_key:
                    return c
        max_score = max(c['score'] for c in items)
        top = [c for c in items if c['score'] == max_score]
        non_comp = [c for c in top if not looks_like_compilation(c.get('album', ''))]
        if non_comp:
            top = non_comp

        def _aux(c):
            t = clean_text(c.get('album', '')).lower()
            if c.get('record_type') in ('single', 'ep'):
                return True
            return bool(re.search(r'remix|remixes|\bsingle\b|\bep\b|maxi|karaoke|tribute|instrumental|'
                                  r'acoustic|\blive\b|минус|караоке', t))

        non_aux = [c for c in top if not _aux(c)]
        if non_aux:
            top = non_aux
        dz = [c for c in top if c.get('source') == 'deezer']
        if dz:
            top = dz
        top.sort(key=lambda c: (int(c['year']) if str(c.get('year', '')).isdigit() else 9999,
                                norm_key(c.get('album', ''))))
        return top[0]


def _artist_norm(s):
    s = re.sub(r'[^\w\s]', ' ', clean_text(s).lower().replace('ё', 'е'))
    return re.sub(r'\s+', ' ', s).strip()


def canonical_artist(existing, candidate):
    """Если кандидат — то же имя (с точностью до регистра/пунктуации) и в той же письменности, взять написание из базы."""
    cand = clean_text(candidate or '')
    if not cand:
        return existing
    e = clean_text(existing)
    if bool(re.search(r'[а-яё]', e.lower())) != bool(re.search(r'[а-яё]', cand.lower())):
        return e
    if _artist_norm(e) == _artist_norm(cand):
        return cand
    parts = [p.strip() for p in e.split(',')]
    if len(parts) > 1 and _artist_norm(parts[0]) == _artist_norm(cand):
        return ', '.join([cand] + parts[1:])
    return e


def canonical_title(existing, candidate):
    """Принимать написание из базы только для того же названия и той же письменности."""
    current = clean_text(existing)
    canonical = clean_text(candidate or '')
    if not current or not canonical:
        return current
    if bool(re.search(r'[а-яё]', current.lower())) != bool(re.search(r'[а-яё]', canonical.lower())):
        return current
    return canonical if _case_key(current) == _case_key(canonical) else current


# --------------------------------------------------------------------------- file analysis


def read_mp3_info(path):
    raw = open(path, 'rb').read()
    tag_end, ver, frames = parse_id3(raw)
    audio, had_v1 = split_tail(raw, tag_end)

    def get_text(fid):
        for fr in frames:
            if fr['id'] == fid:
                return decode_text(fr['body'])
        return ''

    tdrc = get_text('TDRC').strip()
    tyer = get_text('TYER').strip()
    year = ''
    if re.match(r'^\d{4}', tdrc):
        year = tdrc[:4]
    elif re.match(r'^\d{4}', tyer):
        year = tyer[:4]
    extras = []
    apic = None
    for fr in frames:
        if fr['id'] == 'APIC' and apic is None and fr['flags'] == b'\x00\x00' and fr['body']:
            try:
                apic = decode_apic_full(fr['body'])
            except Exception:
                apic = None
        elif fr['id'] in EXTRA_KEEP and fr['flags'] == b'\x00\x00':
            extras.append((fr['id'], fr['body']))
    return {
        'path': path, 'raw': raw, 'tag_end': tag_end, 'ver': ver, 'frames': frames,
        'frame_ids': [fr['id'] for fr in frames], 'audio': audio, 'had_id3v1': had_v1,
        'title': get_text('TIT2'), 'artist': get_text('TPE1'), 'album': get_text('TALB'),
        'year': year, 'genre': get_text('TCON'), 'track': get_text('TRCK'), 'disc': get_text('TPOS'),
        'extras': extras, 'apic': apic, 'duration': mpeg_duration(audio),
    }


def already_standard(info, fields, base_name, number):
    if info['ver'] != 3 or info['had_id3v1']:
        return False
    ids = set(info['frame_ids'])
    if not {'TIT2', 'TPE1', 'TALB', 'TDRC', 'TCON'} <= ids:
        return False
    if fields.get('title_clean') and clean_text(info['title']) != fields['title_clean']:
        return False
    if fields.get('artist_clean') and clean_text(info['artist']) != fields['artist_clean']:
        return False
    if 'TYER' in ids or 'TDAT' in ids:
        return False
    if apic_is_stub(info['apic']):
        return False
    if is_junk_album(fields['album_clean']):
        return False
    if not re.match(r'^\d{4}$', fields['year'] or ''):
        return False
    if fields['genre_clean'] not in GENRE_ALLOWED:
        return False
    b = os.path.basename(info['path'])
    if number is not None:
        return b == f'{number}. {base_name}'
    if b == base_name:
        return True
    m = re.match(r'^(\d+)\. (.+)$', b)
    if m and m.group(2) == base_name and clean_text(fields['track']) == m.group(1):
        return True
    return False


# --------------------------------------------------------------------------- processing


def build_tag(frames, old_tag_total):
    frames_data = b''.join(frames)
    if old_tag_total:
        total = max(old_tag_total, len(frames_data) + 16)
    else:
        total = len(frames_data) + 1024
    return b'ID3\x03\x00\x00' + make_syncsafe(total) + frames_data + b'\x00' * (total - len(frames_data))


def unique_name(base_name, year, reserved, dir_path, current_base):
    """Подобрать имя, не совпадающее с зарезервированными/существующими файлами."""
    cand = base_name
    stem, ext = os.path.splitext(cand)

    def busy(name):
        key = os.path.normcase(name)
        if key == os.path.normcase(current_base):
            return False
        if key in reserved:
            return True
        return os.path.exists(os.path.join(dir_path, name))

    if not busy(cand):
        return cand
    if year and not stem.rstrip().endswith(f'({year})'):
        cand = f'{stem} ({year}){ext}'
        if not busy(cand):
            return cand
    k = 2
    while True:
        cand = f'{stem} ({k}){ext}'
        if not busy(cand):
            return cand
        k += 1


# --------------------------------------------------------------------------- конфликты имён и лог


def info_text_tag(info, fid):
    for fr in (info or {}).get('frames') or []:
        if fr.get('id') == fid:
            try:
                return decode_text(fr.get('body') or b'')
            except Exception:
                return ''
    return ''


def _short_val(v, limit=160):
    if v is None:
        return '—'
    if isinstance(v, (bytes, bytearray)):
        return f'<{len(v)} байт>'
    s = str(v).replace('\n', ' / ').strip()
    if not s:
        return '—'
    return s if len(s) <= limit else s[:limit - 1] + '…'


def _fmt_cue(c):
    try:
        color = int(c.get('color') or 0) & 0xFFFFFF
    except Exception:
        color = 0
    label = (c.get('label') or '').strip()
    if c.get('type') == 1 and int(c.get('hotcue', -1)) >= 0:
        s = f"хоткью {int(c.get('hotcue')) + 1}: поз. {float(c.get('position', 0)):.3f}"
    else:
        s = f"метка type={c.get('type')}: поз. {float(c.get('position', 0)):.3f}, длина {float(c.get('length') or 0):.3f}, hotcue={c.get('hotcue')}"
    if label:
        s += f", подпись «{label}»"
    s += f", цвет #{color:06X}"
    return s


def _cue_sig(cues):
    out = []
    for c in cues or []:
        out.append((c.get('type'), c.get('hotcue'), round(float(c.get('position') or 0), 3),
                    round(float(c.get('length') or 0), 3), c.get('label') or '', int(c.get('color') or 0)))
    return out


def _cue_list_lines(cues, prefix='      '):
    if not cues:
        return [prefix + 'нет']
    return [prefix + _fmt_cue(c) for c in cues]


def _fmt_file_side(side):
    lines = []
    lines.append(f"  Путь: {side.get('path')}")
    lines.append(f"  Размер: {side.get('size')} байт; audio_md5: {side.get('audio_md5') or '—'}")
    if side.get('error'):
        lines.append(f"  Ошибка чтения файла: {side['error']}")
        return lines
    info = side.get('info') or {}
    if info:
        lines.append("  Теги файла:")
        lines.append(f"    title={_short_val(info.get('title'))}; artist={_short_val(info.get('artist'))}; "
                     f"album={_short_val(info.get('album'))}; year={_short_val(info.get('year'))}; "
                     f"genre={_short_val(info.get('genre'))}")
        lines.append(f"    track={_short_val(info.get('track'))}; album_artist={_short_val(info_text_tag(info, 'TPE2'))}; "
                     f"composer={_short_val(info_text_tag(info, 'TCOM'))}; grouping={_short_val(info_text_tag(info, 'TIT1'))}")
        if info.get('duration'):
            lines.append(f"    длительность: {info.get('duration'):.2f} с; обложка: "
                         f"{'есть' if info.get('apic') else 'нет'}")
    full = side.get('full')
    if full and full.get('library'):
        lib = full['library']
        loc = full.get('location') or {}
        lines.append(f"  В базе Mixxx: library.id={full.get('lib_id')}, track_locations.id={full.get('loc_id')}")
        lines.append(f"    папка: {loc.get('directory')}")
        lines.append(f"    artist={_short_val(lib.get('artist'))}; title={_short_val(lib.get('title'))}; "
                     f"album={_short_val(lib.get('album'))}; year={_short_val(lib.get('year'))}; "
                     f"genre={_short_val(lib.get('genre'))}; tracknumber={_short_val(lib.get('tracknumber'))}")
        lines.append(f"    album_artist={_short_val(lib.get('album_artist'))}; composer={_short_val(lib.get('composer'))}; "
                     f"grouping={_short_val(lib.get('grouping'))}")
        lines.append(f"    BPM={_short_val(lib.get('bpm'))} (lock={lib.get('bpm_lock')}); key={_short_val(lib.get('key'))}; "
                     f"rating={lib.get('rating')}; comment={_short_val(lib.get('comment'))}")
        lines.append(f"    прослушиваний={lib.get('timesplayed')}; последнее={_short_val(lib.get('last_played_at'))}; "
                     f"цвет={lib.get('color')}; длительность={_short_val(lib.get('duration'))}; "
                     f"bitrate={lib.get('bitrate')}; samplerate={lib.get('samplerate')}")
        lines.append(f"    плейлисты: {_short_val(', '.join(full.get('playlists') or []))}")
        lines.append(f"    крейты: {_short_val(', '.join(full.get('crates') or []))}")
        lines.append("  Метки в базе Mixxx:")
        lines.extend(_cue_list_lines(full.get('cues') or []))
    else:
        lines.append("  В базе Mixxx: записи нет")
    return lines


def format_conflict_text(ctx):
    """Текст для окна конфликта и отчёта: что за файлы и чем они различаются."""
    cur = ctx['current']
    ex = ctx['existing']
    lines = []
    lines.append(f"Два файла претендуют на одно имя: {ctx.get('want_name', '')}")
    lines.append("")
    lines.append("A — текущий обрабатываемый файл:")
    lines.extend(_fmt_file_side(cur))
    lines.append("")
    lines.append("B — файл, который уже лежит на этом месте:")
    lines.extend(_fmt_file_side(ex))
    lines.append("")
    lines.append("=== РАЗЛИЧИЯ ===")
    diffs = []

    # звук
    ma, mb = cur.get('audio_md5'), ex.get('audio_md5')
    if ma and mb:
        if ma == mb:
            diffs.append(f"Звук: идентичен (audio_md5 {ma})")
        else:
            diffs.append(f"Звук: РАЗЛИЧАЕТСЯ (A: {ma}, B: {mb}) — это разные файлы/версии, "
                         f"при слиянии одна версия будет потеряна")
    else:
        diffs.append("Звук: не удалось сравнить audio_md5 (нет данных по одному из файлов)")

    fa, fb = cur.get('full'), ex.get('full')
    la = (fa or {}).get('library') if fa else None
    lb = (fb or {}).get('library') if fb else None
    if not la and not lb:
        diffs.append("Данные в базе Mixxx: отсутствуют у обоих файлов")
    elif not la:
        diffs.append("Данные в базе Mixxx: есть только у файла B, у файла A записи в базе нет")
    elif not lb:
        diffs.append("Данные в базе Mixxx: есть только у файла A, у файла B записи в базе нет")
    else:
        field_list = [
            ('artist', 'Исполнитель'), ('title', 'Название'), ('album', 'Альбом'), ('year', 'Год'),
            ('genre', 'Жанр'), ('tracknumber', 'Номер трека'), ('album_artist', 'Album artist'),
            ('composer', 'Композитор'), ('grouping', 'Группировка'), ('bpm', 'BPM'),
            ('bpm_lock', 'BPM lock'), ('key', 'Тональность'), ('rating', 'Рейтинг'),
            ('comment', 'Комментарий'), ('color', 'Цвет'), ('timesplayed', 'Прослушиваний'),
            ('last_played_at', 'Последнее прослушивание'), ('datetime_added', 'Дата добавления'),
            ('duration', 'Длительность'), ('bitrate', 'Битрейт'), ('samplerate', 'Частота'),
            ('replaygain', 'Replaygain'),
        ]
        same = []
        for key, label in field_list:
            va = la.get(key)
            vb = lb.get(key)
            if va != vb:
                diffs.append(f"{label} (база): A = {_short_val(va)}; B = {_short_val(vb)}")
            else:
                same.append(label)
        # метки
        if _cue_sig(fa.get('cues')) != _cue_sig(fb.get('cues')):
            diffs.append(f"Метки/хоткью: РАЗЛИЧАЮТСЯ (A: {len(fa.get('cues') or [])}, B: {len(fb.get('cues') or [])})")
            diffs.append("  A:")
            diffs.extend(_cue_list_lines(fa.get('cues') or [], '    '))
            diffs.append("  B:")
            diffs.extend(_cue_list_lines(fb.get('cues') or [], '    '))
        else:
            same.append(f"Метки ({len(fa.get('cues') or [])})")
        # beatgrid / key blobs
        if (la.get('beats') != lb.get('beats') or la.get('beats_version') != lb.get('beats_version') or
                la.get('beats_sub_version') != lb.get('beats_sub_version')):
            diffs.append("Beatgrid (байты/версия): различается")
        else:
            same.append('Beatgrid')
        if (la.get('key') != lb.get('key') or la.get('key_id') != lb.get('key_id') or
                fa.get('keys_hash') != fb.get('keys_hash')):
            diffs.append("Данные тональности (key/key_id/keys): различаются")
        else:
            same.append('Тональность (детально)')
        # плейлисты/крейты
        if sorted(fa.get('playlists') or []) != sorted(fb.get('playlists') or []):
            diffs.append(f"Плейлисты: A = {_short_val(', '.join(fa.get('playlists') or []))}; "
                         f"B = {_short_val(', '.join(fb.get('playlists') or []))}")
        else:
            same.append('Плейлисты')
        if sorted(fa.get('crates') or []) != sorted(fb.get('crates') or []):
            diffs.append(f"Крейты: A = {_short_val(', '.join(fa.get('crates') or []))}; "
                         f"B = {_short_val(', '.join(fb.get('crates') or []))}")
        else:
            same.append('Крейты')
        # обложка
        if (la.get('coverart_hash') != lb.get('coverart_hash') or
                (la.get('coverart_digest') != lb.get('coverart_digest'))):
            diffs.append("Обложка (данные в базе): различается")
        else:
            same.append('Обложка в базе')
        if same:
            diffs.append("Совпадает: " + ', '.join(same))

    lines.extend(diffs if diffs else ['Существенных различий не найдено.'])
    return '\n'.join(lines)


def preferred_cue_winner(current, existing):
    """Вернуть сторону с метками, если они есть только у одной стороны."""
    current_has_cues = bool(((current or {}).get('full') or {}).get('cues'))
    existing_has_cues = bool(((existing or {}).get('full') or {}).get('cues'))
    if current_has_cues == existing_has_cues:
        return None
    return 'current' if current_has_cues else 'existing'


def _copy_loser_to_backup(src_path, backup_root):
    """Резервная копия проигравшего файла перед слиянием."""
    if not backup_root:
        return ''
    d = os.path.join(backup_root, 'слитые_файлы')
    os.makedirs(d, exist_ok=True)
    bak = mx.unique_dest_path(d, os.path.basename(src_path))
    shutil.copy2(src_path, bak)
    return bak


def process_folder(folder, recursive=False, number=False, online=True, preview=False, log=None, progress=None,
                   conflict_resolver=None, files=None, prefer_cued=False):
    """Обработать папку или явно переданный список файлов (`files`).

    `files` используется пайплайном, когда пользователь выбрал отдельные треки
    или снял галочки в списке. В этом случае `folder` — общая папка выбранных
    файлов (для имени резервной копии и относительных путей).
    `prefer_cued` автоматически оставляет сторону с метками Mixxx, если они
    есть только у одной стороны конфликта; иначе используется resolver.
    """
    if log is None:
        log = print
    folder = os.path.abspath(folder)
    if not os.path.isdir(folder):
        raise SystemExit(f'Папка не найдена: {folder}')
    explicit_files = files is not None
    if explicit_files:
        seen = set()
        selected = []
        for p in files:
            ap = os.path.abspath(str(p))
            if not ap.lower().endswith('.mp3'):
                continue
            k = os.path.normcase(ap)
            if k in seen:
                continue
            seen.add(k)
            selected.append(ap)
        files = selected
    elif recursive:
        files = []
        for dp, dn, fn in os.walk(folder):
            dn[:] = [d for d in dn if not d.lower().startswith(('_backup', '.', 'mp3_backup'))]
            for f in fn:
                if f.lower().endswith('.mp3'):
                    files.append(os.path.join(dp, f))
    else:
        files = [p for p in glob.glob(os.path.join(folder, '*.mp3')) if os.path.isfile(p)]

    files.sort(key=file_added_ns)
    n = len(files)
    log(f'Папка: {folder}')
    log((f'Выбрано MP3: {n}' if explicit_files else f'Найдено MP3: {n}')
        + (' (включая подпапки)' if recursive and not explicit_files else '')
        + (' [ПРЕДПРОСМОТР]' if preview else ''))
    if not n:
        return {'folder': folder, 'total': 0, 'updated': 0, 'skipped': 0, 'check': 0, 'errors': 0,
                'merged': 0, 'backup': '', 'report': '', 'records': []}

    backup_root = ''
    report_path = ''
    run_log_path = ''
    if not preview:
        backup_root = os.path.join(backup_base_dir(),
                                   time.strftime('%Y%m%d_%H%M%S') + '_' + sanitize_name(os.path.basename(folder) or 'folder'))
        os.makedirs(backup_root, exist_ok=True)
        report_path = os.path.join(backup_root, 'отчёт.txt')
        run_log_path = os.path.join(backup_root, 'rename_log.jsonl')

    # Mixxx: корни библиотеки и проверка членства в базе
    mixxx = mx.MixxxDB()
    if mixxx.error:
        raise SystemExit(f'Не удалось открыть базу Mixxx: {mixxx.error}')
    library_roots = mixxx.roots()
    if (not preview) and mx.is_mixxx_running() is not False:
        mixxx.close()
        raise SystemExit('Mixxx запущен. Закройте Mixxx и повторите стандартизацию.')

    permanent_log = mx.default_rename_log()
    run_id = time.strftime('%Y%m%d_%H%M%S') + f'_{os.getpid()}'
    current_to_orig = {}
    removed_paths = set()

    def log_write(entry):
        if preview:
            return
        e = {'ts': time.strftime('%Y-%m-%d %H:%M:%S'), 'run_id': run_id,
             'folder': mx.to_db_path(folder)}
        e.update(entry)
        try:
            mx.append_jsonl(permanent_log, e)
        except Exception as ex:
            log(f'Не удалось записать журнал переименований: {ex}')
        if run_log_path:
            try:
                mx.append_jsonl(run_log_path, e)
            except Exception:
                pass

    def wal_write_pending(entry):
        """Записать 'pending' интент в журнал перед мутей."""
        if preview:
            return
        e = dict(entry)
        e['status'] = 'pending'
        try:
            mx.append_jsonl(permanent_log, e)
        except Exception:
            pass

    def db_original_for(current_path):
        return current_to_orig.get(mx.norm_key(current_path), current_path)

    def db_track_for(current_path):
        orig = db_original_for(current_path)
        full = mixxx.get_track_full(path=orig)
        if full is None and mx.norm_key(orig) != mx.norm_key(current_path):
            full = mixxx.get_track_full(path=current_path)
        return full

    def make_side(path, info=None, audio_md5=None, error=''):
        try:
            size = os.path.getsize(path)
        except OSError:
            size = 0
        full = db_track_for(path)
        return {'path': os.path.abspath(path), 'basename': os.path.basename(path), 'size': size,
                'audio_md5': audio_md5, 'info': info, 'error': error, 'full': full,
                'in_db': full is not None}

    resolver = MetadataResolver() if online else None
    records = []
    # зарезервированные имена по папкам: все существующие MP3 в папках выбранных
    # файлов, включая неотмеченные, чтобы не занять чужое имя при частичном выборе
    reserved = {}
    reserved_dirs = {}
    for p in files:
        dp = os.path.dirname(p)
        d = os.path.normcase(dp)
        reserved.setdefault(d, set())
        reserved_dirs[d] = dp
    for d, dp in reserved_dirs.items():
        try:
            for name in os.listdir(dp):
                if name.lower().endswith('.mp3') and os.path.isfile(os.path.join(dp, name)):
                    reserved[d].add(os.path.normcase(name))
        except OSError:
            pass
    for p in files:
        d = os.path.normcase(os.path.dirname(p))
        reserved.setdefault(d, set()).add(os.path.normcase(os.path.basename(p)))

    for idx, path in enumerate(files, 1):
        if progress:
            progress(idx - 1, n)
        bname = os.path.basename(path)
        dir_path = os.path.dirname(path)
        dkey = os.path.normcase(dir_path)
        old_abs = os.path.abspath(path)
        if mx.norm_key(old_abs) in removed_paths:
            log(f'[ПРОПУСК] {bname}: файл уже был удалён/заменён при слиянии')
            continue
        if not os.path.isfile(old_abs):
            log(f'[ПРОПУСК] {bname}: файл уже отсутствует')
            records.append({'src': bname, 'dst': '', 'status': 'skipped', 'notes': ['файл отсутствует'],
                            'in_library': False, 'outside_library': False})
            reserved.get(dkey, set()).discard(os.path.normcase(bname))
            continue
        try:
            info = read_mp3_info(old_abs)
        except Exception as e:
            log(f'[ОШИБКА] {bname}: {e}')
            records.append({'src': bname, 'dst': '', 'status': 'error', 'notes': [f'ошибка чтения: {e}'],
                            'in_library': False, 'outside_library': False})
            reserved.get(dkey, set()).discard(os.path.normcase(bname))
            continue

        audio_md5 = hashlib.md5(info['audio']).hexdigest()
        old_size = len(info['raw'])
        in_roots = mx.is_under_any_root(old_abs, library_roots)
        in_library = mixxx.is_in_library(old_abs)
        outside_library = not in_roots

        # Файл уже в базе, но папка вне корня библиотеки — пропускаем (нельзя менять путь вне рабочей папки).
        if outside_library and in_library:
            note = ('файл уже есть в базе Mixxx, а папка вне корня библиотеки — пропущен; '
                    'переместите его в рабочую папку и стандартизируйте там')
            log(f'[ПРОПУСК] {bname}: {note}')
            records.append({'src': bname, 'dst': '', 'status': 'check', 'notes': [note],
                            'in_library': True, 'outside_library': True})
            continue

        title = clean_text(info['title'])
        artist = clean_text(info['artist'])
        album = clean_text(info['album'])
        year = info['year'] if re.match(r'^\d{4}$', info['year'] or '') else ''
        genre_raw = clean_text(info['genre'])
        genre = normalize_genre(genre_raw)
        track = clean_text(info['track'])
        disc = clean_text(info['disc'])
        notes = []
        if outside_library and not in_library:
            notes.append('файл вне корня библиотеки и ещё не в базе — будет добавлен Mixxx как новый')
        fields_for_skip = {'album_clean': album, 'year': year, 'genre_clean': genre, 'track': track}

        if not title or not artist:
            notes.append('не распознаны название/исполнитель')
            log(f'[ПРОВЕРИТЬ] {bname}: ' + '; '.join(notes))
            records.append({'src': bname, 'dst': '', 'status': 'check', 'notes': notes,
                            'in_library': in_library, 'outside_library': outside_library})
            continue

        normalized_artist = artist_case(artist)
        if normalized_artist != artist:
            notes.append(f'исполнитель (Title Case): «{artist}» → «{normalized_artist}»')
            artist = normalized_artist

        fields_for_skip.update({'artist_clean': artist, 'title_clean': title})

        normalized_title = title_case(title)
        if normalized_title != title:
            notes.append(f'название (Title Case): «{title}» → «{normalized_title}»')
            title = normalized_title

        fields_for_skip.update({'artist_clean': artist, 'title_clean': title})
        base_name = sanitize_name(f'{artist} - {title}.mp3')
        num_val = idx * 10 if number else None

        album_junk = is_junk_album(album)
        album_comp = (not album_junk) and looks_like_compilation(album)
        cover_missing = info['apic'] is None
        cover_stub = apic_is_stub(info['apic'])
        need_online = online and (album_junk or album_comp or not year or not genre_raw or cover_missing or cover_stub)
        if already_standard(info, fields_for_skip, base_name, num_val):
            log(f'[OK] {bname} — уже по стандарту')
            records.append({'src': bname, 'dst': bname, 'status': 'skipped', 'notes': [],
                            'in_library': in_library, 'outside_library': outside_library})
            continue

        cand = None
        if need_online and resolver is not None:
            try:
                cand = resolver.lookup(artist, title, info['duration'], album if not album_junk else '')
            except Exception as e:
                notes.append(f'поиск в сети не удался: {e}')
                cand = None

        new_album, new_year = album, year
        cand_cover_url = ''
        if cand:
            if cand.get('artist'):
                new_artist = canonical_artist(artist, cand.get('artist'))
                if new_artist != artist:
                    notes.append(f'исполнитель: «{artist}» → «{new_artist}»')
                    artist = new_artist
            c_album = clean_text(cand.get('album', ''))
            c_year = cand.get('year', '') if re.match(r'^\d{4}$', cand.get('year', '') or '') else ''
            if album_junk or album_comp:
                if c_album:
                    if c_album != new_album:
                        notes.append(f'альбом: «{new_album or "—"}» → «{c_album}»')
                    new_album = c_album
                    if c_year:
                        if c_year != new_year and new_year:
                            notes.append(f'год: {new_year} → {c_year}')
                        new_year = c_year
            else:
                if not new_year and c_year:
                    new_year = c_year
            cand_cover_url = cand.get('cover') or ''

        base_name = sanitize_name(f'{artist} - {title}.mp3')
        fields_for_skip.update({'artist_clean': artist, 'title_clean': title})
        if (title == clean_text(info['title']) and artist == clean_text(info['artist'])
                and already_standard(info, fields_for_skip, base_name, num_val)):
            log(f'[OK] {bname} — уже по стандарту')
            records.append({'src': bname, 'dst': bname, 'status': 'skipped', 'notes': [],
                            'in_library': in_library, 'outside_library': outside_library})
            continue

        if not genre:
            genre = guess_genre(artist, new_album, title)
            notes.append(f'жанр определён автоматически: {genre}')

        base_name = sanitize_name(f'{artist} - {title}.mp3')

        if not new_year:
            notes.append('не определён год')
        if is_junk_album(new_album):
            new_album = ''
            notes.append('не определён альбом')

        # обложка
        new_cover_body = None
        if info['apic'] is not None:
            new_cover_body = info['apic']['body']
        need_cover = cover_stub or (cover_missing and cand_cover_url)
        if (not cover_stub) and new_album != album and cand_cover_url:
            need_cover = True
        if need_cover and cand_cover_url and resolver is not None:
            img = resolver.get_cover(cand_cover_url)
            if img:
                try:
                    new_cover_body = make_apic(img)[10:]
                except Exception:
                    pass
            else:
                if cover_stub:
                    new_cover_body = None
                    notes.append('обложка-заглушка заменена не была (не скачалась)')
        elif cover_stub:
            new_cover_body = None
            if not online:
                notes.append('обложка-заглушка удалена (поиск в сети отключён)')
            else:
                notes.append('обложка-заглушка удалена (новая не найдена)')

        # латиница вместо кириллицы
        has_cyr_title = bool(re.search(r'[а-яё]', title.lower()))
        has_cyr_artist = bool(re.search(r'[а-яё]', artist.lower()))
        if not has_cyr_title and not has_cyr_artist and re.search(r'[а-яё]', bname.lower()):
            notes.append('название/исполнитель латиницей, а имя файла по-русски — похоже на транслит')

        # TRCK
        if number:
            new_track = str(num_val)
        else:
            new_track = track

        # имя и проверка конфликта
        want_name = f'{num_val}. {base_name}' if number else base_name
        reserved_dir = reserved.setdefault(dkey, set())
        reserved_dir.discard(os.path.normcase(bname))
        conflict_action = ''
        final_name = None
        occupied_path = os.path.join(dir_path, want_name)
        same_name = os.path.normcase(want_name) == os.path.normcase(bname)
        occupied = os.path.exists(occupied_path) and mx.norm_key(occupied_path) != mx.norm_key(old_abs)
        if (not same_name) and occupied:
            existing_path = occupied_path
            ex_info = None
            ex_md5 = None
            ex_error = ''
            try:
                ex_info = read_mp3_info(existing_path)
                ex_md5 = hashlib.md5(ex_info['audio']).hexdigest()
            except Exception as e:
                ex_error = str(e)
            ex_orig = db_original_for(existing_path)
            ctx = {
                'want_name': want_name,
                'current': make_side(old_abs, info=info, audio_md5=audio_md5),
                'existing': make_side(existing_path, info=ex_info, audio_md5=ex_md5, error=ex_error),
            }
            ctx['current']['db_original'] = old_abs
            ctx['existing']['db_original'] = ex_orig
            ctx_text = format_conflict_text(ctx)
            decision = None
            automatic_winner = (preferred_cue_winner(ctx['current'], ctx['existing'])
                                if prefer_cued and not ex_error else None)
            if automatic_winner:
                decision = {'action': 'merge', 'winner': automatic_winner}
                kept = 'текущий файл A' if automatic_winner == 'current' else 'существующий файл B'
                log(f'[АВТОКОНФЛИКТ] {bname} -> {want_name}: метки есть только у одной стороны; '
                    f'оставлен {kept}')
            elif preview or conflict_resolver is None:
                decision = {'action': 'keep_both'}
            else:
                try:
                    decision = conflict_resolver(ctx)
                except Exception as e:
                    log(f'Ошибка окна конфликта: {e}')
                    decision = {'action': 'keep_both'}
            if not decision:
                decision = {'action': 'keep_both'}
            action = decision.get('action', 'keep_both')

            if action == 'skip':
                note = 'конфликт имён: пропущено пользователем'
                log(f'[ПРОПУСК] {bname} -> {want_name}: {note}')
                records.append({'src': bname, 'dst': '', 'status': 'check', 'notes': [note],
                                'conflict_text': ctx_text, 'in_library': in_library,
                                'outside_library': outside_library})
                reserved_dir.add(os.path.normcase(bname))
                continue

            if action == 'merge':
                winner = decision.get('winner')
                if winner not in ('current', 'existing'):
                    winner = 'existing'
                if winner == 'existing':
                    # проигрывает текущий файл
                    loser_orig = old_abs
                    wal_write_pending({
                        'action': 'merged_away',
                        'old_path': mx.to_db_path(loser_orig),
                        'new_path': '',
                        'merged_into': mx.to_db_path(existing_path),
                        'old_basename': bname,
                        'new_basename': os.path.basename(existing_path),
                        'audio_md5': audio_md5,
                        'old_size': old_size,
                        'new_size': old_size,
                        'status': 'pending',
                        'in_library': in_library,
                        'outside_library': outside_library,
                        'path_changed': False,
                        'notes': ['слияние: оставлен существующий файл B']
                    })
                    try:
                        if not preview:
                            _copy_loser_to_backup(old_abs, backup_root)
                            os.remove(old_abs)
                    except Exception as e:
                        note = f'не удалось удалить проигравший файл: {e}'
                        log(f'[ОШИБКА] {bname}: {note}')
                        records.append({'src': bname, 'dst': '', 'status': 'error', 'notes': [note],
                                        'in_library': in_library, 'outside_library': outside_library})
                        reserved_dir.add(os.path.normcase(bname))
                        continue
                    log_write({'action': 'merged_away', 'old_path': mx.to_db_path(loser_orig),
                               'new_path': '', 'merged_into': mx.to_db_path(existing_path),
                               'old_basename': bname, 'new_basename': os.path.basename(existing_path),
                               'audio_md5': audio_md5, 'old_size': old_size, 'new_size': old_size,
                               'status': 'merged', 'in_library': in_library,
                               'outside_library': outside_library, 'path_changed': False,
                               'notes': ['слияние: оставлен существующий файл B']})
                    log(f'[СЛИЯНИЕ] {bname}: оставлен существующий файл {os.path.basename(existing_path)}; '
                        f'текущий удалён (бэкап есть)')
                    records.append({'src': bname, 'dst': os.path.basename(existing_path), 'status': 'merged',
                                    'notes': [f'слияние: оставлен файл B ({os.path.basename(existing_path)}); '
                                              f'файл A удалён после бэкапа'],
                                    'conflict_text': ctx_text, 'in_library': in_library,
                                    'outside_library': outside_library})
                    reserved.get(dkey, set()).discard(os.path.normcase(bname))
                    continue
                else:
                    # winner == 'current': проигрывает существующий файл
                    loser_path = existing_path
                    loser_orig = ex_orig
                    loser_size = 0
                    try:
                        loser_size = os.path.getsize(loser_path)
                    except OSError:
                        pass
                    wal_write_pending({
                        'action': 'merged_away',
                        'old_path': mx.to_db_path(loser_orig),
                        'new_path': '',
                        'merged_into': mx.to_db_path(occupied_path),
                        'old_basename': os.path.basename(loser_path),
                        'new_basename': want_name,
                        'audio_md5': ex_md5,
                        'old_size': loser_size,
                        'new_size': loser_size,
                        'status': 'pending',
                        'in_library': bool(ctx['existing'].get('in_db')),
                        'outside_library': False,
                        'path_changed': False,
                        'notes': ['слияние: оставлен текущий файл A']
                    })
                    try:
                        if not preview:
                            _copy_loser_to_backup(loser_path, backup_root)
                            os.remove(loser_path)
                    except Exception as e:
                        note = f'не удалось удалить существующий файл при слиянии: {e}'
                        log(f'[ОШИБКА] {bname}: {note}')
                        records.append({'src': bname, 'dst': '', 'status': 'error', 'notes': [note],
                                        'in_library': in_library, 'outside_library': outside_library})
                        reserved_dir.add(os.path.normcase(bname))
                        continue
                    log_write({'action': 'merged_away', 'old_path': mx.to_db_path(loser_orig),
                               'new_path': '', 'merged_into': mx.to_db_path(occupied_path),
                               'old_basename': os.path.basename(loser_path), 'new_basename': want_name,
                               'audio_md5': ex_md5, 'old_size': loser_size, 'new_size': loser_size,
                               'status': 'merged', 'in_library': bool(ctx['existing'].get('in_db')),
                               'outside_library': False, 'path_changed': False,
                               'notes': ['слияние: оставлен текущий файл A']})
                    log(f'[СЛИЯНИЕ] {bname}: существующий файл {os.path.basename(existing_path)} удалён '
                        f'(бэкап есть); текущий файл получит имя {want_name}')
                    removed_paths.add(mx.norm_key(existing_path))
                    current_to_orig.pop(mx.norm_key(existing_path), None)
                    conflict_action = 'merged_current'
                    notes.append('слияние: оставлен текущий файл, существующий удалён (бэкап есть)')
                    final_name = want_name
                    reserved_dir.add(os.path.normcase(final_name))

        if final_name is None:
            final_name = unique_name(want_name, new_year, reserved_dir, dir_path, bname)
            if final_name != want_name:
                notes.append(f'имя уточнено от совпадения: {final_name}')
                if not conflict_action:
                    conflict_action = 'keep_both'
            reserved_dir.add(os.path.normcase(final_name))

        # теги
        frames = [make_text('TIT2', title), make_text('TPE1', artist)]
        if new_track:
            frames.append(make_text('TRCK', new_track))
        if new_album:
            frames.append(make_text('TALB', new_album))
        if disc:
            frames.append(make_text('TPOS', disc))
        if new_year:
            frames.append(make_text('TDRC', new_year))
        if genre:
            frames.append(make_text('TCON', genre))
        for fid, body in info['extras']:
            frames.append(fid.encode('ascii') + struct.pack('>I', len(body)) + b'\x00\x00' + body)
        if new_cover_body is not None:
            frames.append(b'APIC' + struct.pack('>I', len(new_cover_body)) + b'\x00\x00' + new_cover_body)

        tag = build_tag(frames, info['tag_end'] - 10 if info['tag_end'] else 0)
        new_bytes = tag + info['audio']
        md5_after = hashlib.md5(new_bytes[len(tag):]).hexdigest()
        if audio_md5 != md5_after:
            raise RuntimeError('внутренняя ошибка: аудио изменилось')

        dst = os.path.join(dir_path, final_name)
        check_needed = any(x in ' '.join(notes) for x in ('не определён', 'не распознаны', 'транслит', 'не удался'))
        status = 'check' if check_needed else 'updated'
        rec = {'src': bname, 'dst': final_name, 'status': status, 'notes': notes,
               'title': title, 'artist': artist, 'album': new_album, 'year': new_year, 'genre': genre,
               'track': new_track, 'in_library': in_library, 'outside_library': outside_library,
               'action': conflict_action}
        records.append(rec)
        if check_needed:
            log(f'[ПРОВЕРИТЬ] {bname} -> {final_name}: ' + '; '.join(notes))
        else:
            log(f'[OK] {bname} -> {final_name}' + (f' | {new_album}, {new_year}, {genre}' if new_album or new_year else ''))
        if preview:
            continue
        # бэкап (для выбранных файлов вне общей папки — без выхода за backup_root)
        try:
            rel = os.path.relpath(dir_path, folder)
        except ValueError:
            rel = ''
        if not rel or rel == '.' or rel.startswith('..') or os.path.isabs(rel):
            backup_dir = backup_root
        else:
            backup_dir = os.path.join(backup_root, rel)
        os.makedirs(backup_dir, exist_ok=True)
        bak = os.path.join(backup_dir, bname)
        if not os.path.exists(bak):
            shutil.copy2(old_abs, bak)
        wal_write_pending({
            'action': 'rename',
            'old_path': mx.to_db_path(old_abs),
            'new_path': mx.to_db_path(dst),
            'old_basename': bname,
            'new_basename': final_name,
            'audio_md5': audio_md5,
            'old_size': old_size,
            'new_size': old_size,
            'status': status,
            'in_library': in_library,
            'outside_library': outside_library,
            'path_changed': os.path.abspath(dst) != os.path.abspath(old_abs),
            'conflict': conflict_action,
            'notes': notes
        })
        tmp = old_abs + '.tmp'
        with open(tmp, 'wb') as f:
            f.write(new_bytes)
        os.replace(tmp, old_abs)
        if os.path.abspath(dst) != os.path.abspath(old_abs):
            os.rename(old_abs, dst)
        current_to_orig[mx.norm_key(dst)] = old_abs
        if mx.norm_key(dst) != mx.norm_key(old_abs):
            current_to_orig.pop(mx.norm_key(old_abs), None)
        try:
            new_size = os.path.getsize(dst)
        except OSError:
            new_size = len(new_bytes)
        log_write({'action': 'rename', 'old_path': mx.to_db_path(old_abs), 'new_path': mx.to_db_path(dst),
                   'old_basename': bname, 'new_basename': final_name, 'audio_md5': audio_md5,
                   'old_size': old_size, 'new_size': new_size, 'status': status,
                   'in_library': in_library, 'outside_library': outside_library,
                   'path_changed': os.path.abspath(dst) != os.path.abspath(old_abs),
                   'conflict': conflict_action, 'notes': notes})

    if progress:
        progress(n, n)
    updated = sum(1 for r in records if r['status'] == 'updated')
    check = sum(1 for r in records if r['status'] == 'check')
    skipped = sum(1 for r in records if r['status'] == 'skipped')
    errors = sum(1 for r in records if r['status'] == 'error')
    merged = sum(1 for r in records if r['status'] == 'merged' or 'слияние' in ' '.join(r.get('notes') or []))
    summary = {'folder': folder, 'total': n, 'updated': updated, 'skipped': skipped, 'check': check,
               'errors': errors, 'merged': merged, 'backup': backup_root, 'report': report_path,
               'records': records}
    log('—' * 40)
    log(f'Итого: обработано {updated}, уже по стандарту {skipped}, требуют проверки {check}, '
        f'слито {merged}, ошибок {errors}')
    if backup_root:
        log(f'Резервная копия: {backup_root}')
    if report_path:
        try:
            lines = [f'Стандартизировать имена — отчёт {time.strftime("%d.%m.%Y %H:%M:%S")}',
                     f'Папка: {folder}',
                     f'Обработано: {updated}; уже по стандарту: {skipped}; требуют проверки: {check}; '
                     f'слито: {merged}; ошибок: {errors}',
                     f'Резервная копия: {backup_root}', '']
            check_recs = [r for r in records if r['status'] == 'check']
            lines.append('=== ТРЕБУЮТ ПРОВЕРКИ ===')
            if check_recs:
                for r in check_recs:
                    lines.append(f"{r['src']} -> {r.get('dst', '')}: " + '; '.join(r.get('notes', [])))
                    if r.get('conflict_text'):
                        lines.append(r['conflict_text'])
                        lines.append('')
            else:
                lines.append('нет')
            lines.append('')
            lines.append('=== ИЗМЕНЕНИЯ ===')
            for r in records:
                if r['status'] in ('updated', 'check', 'merged'):
                    lines.append(f"{r['src']} -> {r.get('dst', '')}" + (f" [{r.get('status')}]" if r['status'] == 'merged' else ''))
                    if r.get('title') is not None:
                        lines.append(f"    TIT2={r.get('title', '')!r} TPE1={r.get('artist', '')!r} TALB={r.get('album', '')!r} "
                                     f"TDRC={r.get('year', '')!r} TCON={r.get('genre', '')!r} TRCK={r.get('track', '')!r}")
                    if r.get('notes'):
                        lines.append('    ' + '; '.join(r['notes']))
                elif r['status'] == 'error':
                    lines.append(f"{r['src']}: ОШИБКА " + '; '.join(r.get('notes', [])))
            with open(report_path, 'w', encoding='utf-8-sig') as f:
                f.write('\n'.join(lines))
        except Exception as e:
            log(f'Не удалось записать отчёт: {e}')
    try:
        mixxx.close()
    except Exception:
        pass
    return summary