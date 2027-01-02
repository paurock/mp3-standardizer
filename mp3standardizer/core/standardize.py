#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Standardization core: MP3 names and ID3 tags in the DJ library standard.

Pure Python (standard library only), no Tkinter, no OS or Mixxx dependency:
  * file name -> "Artist - Title.mp3" (no junk, no _ and no numeric tails);
  * tags -> ID3v2.3, UTF-16 with BOM and terminator, TIT2/TPE1/[TRCK]/TALB/[TPOS]/TDRC/TCON;
    useful extra frames are kept, TYER/TDAT and ID3v1 are removed, ad junk is cleaned;
  * the muzmo.ru placeholder cover is replaced with the real one, a missing cover is added;
  * if album/year/genre are missing or the album is a compilation, the original release
    is looked up in Deezer/iTunes by title, artist and track duration;
  * optionally numbers files "10. ", "20. ", ... by the time they were added and writes TRCK;
  * marks doubtful files for a manual check;
  * never touches the audio; a file is replaced atomically, without backup copies;
  * journals every step, so an interrupted run can be resumed (see core.session).

Main entry point: process_folder(...). Both programs use it: the full one passes
MixxxLibrary, the standalone renamer works with NullLibrary.
"""
import contextlib
import glob
import hashlib
import io
import json
import os
import re
import struct
import sys
import time
import urllib.parse
import urllib.error
import urllib.request
from collections import Counter

from ..i18n import tr
from . import fsutil as fs
from .instance import work_lock
from .library import NullLibrary
from .cyrillic import (fix_text, has_cyrillic, looks_translit, name_key, respell, same_name, split_title,
                       to_cyrillic)
from .paths import default_rename_log, file_added_ns, reports_dir
from .session import RunInterrupted, Session
from .settings import load_settings, save_settings  # noqa: F401  (re-export for compatibility)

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
    elif data[:2] in (b'\xff\xfe', b'\xfe\xff'):  # a wrong mark of the encoding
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
    """Exact duration from MPEG frames (Layer III), without ffmpeg."""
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
    # '?' is forbidden in Windows names but is an ordinary question mark in song titles:
    # drop it (otherwise the name would end with an ugly hyphen)
    name = name.replace('?', ' ')
    name = re.sub(r'[<>:"/\\|*\x00-\x1f]', '-', name)
    name = re.sub(r'\s+', ' ', name)
    name = re.sub(r'[\s\-]+$', '', name)
    name = re.sub(r'^[\s\-]+', '', name)
    # file systems allow 255 characters (bytes on Linux); leave room for a number and a suffix
    while len(name) > 200 or len(name.encode('utf-8')) > 220:
        name = name[:-1].rstrip(' -')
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
    """Case comparison that keeps significant punctuation."""
    return re.sub(r'\s+', ' ', clean_text(s)).lower()


def is_all_caps(s):
    """True if the string has letters and all of them are upper case."""
    letters = [ch for ch in clean_text(s) if ch.isalpha()]
    return bool(letters) and all(ch.isupper() for ch in letters)



def title_case(s):
    """Convert a track title to Title Case."""
    word_re = re.compile(r"[^\W\d_]+(?:['’][^\W\d_]+)*", re.UNICODE)
    return word_re.sub(lambda match: match.group(0).lower().capitalize(), clean_text(s))


_DOTTED_INITIALS_RE = re.compile(r'(?:[^\W\d_]\.){2,}', re.UNICODE)


def artist_case(s):
    """Normalize the case of a full artist name depending on its letter count."""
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
    """Album, year, genre and cover lookup.

    Never holds the run for long: short timeouts, one retry, and after several
    failures in a row the lookup is off for a few minutes (`offline`).
    """

    ATTEMPTS = 2
    MAX_FAILURES = 4
    PAUSE = 300

    def __init__(self, timeout=8):
        self.timeout = timeout
        self.album_cache = {}
        self.cover_cache = {}
        self.musicbrainz_cache = {}
        self.cyrillic_cache = {}
        self.lookup_cache = {}
        self.last_musicbrainz_request = 0.0
        self.last_error = ''
        self.failures = 0
        self.offline_until = 0.0

    @property
    def offline(self):
        return time.monotonic() < self.offline_until

    def _download(self, url, headers, limit=None):
        if self.offline:
            raise OSError(tr('no connection to the lookup services'))
        request = urllib.request.Request(url, headers=dict({'User-Agent': USER_AGENT}, **headers))
        for attempt in range(self.ATTEMPTS):
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    data = response.read(limit) if limit else response.read()
                self.failures = 0
                return data
            except urllib.error.HTTPError as ex:
                self.failures = 0  # the service answers, so the connection works
                if ex.code not in (429, 500, 502, 503, 504) or attempt + 1 == self.ATTEMPTS:
                    raise
            except OSError:
                if attempt + 1 == self.ATTEMPTS:
                    self.failures += 1
                    if self.failures >= self.MAX_FAILURES:
                        self.failures = 0
                        self.offline_until = time.monotonic() + self.PAUSE
                    raise
            time.sleep(1)

    def _get_json(self, url):
        return json.loads(self._download(url, {'Accept': 'application/json'}).decode('utf-8'))

    def get_cover(self, url):
        if not url:
            return None
        if url in self.cover_cache:
            return self.cover_cache[url]
        try:
            img = self._download(url, {}, 2_500_000)
        except Exception:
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
        """Find an exact recording match in MusicBrainz and return its official credit/title."""
        key = (_case_key(artist), _case_key(title), round(duration or 0))
        if key in self.musicbrainz_cache:
            return self.musicbrainz_cache[key]

        # MusicBrainz limits clients to one request per second per IP.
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
            # Automatic case replacement only accepts an exact match of
            # artist and title, ignoring case but keeping punctuation.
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
            # Several spellings with the same best score are ambiguous.
            result = best_matches[0] if len(spellings) == 1 else None
        self.musicbrainz_cache[key] = result
        return result

    def lookup_cyrillic(self, artist, title, duration):
        """(artist, title) in Russian for a name in Latin letters, or None.

        Accepted only if the catalog has the same artist, the same title by the sound of the
        letters, and the same length.
        """
        key = (name_key(artist), name_key(title), round(duration or 0))
        if key in self.cyrillic_cache:
            return self.cyrillic_cache[key]
        guess_artist, guess_title = to_cyrillic(artist), to_cyrillic(title)
        result = None
        for source in (self._cyrillic_itunes, self._cyrillic_deezer, self._cyrillic_musicbrainz):
            try:
                found = source(guess_artist, guess_title, artist)
            except Exception as ex:
                self.last_error = str(ex)
                continue
            for cand_artist, cand_title, seconds in found:
                cand_title = split_title(clean_text(cand_title))[0]
                if not same_name(title, cand_title) or name_key(cand_artist) != key[0]:
                    continue
                if duration and seconds and abs(duration - seconds) > 8:
                    continue
                if result is None or not has_cyrillic(result[0]):
                    result = (clean_text(cand_artist), cand_title)
            if result and has_cyrillic(result[0]):
                break
        if result or not self.offline:
            self.cyrillic_cache[key] = result
        return result

    def _cyrillic_itunes(self, artist, title, _original):
        data = self._get_json('https://itunes.apple.com/search?' + urllib.parse.urlencode(
            {'term': f'{artist} {title}', 'entity': 'song', 'limit': 30, 'country': 'RU'}))
        return [(r.get('artistName') or '', r.get('trackName') or '', (r.get('trackTimeMillis') or 0) / 1000)
                for r in data.get('results') or []]

    def _cyrillic_deezer(self, artist, title, _original):
        data = self._get_json('https://api.deezer.com/search?' + urllib.parse.urlencode(
            {'q': f'{artist} {title}', 'limit': 30}))
        return [((t.get('artist') or {}).get('name') or '', t.get('title') or '', t.get('duration') or 0)
                for t in data.get('data') or []]

    def _cyrillic_musicbrainz(self, artist, title, original):
        wait = 1.1 - (time.monotonic() - self.last_musicbrainz_request)
        if wait > 0:
            time.sleep(wait)
        # "~1" forgives one letter: the guess has no "ь" and may confuse "и" and "ы"
        words = ' AND '.join(w + ('~1' if len(w) > 3 else '') for w in re.findall(r'\w+', title))
        names = ' OR '.join(re.findall(r'\w+', f'{artist} {original}'))
        self.last_musicbrainz_request = time.monotonic()
        data = self._get_json('https://musicbrainz.org/ws/2/recording/?' + urllib.parse.urlencode(
            {'query': f'recording:({words}) AND artist:({names})', 'fmt': 'json', 'limit': 25}))
        found = []
        for r in data.get('recordings') or []:
            for credit in r.get('artist-credit') or []:
                if isinstance(credit, dict):
                    for name in {credit.get('name'), (credit.get('artist') or {}).get('name')} - {None}:
                        found.append((name, r.get('title') or '', (r.get('length') or 0) / 1000))
        return found

    def lookup_names(self, artist, title, duration):
        """Return the artist/title spelling only on an exact match."""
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
    """Take the database spelling if the candidate is the same name (up to case/punctuation) in the same script."""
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
    """Accept the database spelling only for the same title in the same script."""
    current = clean_text(existing)
    canonical = clean_text(candidate or '')
    if not current or not canonical:
        return current
    if bool(re.search(r'[а-яё]', current.lower())) != bool(re.search(r'[а-яё]', canonical.lower())):
        return current
    return canonical if _case_key(current) == _case_key(canonical) else current


# --------------------------------------------------------------------------- file analysis


def read_mp3_info(path):
    with open(path, 'rb') as f:
        raw = f.read()
    tag_end, ver, frames = parse_id3(raw)
    audio, had_v1 = split_tail(raw, tag_end)

    def get_text(fid):
        for fr in frames:
            if fr['id'] == fid:
                text = decode_text(fr['body'])
                fixed = fix_text(text)
                if fixed != text:
                    repaired.append(fid)
                return fixed
        return ''

    repaired = []       # fields with Russian text in a wrong encoding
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
            body = fr['body']
            if fr['id'].startswith('T') and fr['id'] != 'TXXX' and body:
                text = decode_text(body)
                if fix_text(text) != text:
                    repaired.append(fr['id'])
                    body = make_text(fr['id'], fix_text(text))[10:]
            extras.append((fr['id'], body))
    info = {
        'path': path, 'raw': raw, 'tag_end': tag_end, 'ver': ver, 'frames': frames,
        'frame_ids': [fr['id'] for fr in frames], 'audio': audio, 'had_id3v1': had_v1,
        'title': get_text('TIT2'), 'artist': get_text('TPE1'), 'album': get_text('TALB'),
        'year': year, 'genre': get_text('TCON'), 'track': get_text('TRCK'), 'disc': get_text('TPOS'),
        'extras': extras, 'apic': apic, 'duration': mpeg_duration(audio),
    }
    info['repaired'] = repaired
    return info


def already_standard(info, fields, base_name, number):
    if info['ver'] != 3 or info['had_id3v1'] or info.get('repaired'):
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
    """Pick a name that does not clash with reserved/existing files."""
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


# --------------------------------------------------------------------------- name conflicts and log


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
        return tr('<{v_count} bytes>', v_count=len(v))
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
        s = tr('hotcue {hotcue}: pos. {position:.3f}',
               hotcue=int(c.get('hotcue')) + 1, position=float(c.get('position', 0)))
    else:
        s = tr('cue type={type}: pos. {position:.3f}, length {length:.3f}, hotcue={hotcue}',
               type=c.get('type'), position=float(c.get('position', 0)), length=float(c.get('length') or 0),
               hotcue=c.get('hotcue'))
    if label:
        s += tr(', label “{label}”', label=label)
    s += tr(', color #{color:06X}', color=color)
    return s


def _cue_sig(cues):
    out = []
    for c in cues or []:
        out.append((c.get('type'), c.get('hotcue'), round(float(c.get('position') or 0), 3),
                    round(float(c.get('length') or 0), 3), c.get('label') or '', int(c.get('color') or 0)))
    return out


def _cue_list_lines(cues, prefix='      '):
    if not cues:
        return [prefix + tr('none')]
    return [prefix + _fmt_cue(c) for c in cues]


def _fmt_file_side(side, show_db=True):
    lines = []
    lines.append(tr('  Path: {path}', path=side.get('path')))
    lines.append(tr('  Size: {size} bytes; audio_md5: {audio_md5}',
                    size=side.get('size'), audio_md5=side.get('audio_md5') or '—'))
    if side.get('error'):
        lines.append(tr('  File read error: {error}', error=side['error']))
        return lines
    info = side.get('info') or {}
    if info:
        lines.append(tr('  File tags:'))
        lines.append(f"    title={_short_val(info.get('title'))}; artist={_short_val(info.get('artist'))}; "
                     f"album={_short_val(info.get('album'))}; year={_short_val(info.get('year'))}; "
                     f"genre={_short_val(info.get('genre'))}")
        lines.append(f"    track={_short_val(info.get('track'))}; album_artist={_short_val(info_text_tag(info, 'TPE2'))}; "
                     f"composer={_short_val(info_text_tag(info, 'TCOM'))}; grouping={_short_val(info_text_tag(info, 'TIT1'))}")
        if info.get('duration'):
            lines.append(tr('    duration: {duration:.2f} s; bitrate: {bitrate:.0f} kbit/s; cover: {apic}',
                            duration=info.get('duration'), bitrate=side_bitrate(side),
                            apic=tr('available') if info.get('apic') else tr('no')))
    if not show_db:
        return lines
    full = side.get('full')
    if full and full.get('library'):
        lib = full['library']
        loc = full.get('location') or {}
        lines.append(tr('  In the Mixxx database: library.id={lib_id}, track_locations.id={loc_id}',
                        lib_id=full.get('lib_id'), loc_id=full.get('loc_id')))
        lines.append(tr('    folder: {directory}', directory=loc.get('directory')))
        lines.append(f"    artist={_short_val(lib.get('artist'))}; title={_short_val(lib.get('title'))}; "
                     f"album={_short_val(lib.get('album'))}; year={_short_val(lib.get('year'))}; "
                     f"genre={_short_val(lib.get('genre'))}; tracknumber={_short_val(lib.get('tracknumber'))}")
        lines.append(f"    album_artist={_short_val(lib.get('album_artist'))}; composer={_short_val(lib.get('composer'))}; "
                     f"grouping={_short_val(lib.get('grouping'))}")
        lines.append(f"    BPM={_short_val(lib.get('bpm'))} (lock={lib.get('bpm_lock')}); key={_short_val(lib.get('key'))}; "
                     f"rating={lib.get('rating')}; comment={_short_val(lib.get('comment'))}")
        lines.append(tr('    times played={timesplayed}; last played={last_played_at}; '
                        'color={color}; duration={duration}; bitrate={bitrate}; '
                        'samplerate={samplerate}',
                        timesplayed=lib.get('timesplayed'),
                        last_played_at=_short_val(lib.get('last_played_at')), color=lib.get('color'),
                        duration=_short_val(lib.get('duration')), bitrate=lib.get('bitrate'),
                        samplerate=lib.get('samplerate')))
        lines.append(tr('    playlists: {items}', items=_short_val(', '.join(full.get('playlists') or []))))
        lines.append(tr('    crates: {items}', items=_short_val(', '.join(full.get('crates') or []))))
        lines.append(tr('  Cues in the Mixxx database:'))
        lines.extend(_cue_list_lines(full.get('cues') or []))
    else:
        lines.append(tr('  In the Mixxx database: no record'))
    return lines


def format_conflict_text(ctx):
    """Text for the conflict window and the report: what the files are and how they differ."""
    cur = ctx['current']
    ex = ctx['existing']
    show_db = bool(ctx.get('library', 'Mixxx'))
    lines = []
    lines.append(tr('Two files claim the same name: {want_name}', want_name=ctx.get('want_name', '')))
    lines.append("")
    lines.append(tr('A: the file being processed:'))
    lines.extend(_fmt_file_side(cur, show_db))
    lines.append("")
    lines.append(tr('B: the file that is already there:'))
    lines.extend(_fmt_file_side(ex, show_db))
    lines.append("")
    lines.append(tr('=== DIFFERENCES ==='))
    diffs = []

    # audio
    ma, mb = cur.get('audio_md5'), ex.get('audio_md5')
    if ma and mb:
        if ma == mb:
            diffs.append(tr('Audio: identical (audio_md5 {ma})', ma=ma))
        else:
            diffs.append(tr('Audio: DIFFERENT (A: {ma}, B: {mb}). These are different files or '
                            'versions; merging will lose one of them',
                            ma=ma, mb=mb))
    else:
        diffs.append(tr('Audio: could not compare audio_md5 (no data for one of the files)'))

    fa, fb = cur.get('full'), ex.get('full')
    la = (fa or {}).get('library') if fa else None
    lb = (fb or {}).get('library') if fb else None
    if not show_db:
        pass
    elif not la and not lb:
        diffs.append(tr('Mixxx database data: neither file has any'))
    elif not la:
        diffs.append(tr('Mixxx database data: only file B has it, file A has no record'))
    elif not lb:
        diffs.append(tr('Mixxx database data: only file A has it, file B has no record'))
    else:
        field_list = [
            ('artist', tr('Artist')), ('title', tr('Title')), ('album', tr('Album')), ('year', tr('Year')),
            ('genre', tr('Genre')), ('tracknumber', tr('Track number')), ('album_artist', 'Album artist'),
            ('composer', tr('Composer')), ('grouping', tr('Grouping')), ('bpm', 'BPM'),
            ('bpm_lock', 'BPM lock'), ('key', tr('Key')), ('rating', tr('Rating')),
            ('comment', tr('Comment')), ('color', tr('Color')), ('timesplayed', tr('Times played')),
            ('last_played_at', tr('Last played')), ('datetime_added', tr('Date added')),
            ('duration', tr('Duration')), ('bitrate', tr('Bitrate')), ('samplerate', tr('Sample rate')),
            ('replaygain', 'Replaygain'),
        ]
        same = []
        for key, label in field_list:
            va = la.get(key)
            vb = lb.get(key)
            if va != vb:
                diffs.append(tr('{label} (database): A = {va}; B = {vb}',
                                label=label, va=_short_val(va), vb=_short_val(vb)))
            else:
                same.append(label)
        # cues
        if _cue_sig(fa.get('cues')) != _cue_sig(fb.get('cues')):
            diffs.append(tr('Cues/hotcues: DIFFERENT (A: {cues_count}, B: {cues_count2})',
                            cues_count=len(fa.get('cues') or []), cues_count2=len(fb.get('cues') or [])))
            diffs.append("  A:")
            diffs.extend(_cue_list_lines(fa.get('cues') or [], '    '))
            diffs.append("  B:")
            diffs.extend(_cue_list_lines(fb.get('cues') or [], '    '))
        else:
            same.append(tr('Cues ({cues_count})', cues_count=len(fa.get('cues') or [])))
        # beatgrid / key blobs
        if (la.get('beats') != lb.get('beats') or la.get('beats_version') != lb.get('beats_version') or
                la.get('beats_sub_version') != lb.get('beats_sub_version')):
            diffs.append(tr('Beatgrid (bytes/version): different'))
        else:
            same.append('Beatgrid')
        if (la.get('key') != lb.get('key') or la.get('key_id') != lb.get('key_id') or
                fa.get('keys_hash') != fb.get('keys_hash')):
            diffs.append(tr('Key data (key/key_id/keys): different'))
        else:
            same.append(tr('Key (detailed)'))
        # playlists/crates
        if sorted(fa.get('playlists') or []) != sorted(fb.get('playlists') or []):
            diffs.append(tr('Playlists: A = {items}; B = {items2}',
                            items=_short_val(', '.join(fa.get('playlists') or [])),
                            items2=_short_val(', '.join(fb.get('playlists') or []))))
        else:
            same.append(tr('Playlists'))
        if sorted(fa.get('crates') or []) != sorted(fb.get('crates') or []):
            diffs.append(tr('Crates: A = {items}; B = {items2}',
                            items=_short_val(', '.join(fa.get('crates') or [])),
                            items2=_short_val(', '.join(fb.get('crates') or []))))
        else:
            same.append(tr('Crates'))
        # cover
        if (la.get('coverart_hash') != lb.get('coverart_hash') or
                (la.get('coverart_digest') != lb.get('coverart_digest'))):
            diffs.append(tr('Cover (database data): different'))
        else:
            same.append(tr('Cover in the database'))
        if same:
            diffs.append(tr('Identical: ') + ', '.join(same))

    lines.extend(diffs if diffs else [tr('No significant differences found.')])
    return '\n'.join(lines)


# Cue types the user creates in Mixxx: HotCue, Loop, Jump. Everything else is set
# by Mixxx itself when a track is analyzed or loaded: MainCue (2), Intro (6),
# Outro (7) and the audible-sound range (8).
USER_CUE_TYPES = (1, 4, 5)


def is_user_cue(cue):
    """True for a cue the user has set (hotcue, saved loop or jump)."""
    kind = cue.get('type')
    if kind is None or kind in USER_CUE_TYPES:
        return True
    hotcue = cue.get('hotcue')
    return hotcue is not None and int(hotcue) >= 0


def user_cue_count(side):
    """Number of user cues of a conflict side; a file Mixxx does not know has none."""
    full = (side or {}).get('full') or {}
    return sum(1 for cue in full.get('cues') or [] if is_user_cue(cue))


def _can_combine(winner, loser):
    """Whether the other user data of the loser can go to the winner without losing anything.

    Playlists, crates and the play count are always moved. Must not be looser than
    core.updater.duplicate_conflicts, or the file is deleted and its record stays.
    """
    a = ((winner or {}).get('full') or {}).get('library') or {}
    b = ((loser or {}).get('full') or {}).get('library') or {}
    if b.get('mixxx_deleted'):
        return False
    if any(a.get(field) and b.get(field) and a[field] != b[field] for field in ('rating', 'color', 'comment')):
        return False
    return not (b.get('bpm_lock') and a.get('bpm') and a.get('beats') != b.get('beats'))


LENGTH_TOLERANCE = 3.0      # seconds; a bigger difference means another version of the track
BITRATE_TOLERANCE = 1.05    # 320 and 318 kbit/s are the same quality


def side_length(side):
    """Length of the audio of a conflict side in seconds, or 0 if unknown."""
    return ((side or {}).get('info') or {}).get('duration') or 0


def side_bitrate(side):
    """Average bitrate of a conflict side in kbit/s (also correct for VBR), or 0 if unknown."""
    length = side_length(side)
    return len(side['info'].get('audio') or b'') * 8 / length / 1000 if length else 0


def _has_user_data(side):
    full = (side or {}).get('full') or {}
    library = full.get('library') or {}
    return bool(full.get('playlists') or full.get('crates')
                or any(library.get(field) for field in ('rating', 'timesplayed', 'comment', 'color')))


def automatic_winner(current, existing, by_cues=False, by_bitrate=False):
    """The side of a name conflict to keep without asking: 'current', 'existing' or None (ask).

    `by_cues`: the side with more user cues. With `by_bitrate` too, the user is asked if that
    side has the lower bitrate.
    `by_bitrate`: with the same number of cues, the side with the higher bitrate; if the
    bitrate is the same too, the files are equal and any of them will do.

    The user is always asked if the lengths differ (another version of the track), if the cues
    of a side are not known, or if user data of the other side would be lost.
    """
    sides = {'current': current or {}, 'existing': existing or {}}
    if any(side.get('uncertain') for side in sides.values()):
        return None
    length = {name: side_length(side) for name, side in sides.items()}
    if all(length.values()) and abs(length['current'] - length['existing']) > LENGTH_TOLERANCE:
        return None
    cues = {name: user_cue_count(side) for name, side in sides.items()}
    bitrate = {name: side_bitrate(side) for name, side in sides.items()}

    def better(name, other):
        return bitrate[name] > bitrate[other] * BITRATE_TOLERANCE
    if cues['current'] != cues['existing']:
        winner = max(cues, key=cues.get)
        loser = 'existing' if winner == 'current' else 'current'
        if not by_cues or (by_bitrate and better(loser, winner)):
            return None
    else:
        if not by_bitrate or not all(bitrate.values()):
            return None
        if better('current', 'existing'):
            winner = 'current'
        elif better('existing', 'current'):
            winner = 'existing'
        else:  # equal files: rather the one Mixxx knows, then the one that has the name already
            winner = 'current' if sides['current'].get('in_db') and not sides['existing'].get('in_db') else 'existing'
        loser = 'existing' if winner == 'current' else 'current'
        if not sides[winner].get('in_db') and _has_user_data(sides[loser]):
            return None  # there is no record to move the playlists and the rating to
    return winner if _can_combine(sides[winner], sides[loser]) else None


def _count(records):
    """Counters of a run by the record status."""
    def number(status):
        return sum(1 for r in records if r['status'] == status)
    return {'updated': number('updated'), 'check': number('check'), 'skipped': number('skipped'),
            'errors': number('error'),
            'merged': sum(1 for r in records if r['status'] == 'merged' or r.get('action') == 'merged_current')}


class _Postponed(Exception):
    """A name conflict found while the questions are left for the end of the run."""


def _processed_index(log_path):
    """Files finished by earlier runs: {path key: entry} and {(name, size): [entry]}."""
    by_path, by_name = {}, {}
    for entry in fs.load_jsonl(log_path):
        if entry.get('moved_only'):
            continue  # found by the check of the library, not standardized
        if entry.get('status') not in ('updated', 'check', 'merged') or not entry.get('old_path'):
            continue
        by_path.pop(fs.norm_key(entry['old_path']), None)
        if entry.get('action') == 'rename' and entry.get('new_path'):
            by_path[fs.norm_key(entry['new_path'])] = entry
            by_name.setdefault((str(entry.get('new_basename')).lower(), entry.get('new_size')), []).append(entry)
    return by_path, by_name


def _earlier_paths(log_path):
    """Where files of earlier runs were before: {path key: [paths]} and {audio_md5: [paths]}.

    If the database was not updated after those runs, it still has the earlier paths.
    """
    by_path, by_audio = {}, {}
    for entry in fs.load_logs(log_path):
        if entry.get('status') not in ('updated', 'check', 'merged') or not entry.get('old_path'):
            continue
        old_key = fs.norm_key(entry['old_path'])
        earlier = by_path.pop(old_key, [])
        if entry.get('action') == 'rename' and entry.get('new_path'):
            paths_before = earlier + [entry['old_path']]
            by_path[fs.norm_key(entry['new_path'])] = paths_before
            if entry.get('audio_md5'):
                by_audio[entry['audio_md5']] = paths_before + [entry['new_path']]
    return by_path, by_audio


def process_folder(folder, recursive=False, number=False, online=True, preview=False, log=None, progress=None,
                   conflict_resolver=None, files=None, prefer_cued=False, prefer_bitrate=False, fix_translit=False, library=None,
                   session=None, session_meta=None, keep_session=False, should_stop=None,
                   skip_processed=False, conflicts_last=False, observer=None):
    """Process a folder or an explicit list of files (`files`).

    The pipeline uses `files` when the user picked individual tracks or
    unchecked some in the list. `folder` is then the common folder of the
    chosen files. No backup copies are made: a file is replaced atomically, and a
    file that loses a merge is deleted for good.
    `prefer_cued` and `prefer_bitrate` choose the side of a conflict with more Mixxx
    cues or a higher bitrate (see automatic_winner); the resolver decides the rest.
    `fix_translit` writes Russian names in Cyrillic if the catalogs confirm the spelling.
    `library` is the DJ library the files may belong to (see core.library);
    without it the files are simply renamed on disk.

    Every change is journaled first. If the run stops (crash, closed window, full
    disk), pass `session=Session.load(...)` to continue from the same file;
    the other options are then taken from the session. `should_stop()` is checked
    between files. An interrupted run raises RunInterrupted.
    `skip_processed` leaves out files that an earlier run has finished (by the log).
    `conflicts_last` asks about name conflicts after all the other files. The resolver may
    answer {'action': 'defer'}: the file then stays in the session for the next resume,
    just like a file that was locked.
    `observer(dict)` is told about the current file and the counters before each file.
    `session_meta` is stored in the session for the caller; `keep_session` leaves
    the finished session on disk so that the caller can complete its own stage.
    """
    library = library or NullLibrary()
    try:
        with contextlib.nullcontext() if preview and session is None else work_lock():
            return _process_folder(
                folder, recursive, number, online, preview, log or print, progress, conflict_resolver, files,
                prefer_cued, prefer_bitrate, fix_translit, library, session, session_meta, keep_session,
                should_stop or (lambda: False), skip_processed, conflicts_last, observer)
    finally:
        library.close()
        if session is not None and not keep_session:
            session.release()


def _process_folder(folder, recursive, number, online, preview, log, progress, conflict_resolver, files,
                    prefer_cued, prefer_bitrate, fix_translit, library, session, session_meta, keep_session, should_stop, skip_processed,
                    conflicts_last, observer):
    resumed = session is not None
    if resumed:
        if not session.acquire():
            raise SystemExit(tr('This run is already being continued in another window.'))
        folder, files, preview = session.folder, session.files, False
        number = bool(session.options.get('number'))
        online = bool(session.options.get('online'))
        prefer_cued = bool(session.options.get('prefer_cued'))
        prefer_bitrate = bool(session.options.get('prefer_bitrate'))
        fix_translit = bool(session.options.get('fix_translit'))
        skip_processed = bool(session.options.get('skip_processed'))
        session.requeue()
    folder = os.path.abspath(folder)
    if not os.path.isdir(folder):
        raise SystemExit(tr('Folder not found: {folder}', folder=folder))
    explicit_files = files is not None
    if resumed:
        files = list(files)
    elif explicit_files:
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

    if not resumed:  # a resumed run keeps the original order, otherwise the numbering would change
        files.sort(key=file_added_ns)
    n = len(files)
    log(tr('Folder: {folder}', folder=folder))
    log((tr('MP3 files selected: {n}', n=n) if explicit_files else tr('MP3 files found: {n}', n=n))
        + (tr(' (including subfolders)') if recursive and not explicit_files else '')
        + (tr(' [PREVIEW]') if preview else ''))
    if not n:
        return {'folder': folder, 'total': 0, 'updated': 0, 'skipped': 0, 'check': 0, 'errors': 0,
                'merged': 0, 'later': 0, 'report_dir': '', 'report': '', 'records': []}

    if library.error:
        raise SystemExit(tr('Could not open the Mixxx database: {error}', error=library.error))
    if not preview:
        library.check_ready()
    library_roots = library.roots()

    report_dir = report_path = ''
    permanent_log = default_rename_log()
    run_id = session.start['run_id'] if resumed else time.strftime('%Y%m%d_%H%M%S') + f'_{os.getpid()}'
    if not preview:
        report_dir = (resumed and session.start.get('report_dir')) or os.path.join(reports_dir(), run_id)
        try:
            os.makedirs(report_dir, exist_ok=True)
            fs.require_space(report_dir, 20 * 1024 * 1024)  # the logs and the report
            sizes = {}
            for path in files:
                try:
                    sizes[os.path.dirname(path)] = max(sizes.get(os.path.dirname(path), 0), os.path.getsize(path))
                except OSError:
                    pass
            for dir_path, size in sizes.items():
                fs.require_space(dir_path, size)
            if not resumed:
                session = Session.create(
                    run_id, files, folder,
                    {'number': number, 'online': online, 'prefer_cued': prefer_cued, 'prefer_bitrate': prefer_bitrate, 'fix_translit': fix_translit,
                     'skip_processed': skip_processed}, report_dir, session_meta)
        except OSError as ex:
            raise SystemExit(tr('Could not prepare the run, no file was changed: {ex}', ex=ex))
        report_path = os.path.join(report_dir, 'report.txt')

    current_to_orig = {}
    removed_paths = set()

    def log_entry(entry, **values):
        if preview:
            return
        entry = dict({'ts': time.strftime('%Y-%m-%d %H:%M:%S'), 'run_id': run_id,
                      'folder': fs.to_db_path(folder)}, **dict(entry, **values))
        try:
            fs.append_jsonl(permanent_log, entry)
        except OSError as ex:
            # Without the log the database could not be updated: stop here, the
            # open intent in the session will be settled when the run is resumed.
            raise RunInterrupted(tr('Could not write the rename log: {ex}', ex=ex))

    def log_write(entry):
        log_entry(entry)

    def wal_write_pending(entry):
        """Write a 'pending' intent to the log before changing anything."""
        log_entry(entry, status='pending')

    def db_original_for(current_path):
        return current_to_orig.get(fs.norm_key(current_path), current_path)

    history = []  # [_earlier_paths(...)], read at the first name conflict

    def db_track_for(current_path, audio_md5=None):
        """The database record of a file, also if the database lags behind the log."""
        orig = db_original_for(current_path)
        full = library.get_track_full(path=orig)
        if full is None and fs.norm_key(orig) != fs.norm_key(current_path):
            full = library.get_track_full(path=current_path)
        if not library.name:
            return full
        if not history:
            history.append(_earlier_paths(permanent_log))
        by_path, by_audio = history[0]
        candidates = (by_path.get(fs.norm_key(orig), []) + by_path.get(fs.norm_key(current_path), [])
                      + by_audio.get(audio_md5, []))
        for path in candidates:
            if os.path.exists(fs.from_db_path(path)):
                continue  # another file has this path now
            earlier = library.get_track_full(path=path)
            # Mixxx may have added the renamed file as a new track without the user's cues
            if earlier and (full is None or user_cue_count({'full': earlier}) > user_cue_count({'full': full})):
                full = earlier
        return full

    def make_side(path, info=None, audio_md5=None, error=''):
        try:
            size = os.path.getsize(path)
        except OSError:
            size = 0
        full = db_track_for(path, audio_md5)
        return {'path': os.path.abspath(path), 'basename': os.path.basename(path), 'size': size,
                'audio_md5': audio_md5, 'info': info, 'error': error, 'full': full,
                'in_db': full is not None,
                # its cues are unknown: it may be a file that was moved by hand
                'uncertain': full is None and library.has_missing_track(os.path.basename(path))}

    resolver = MetadataResolver() if online else None
    records = []
    # names reserved per folder: every existing MP3 in the folders of the selected
    # files, including unchecked ones, so a partial selection never takes another file's name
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

    processed_by_path, processed_by_name = (_processed_index(permanent_log) if skip_processed and not number
                                            else ({}, {}))
    left_for_later = []  # [True] - the current file must be tried again when the run is resumed
    settled_merges = set()
    renamed_now = []
    removed_now = []

    def remember_rename(old_path, new_path):
        current_to_orig[fs.norm_key(new_path)] = old_path
        if fs.norm_key(new_path) != fs.norm_key(old_path):
            current_to_orig.pop(fs.norm_key(old_path), None)
        renamed_now.append([new_path, old_path])

    def still_good(entry, name):
        """The name needs nothing that an earlier run could not do or was not asked to do."""
        if fix_text(name) != name:
            return False
        title = name[:-4].rpartition(' - ')[2]
        return not (fix_translit and not entry.get('translit') and looks_translit(title))

    def known_artists():
        """Artists the user already has in Cyrillic: {name_key: name}."""
        if not artists:
            names = Counter(os.path.basename(p)[:-4].partition(' - ')[0] for p in files)
            names.update(library.artists())
            artists[0] = {}
            for name, _ in reversed(names.most_common()):  # the most frequent spelling wins
                if has_cyrillic(name) and fix_text(name) == name:
                    artists[0][name_key(name)] = clean_text(name)
        return artists[0]

    artists = {}

    def done_earlier(path):
        """An earlier run has finished this file, and it has not changed since."""
        entry = processed_by_path.get(fs.norm_key(path))
        if entry and not still_good(entry, os.path.basename(path)):
            return False
        try:
            return bool(entry) and entry.get('new_size') == os.path.getsize(path)
        except OSError:
            return False

    def delete_loser(idx, path, entry, record):
        """Delete the file that lost a merge. This cannot be undone: no copy is made."""
        if preview:
            return
        session.write_intent({'index': idx, 'kind': 'merge', 'loser': path, 'entry': entry,
                              'record': record})
        wal_write_pending(entry)
        os.remove(path)
        log_write(entry)

    def settle_intent():
        """Finish or drop the step that was open when the run was interrupted."""
        intent = session.intent
        idx, entry = intent['index'], intent['entry']
        if intent['kind'] == 'merge':
            if os.path.exists(intent['loser']):
                return  # nothing was deleted: the file is processed again
            log_write(entry)
            if intent['record'] is not None:
                records.append(intent['record'])
                session.write_done(idx, [intent['record']])
            else:
                settled_merges.add(idx)
                removed_paths.add(fs.norm_key(intent['loser']))
                removed_now.append(intent['loser'])
            return
        fs.remove_quietly(intent['tmp'])
        old_path, new_path = intent['old'], intent['new']

        def is_ready(path):
            try:
                with open(path, 'rb') as f:
                    return hashlib.md5(f.read()).hexdigest() == intent['content_md5']
            except OSError:
                return False

        if not is_ready(new_path):
            if not is_ready(old_path) or os.path.exists(new_path):
                return  # the file was not changed yet: it is processed again
            fs.rename_file(old_path, new_path)
        elif os.path.abspath(old_path) != os.path.abspath(new_path) and is_ready(old_path):
            # the same file under a name that differs only in case
            fs.rename_file(old_path, new_path)
        remember_rename(old_path, new_path)
        log_write(entry)
        records.append(intent['record'])
        session.write_done(idx, [intent['record']], renamed=renamed_now)
        renamed_now.clear()
        log(tr('[RESUMED] {src} -> {dst}', src=entry['old_basename'], dst=entry['new_basename']))

    def skip_as_processed(bname):
        log(tr('[OK] {bname}: already processed by an earlier run', bname=bname))
        records.append({'src': bname, 'dst': bname, 'status': 'skipped',
                        'notes': [tr('already processed by an earlier run')],
                        'in_library': False, 'outside_library': False})

    def process_one(idx, path, last_pass=True):
        bname = os.path.basename(path)
        dir_path = os.path.dirname(path)
        dkey = os.path.normcase(dir_path)
        old_abs = os.path.abspath(path)
        if fs.norm_key(old_abs) in removed_paths:
            log(tr('[SKIP] {bname}: the file was already removed or replaced during a merge', bname=bname))
            return
        if not os.path.isdir(dir_path):
            raise RunInterrupted(tr('The folder is unavailable: {folder}. Reconnect the drive and '
                                    'continue the run.', folder=dir_path))
        if not os.path.isfile(old_abs):
            log(tr('[SKIP] {bname}: the file no longer exists', bname=bname))
            records.append({'src': bname, 'dst': '', 'status': 'skipped', 'notes': [tr('file is missing')],
                            'in_library': False, 'outside_library': False})
            reserved.get(dkey, set()).discard(os.path.normcase(bname))
            return
        if done_earlier(old_abs):
            skip_as_processed(bname)
            return
        try:
            info = read_mp3_info(old_abs)
        except Exception as e:
            if fs.is_fatal_disk_error(e):
                os.listdir(dir_path)  # raises and stops the run if the whole drive is gone
            left_for_later.append(isinstance(e, OSError))
            log(tr('[ERROR] {bname}: {e}', bname=bname, e=e))
            records.append({'src': bname, 'dst': '', 'status': 'error', 'notes': [tr('read error: {e}', e=e)],
                            'in_library': False, 'outside_library': False})
            reserved.get(dkey, set()).discard(os.path.normcase(bname))
            return

        audio_md5 = hashlib.md5(info['audio']).hexdigest()
        old_size = len(info['raw'])
        if skip_processed and not number and any(
                e.get('audio_md5') == audio_md5 and still_good(e, bname) for e in processed_by_name.get((bname.lower(), old_size), [])):
            skip_as_processed(bname)  # the folder was moved after that run
            return
        in_roots = fs.is_under_any_root(old_abs, library_roots)
        in_library = library.is_in_library(old_abs)
        outside_library = bool(library.name) and not in_roots

        # The file is in the database but its folder is outside the library root: skip it (its path must not change outside the working folder).
        if outside_library and in_library:
            note = (tr('the file is already in the Mixxx database but its folder is outside the '
                       'library root, so it was skipped; move it to the working folder and '
                       'standardize it there'))
            log(tr('[SKIP] {bname}: {note}', bname=bname, note=note))
            records.append({'src': bname, 'dst': '', 'status': 'check', 'notes': [note],
                            'in_library': True, 'outside_library': True})
            return

        title = clean_text(info['title'])
        artist = clean_text(info['artist'])
        album = clean_text(info['album'])
        year = info['year'] if re.match(r'^\d{4}$', info['year'] or '') else ''
        genre_raw = clean_text(info['genre'])
        genre = normalize_genre(genre_raw)
        track = clean_text(info['track'])
        disc = clean_text(info['disc'])
        notes = []
        needs_check = False
        if info['repaired']:
            notes.append(tr('Russian text in a wrong encoding was repaired'))
        if fix_translit and title and artist:
            new_artist, new_title, guess = respell(artist, title, known_artists(), (
                lambda a, t: resolver.lookup_cyrillic(a, t, None if t != title else info['duration']))
                if resolver is not None else None)
            if (new_artist, new_title) != (artist, title):
                notes.append(tr('transliteration: “{old}” → “{new}”', old=f'{artist} - {title}',
                                new=f'{new_artist} - {new_title}'))
                artist, title = clean_text(new_artist), clean_text(new_title)
            if guess:
                notes.append(tr('looks like Russian in Latin letters, but the spelling was not found; '
                                'perhaps: {guess}', guess=guess))
                needs_check = True
        if outside_library and not in_library:
            notes.append(tr('the file is outside the library root and not in the database yet; '
                            'Mixxx will add it as new'))
        fields_for_skip = {'album_clean': album, 'year': year, 'genre_clean': genre, 'track': track}

        if not title or not artist:
            notes.append(tr('title/artist not recognized'))
            log(tr('[REVIEW] {bname}: ', bname=bname) + '; '.join(notes))
            records.append({'src': bname, 'dst': '', 'status': 'check', 'notes': notes,
                            'in_library': in_library, 'outside_library': outside_library})
            return

        normalized_artist = artist_case(artist)
        if normalized_artist != artist:
            notes.append(tr('artist (Title Case): “{artist}” → “{normalized_artist}”',
                            artist=artist, normalized_artist=normalized_artist))
            artist = normalized_artist

        fields_for_skip.update({'artist_clean': artist, 'title_clean': title})

        normalized_title = title_case(title)
        if normalized_title != title:
            notes.append(tr('title (Title Case): “{title}” → “{normalized_title}”',
                            title=title, normalized_title=normalized_title))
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
            log(tr('[OK] {bname}: already standard', bname=bname))
            records.append({'src': bname, 'dst': bname, 'status': 'skipped', 'notes': [],
                            'in_library': in_library, 'outside_library': outside_library})
            return

        cand = None
        if need_online and resolver is not None:
            try:
                query = (artist, title, info['duration'], album if not album_junk else '')
                if query not in resolver.lookup_cache:  # a postponed conflict asks twice
                    resolver.lookup_cache = {query: resolver.lookup(*query)}
                cand = resolver.lookup_cache[query]
                if cand is None and resolver.offline:
                    resolver.lookup_cache.clear()
                    notes.append(tr('online lookup skipped: no connection'))
                    needs_check = True
            except Exception as e:
                notes.append(tr('online lookup failed: {e}', e=e))
                needs_check = True
                cand = None

        new_album, new_year = album, year
        cand_cover_url = ''
        if cand:
            if cand.get('artist'):
                new_artist = canonical_artist(artist, cand.get('artist'))
                if new_artist != artist:
                    notes.append(tr('artist: “{artist}” → “{new_artist}”', artist=artist, new_artist=new_artist))
                    artist = new_artist
            c_album = clean_text(cand.get('album', ''))
            c_year = cand.get('year', '') if re.match(r'^\d{4}$', cand.get('year', '') or '') else ''
            if album_junk or album_comp:
                if c_album:
                    if c_album != new_album:
                        notes.append(tr('album: “{new_album}” → “{c_album}”',
                                        new_album=new_album or '—', c_album=c_album))
                    new_album = c_album
                    if c_year:
                        if c_year != new_year and new_year:
                            notes.append(tr('year: {new_year} → {c_year}', new_year=new_year, c_year=c_year))
                        new_year = c_year
            else:
                if not new_year and c_year:
                    new_year = c_year
            cand_cover_url = cand.get('cover') or ''

        base_name = sanitize_name(f'{artist} - {title}.mp3')
        fields_for_skip.update({'artist_clean': artist, 'title_clean': title})
        if (title == clean_text(info['title']) and artist == clean_text(info['artist'])
                and already_standard(info, fields_for_skip, base_name, num_val)):
            log(tr('[OK] {bname}: already standard', bname=bname))
            records.append({'src': bname, 'dst': bname, 'status': 'skipped', 'notes': [],
                            'in_library': in_library, 'outside_library': outside_library})
            return

        if not genre:
            genre = guess_genre(artist, new_album, title)
            notes.append(tr('genre detected automatically: {genre}', genre=genre))

        base_name = sanitize_name(f'{artist} - {title}.mp3')

        if not new_year:
            notes.append(tr('year not determined'))
            needs_check = True
        if is_junk_album(new_album):
            new_album = ''
            notes.append(tr('album not determined'))
            needs_check = True

        # cover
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
                    notes.append(tr('the placeholder cover was not replaced (download failed)'))
        elif cover_stub:
            new_cover_body = None
            if not online:
                notes.append(tr('the placeholder cover was removed (online lookup is off)'))
            else:
                notes.append(tr('the placeholder cover was removed (no new one found)'))

        # Latin script instead of Cyrillic
        has_cyr_title = bool(re.search(r'[а-яё]', title.lower()))
        has_cyr_artist = bool(re.search(r'[а-яё]', artist.lower()))
        if not has_cyr_title and not has_cyr_artist and re.search(r'[а-яё]', bname.lower()):
            notes.append(tr('title/artist are in Latin script but the file name is in Cyrillic: '
                            'looks like a transliteration'))
            needs_check = True

        # TRCK
        if number:
            new_track = str(num_val)
        else:
            new_track = track

        # name and conflict check
        want_name = f'{num_val}. {base_name}' if number else base_name
        reserved_dir = reserved.setdefault(dkey, set())
        reserved_dir.discard(os.path.normcase(bname))
        conflict_action = ''
        if idx in settled_merges:  # the losing file was deleted just before the interruption
            conflict_action = 'merged_current'
            notes.append(tr('merge: kept the current file, the existing one was '
                            'deleted'))
        final_name = None
        occupied_path = os.path.join(dir_path, want_name)
        same_name = os.path.normcase(want_name) == os.path.normcase(bname)
        occupied = os.path.exists(occupied_path) and fs.norm_key(occupied_path) != fs.norm_key(old_abs)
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
                'want_name': want_name, 'library': library.name,
                'current': make_side(old_abs, info=info, audio_md5=audio_md5),
                'existing': make_side(existing_path, info=ex_info, audio_md5=ex_md5, error=ex_error),
            }
            ctx['current']['db_original'] = old_abs
            ctx['existing']['db_original'] = ex_orig
            ctx_text = format_conflict_text(ctx)
            decision = None
            chosen = None if ex_error else automatic_winner(ctx['current'], ctx['existing'], prefer_cued,
                                                            prefer_bitrate)
            if chosen:
                decision = {'action': 'merge', 'winner': chosen}
                reason = tr('bitrate {ours:.0f} (A) and {theirs:.0f} (B) kbit/s', ours=side_bitrate(ctx['current']),
                            theirs=side_bitrate(ctx['existing']))
                if library.name:
                    reason = tr('cues {ours} (A) and {theirs} (B)', ours=user_cue_count(ctx['current']),
                                theirs=user_cue_count(ctx['existing'])) + ', ' + reason
                log(tr('[AUTO CONFLICT] {bname} -> {want_name}: {reason}; kept {kept}', bname=bname,
                       want_name=want_name, reason=reason,
                       kept=tr('current file A') if chosen == 'current' else tr('existing file B')))
            elif preview or conflict_resolver is None:
                decision = {'action': 'keep_both'}
            elif not last_pass:
                reserved_dir.add(os.path.normcase(bname))
                raise _Postponed()
            else:
                try:
                    decision = conflict_resolver(ctx)
                except Exception as e:
                    log(tr('Conflict window error: {e}', e=e))
                    decision = {'action': 'keep_both'}
            if not decision:
                decision = {'action': 'keep_both'}
            action = decision.get('action', 'keep_both')

            if action in ('skip', 'defer'):
                note = (tr('name conflict: skipped by the user') if action == 'skip' else
                        tr('name conflict: left for later'))
                left_for_later.append(action == 'defer')
                log(tr('[SKIP] {bname} -> {want_name}: {note}', bname=bname, want_name=want_name, note=note))
                records.append({'src': bname, 'dst': '', 'status': 'check', 'notes': [note],
                                'conflict_text': ctx_text, 'in_library': in_library,
                                'outside_library': outside_library})
                reserved_dir.add(os.path.normcase(bname))
                return

            if action == 'merge':
                winner = decision.get('winner')
                if winner not in ('current', 'existing'):
                    winner = 'existing'
                if winner == 'existing':
                    # the current file loses
                    entry = {'action': 'merged_away', 'old_path': fs.to_db_path(old_abs),
                             'new_path': '', 'merged_into': fs.to_db_path(existing_path),
                             'old_basename': bname, 'new_basename': os.path.basename(existing_path),
                             'audio_md5': audio_md5, 'old_size': old_size, 'new_size': old_size,
                             'status': 'merged', 'in_library': in_library,
                             'outside_library': outside_library, 'path_changed': False,
                             'cue_preference': bool(chosen),
                             'loser_cues': user_cue_count(ctx['current']),
                             'confirmed': not chosen,
                             'notes': [tr('merge: kept existing file B')]}
                    record = {'src': bname, 'dst': os.path.basename(existing_path), 'status': 'merged',
                              'notes': [tr('merge: kept file B ({basename}); file A was '
                                           'deleted',
                                           basename=os.path.basename(existing_path))],
                              'conflict_text': ctx_text, 'in_library': in_library,
                              'outside_library': outside_library}
                    try:
                        delete_loser(idx, old_abs, entry, record)
                    except Exception as e:
                        if fs.is_fatal_disk_error(e):
                            raise
                        left_for_later.append(isinstance(e, OSError))
                        note = tr('could not delete the losing file: {e}', e=e)
                        log(tr('[ERROR] {bname}: {note}', bname=bname, note=note))
                        records.append({'src': bname, 'dst': '', 'status': 'error', 'notes': [note],
                                        'in_library': in_library, 'outside_library': outside_library})
                        reserved_dir.add(os.path.normcase(bname))
                        return
                    log(tr('[MERGE] {bname}: kept existing file {basename}; the current file was '
                           'deleted',
                           bname=bname, basename=os.path.basename(existing_path)))
                    records.append(record)
                    reserved.get(dkey, set()).discard(os.path.normcase(bname))
                    return
                else:
                    # winner == 'current': the existing file loses
                    loser_path = existing_path
                    loser_orig = ex_orig
                    loser_size = 0
                    try:
                        loser_size = os.path.getsize(loser_path)
                    except OSError:
                        pass
                    entry = {'action': 'merged_away', 'old_path': fs.to_db_path(loser_orig),
                             'new_path': '', 'merged_into': fs.to_db_path(occupied_path),
                             'old_basename': os.path.basename(loser_path), 'new_basename': want_name,
                             'audio_md5': ex_md5, 'old_size': loser_size, 'new_size': loser_size,
                             'status': 'merged', 'in_library': bool(ctx['existing'].get('in_db')),
                             'outside_library': False, 'path_changed': False,
                             'cue_preference': bool(chosen),
                             'loser_cues': user_cue_count(ctx['existing']),
                             'confirmed': not chosen,
                             'notes': [tr('merge: kept current file A')]}
                    try:
                        delete_loser(idx, loser_path, entry, None)
                    except Exception as e:
                        if fs.is_fatal_disk_error(e):
                            raise
                        left_for_later.append(isinstance(e, OSError))
                        note = tr('could not delete the existing file during the merge: {e}', e=e)
                        log(tr('[ERROR] {bname}: {note}', bname=bname, note=note))
                        records.append({'src': bname, 'dst': '', 'status': 'error', 'notes': [note],
                                        'in_library': in_library, 'outside_library': outside_library})
                        reserved_dir.add(os.path.normcase(bname))
                        return
                    log(tr('[MERGE] {bname}: existing file {basename} was deleted; the current file will be named {want_name}',
                           bname=bname, basename=os.path.basename(existing_path), want_name=want_name))
                    removed_paths.add(fs.norm_key(existing_path))
                    removed_now.append(existing_path)
                    current_to_orig.pop(fs.norm_key(existing_path), None)
                    conflict_action = 'merged_current'
                    notes.append(tr('merge: kept the current file, the existing one was '
                                    'deleted'))
                    final_name = want_name
                    reserved_dir.add(os.path.normcase(final_name))

        if final_name is None:
            final_name = unique_name(want_name, new_year, reserved_dir, dir_path, bname)
            if final_name != want_name:
                notes.append(tr('name adjusted to avoid a clash: {final_name}', final_name=final_name))
                if not conflict_action:
                    conflict_action = 'keep_both'
            reserved_dir.add(os.path.normcase(final_name))

        # tags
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
            raise RuntimeError(tr('internal error: the audio changed'))

        dst = os.path.join(dir_path, final_name)
        status = 'check' if needs_check else 'updated'
        rec = {'src': bname, 'dst': final_name, 'status': status, 'notes': notes,
               'title': title, 'artist': artist, 'album': new_album, 'year': new_year, 'genre': genre,
               'track': new_track, 'in_library': in_library, 'outside_library': outside_library,
               'action': conflict_action}
        if not preview:
            fs.require_space(dir_path, len(new_bytes))
            entry = {'action': 'rename', 'old_path': fs.to_db_path(old_abs), 'new_path': fs.to_db_path(dst),
                     'old_basename': bname, 'new_basename': final_name, 'audio_md5': audio_md5,
                     'old_size': old_size, 'new_size': len(new_bytes), 'status': status,
                     'in_library': in_library, 'outside_library': outside_library,
                     'path_changed': os.path.abspath(dst) != os.path.abspath(old_abs),
                     'conflict': conflict_action, 'notes': notes, 'translit': fix_translit}
            tmp = fs.temp_path_beside(old_abs)
            session.write_intent({'index': idx, 'kind': 'rename', 'old': old_abs, 'new': dst, 'tmp': tmp,
                                  'content_md5': hashlib.md5(new_bytes).hexdigest(),
                                  'entry': entry, 'record': rec})
            wal_write_pending(entry)
            fs.write_file_atomic(old_abs, new_bytes, tmp)
            if os.path.abspath(dst) != os.path.abspath(old_abs):
                fs.rename_file(old_abs, dst)
            remember_rename(old_abs, dst)
            log_write(entry)
        records.append(rec)
        if needs_check:
            log(tr('[REVIEW] {bname} -> {final_name}: ', bname=bname, final_name=final_name) + '; '.join(notes))
        else:
            log(f'[OK] {bname} -> {final_name}'
                + (f' | {new_album}, {new_year}, {genre}' if new_album or new_year else ''))

    try:
        if resumed:
            for entry in session.done.values():
                records.extend(entry.get('records') or [])
                for new_path, old_path in entry.get('renamed') or []:
                    current_to_orig[fs.norm_key(new_path)] = old_path
                removed_paths.update(fs.norm_key(p) for p in entry.get('removed') or [])
            log(tr('Continuing the interrupted run: {done} of {total} files are already done',
                   done=len(session.done), total=n))
            if session.intent:
                settle_intent()
        queue = [(idx, path, not conflicts_last) for idx, path in enumerate(files, 1)
                 if session is None or idx not in session.done]
        finished = n - len(queue)
        instant = {idx for idx, path, _ in queue if done_earlier(path)}  # skipped without reading the file
        work_left = len(queue) - len(instant)
        while queue:
            idx, path, last_pass = queue.pop(0)
            if progress:
                progress(finished, n)
            if observer:
                observer(dict(_count(records), file=path, done=finished, total=n, work_left=work_left))
            if should_stop():
                raise RunInterrupted(tr('Stopped. The run can be continued later from the same file.'))
            if not preview:
                library.check_still_ready()
            first = len(records)
            left_for_later.clear()
            try:
                process_one(idx, path, last_pass)
            except _Postponed:
                log(tr('[CONFLICT] {bname}: the question is left for the end of the run',
                       bname=os.path.basename(path)))
                queue.append((idx, path, True))
                continue
            except Exception as ex:
                if fs.is_fatal_disk_error(ex):
                    raise
                # one locked or damaged file must not stop the whole run
                left_for_later.append(isinstance(ex, OSError))
                bname = os.path.basename(path)
                log(tr('[ERROR] {bname}: {e}', bname=bname, e=ex))
                records[first:] = [{'src': bname, 'dst': '', 'status': 'error', 'notes': [str(ex)],
                                    'in_library': False, 'outside_library': False}]
                reserved.setdefault(os.path.normcase(os.path.dirname(path)), set()).add(os.path.normcase(bname))
            finished += 1
            work_left -= idx not in instant
            if session is not None:
                session.write_done(idx, records[first:], renamed=renamed_now, removed=removed_now,
                                   retry=any(left_for_later))
            renamed_now.clear()
            removed_now.clear()
        if session is not None and keep_session:
            session.write_stage('db')
    except OSError as ex:
        session.release()
        raise RunInterrupted(tr('The run stopped: {ex}. No file was damaged. Free up disk space or '
                                'reconnect the drive, then continue the run.', ex=ex))
    except BaseException:
        if session is not None:
            session.release()
        raise

    if progress:
        progress(n, n)
    later = len(session.left_for_later) if session is not None else 0
    summary = dict(_count(records), folder=folder, total=n, later=later, report_dir=report_dir,
                   report=report_path, records=records)
    updated, check, skipped = summary['updated'], summary['check'], summary['skipped']
    errors, merged = summary['errors'], summary['merged']
    log('—' * 40)
    log(tr('Total: processed {updated}, already standard {skipped}, need review {check}, merged '
           '{merged}, errors {errors}',
           updated=updated, skipped=skipped, check=check, merged=merged, errors=errors))
    if later:
        log(tr('Left for later: {later}. Continue the run to process these files again.', later=later))
    if report_dir:
        log(tr('Report: {report}', report=report_path))
    if report_path:
        try:
            lines = [tr('Standardize names: report {time}', time=time.strftime('%d.%m.%Y %H:%M:%S')),
                     tr('Folder: {folder}', folder=folder),
                     tr('Processed: {updated}; already standard: {skipped}; need review: {check}; '
                        'merged: {merged}; errors: {errors}',
                        updated=updated, skipped=skipped, check=check, merged=merged, errors=errors),
                     '']
            check_recs = [r for r in records if r['status'] == 'check']
            lines.append(tr('=== NEED REVIEW ==='))
            if check_recs:
                for r in check_recs:
                    lines.append(f"{r['src']} -> {r.get('dst', '')}: " + '; '.join(r.get('notes', [])))
                    if r.get('conflict_text'):
                        lines.append(r['conflict_text'])
                        lines.append('')
            else:
                lines.append(tr('none'))
            lines.append('')
            lines.append(tr('=== CHANGES ==='))
            for r in records:
                if r['status'] in ('updated', 'check', 'merged'):
                    lines.append(f"{r['src']} -> {r.get('dst', '')}" + (f" [{r.get('status')}]" if r['status'] == 'merged' else ''))
                    if r.get('title') is not None:
                        lines.append(f"    TIT2={r.get('title', '')!r} TPE1={r.get('artist', '')!r} TALB={r.get('album', '')!r} "
                                     f"TDRC={r.get('year', '')!r} TCON={r.get('genre', '')!r} TRCK={r.get('track', '')!r}")
                    if r.get('notes'):
                        lines.append('    ' + '; '.join(r['notes']))
                elif r['status'] == 'error':
                    lines.append(tr('{src}: ERROR ', src=r['src']) + '; '.join(r.get('notes', [])))
            with open(report_path, 'w', encoding='utf-8-sig') as f:
                f.write('\n'.join(lines))
        except Exception as e:
            log(tr('Could not write the report: {e}', e=e))
    if session is not None:
        if keep_session:
            summary['session'] = session
        else:
            session.finish()
    return summary
