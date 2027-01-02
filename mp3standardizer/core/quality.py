# -*- coding: utf-8 -*-
"""Find tracks with a low bitrate. Nothing is ever changed: files and the Mixxx database are only read.

  * probe(path)     - bitrate, length and tags of an MP3 file, usually from its first 128 KB;
  * find_tracks(..) - MP3 files of the Mixxx library or of folders;
  * scan(..)        - the tracks below a limit, the worst first;
  * web_page(..)    - a page with a search link for each of them.
"""
import json
import os
import re
import time

from ..i18n import current_language, tr
from . import fsutil as fs
from . import mixxx as mx
from . import standardize as sd
from .audit import SKIPPED_FOLDERS, _frame_length, _KBPS
from .cyrillic import fix_text

LIMITS = (320, 256, 192, 128)
HEAD = 128 * 1024
TOLERANCE = 0.98     # the average of a 320 kbit/s file may come out a little lower
# Average of a variable bitrate -> constant bitrate of the same quality (LAME -V6, -V2, -V1, -V0)
SAME_QUALITY = ((0, 0), (115, 128), (190, 192), (225, 256), (245, 320))


def constant_equivalent(average, variable, level=None):
    """Constant bitrate of the same quality, for comparing with a limit.

    `level` is the -V setting in the file. The average depends on the music, so a quiet
    -V0 track may have 220 kbit/s and still be as good as 320.
    """
    average /= TOLERANCE
    if not variable:
        return average
    equal = {0: 320, 1: 256, 2: 192}.get(level, 0)
    for (low, low_equal), (high, high_equal) in zip(SAME_QUALITY, SAME_QUALITY[1:]):
        if average <= high:
            return max(equal, low_equal + (average - low) * (high_equal - low_equal) / (high - low))
    return max(equal, 320, average)


def _lame_level(data, xing):
    """The -V setting LAME has written after the Xing header, or None."""
    flags, at = data[xing + 7], xing + 8
    at += 4 * (flags & 1) + 4 * (flags >> 1 & 1) + 100 * (flags >> 2 & 1)
    if not flags & 8 or data[at + 4:at + 8] != b'LAME' or data[at + 13:at + 14] == b'' or data[at + 13] & 15 not in (3, 4, 5):
        return None
    return (100 - _number(data, at)) // 10


def _frame(data, at):
    """(kbit/s, sample rate, samples, offset of the Xing header) of the frame at `at`."""
    version, layer = data[at + 1] >> 3 & 3, 4 - (data[at + 1] >> 1 & 3)
    first, mono = version == 3, data[at + 3] >> 6 == 3
    rate = (44100, 48000, 32000)[data[at + 2] >> 2 & 3] // {3: 1, 2: 2, 0: 4}[version]
    samples = 384 if layer == 1 else 1152 if layer == 2 or first else 576
    side = (17 if mono else 32) if first else (9 if mono else 17)
    return _KBPS[(first, layer)][(data[at + 2] >> 4) - 1], rate, samples, at + 4 + side


def _first_frame(data):
    at = data.find(b'\xff')
    while at >= 0:
        size = _frame_length(data, at)
        if size and _frame_length(data, at + size):
            return at
        at = data.find(b'\xff', at + 1)
    return -1


def _number(data, at):
    return int.from_bytes(data[at:at + 4], 'big')


def _measure(path, start, size, data):
    """(average kbit/s, seconds, variable?, -V setting or None)"""
    at = _first_frame(data)
    if at < 0:
        raise ValueError(tr('no MP3 audio inside'))
    kbps, rate, samples, xing = _frame(data, at)
    sound = size - start - at
    frames, variable, level = 0, False, None
    if data[xing:xing + 4] in (b'Xing', b'Info') and data[xing + 7] & 1:
        frames, variable = _number(data, xing + 8), data[xing:xing + 4] == b'Xing'
        level = _lame_level(data, xing) if variable else None
    elif data[at + 36:at + 40] == b'VBRI':
        frames, variable = _number(data, at + 50), True
    if frames:
        seconds = frames * samples / rate
        average = sound * 8 / 1000 / seconds
        if 8 <= average <= 330:
            if not variable:    # "Info" is a file with one bitrate: the second frame tells which
                second = at + _frame_length(data, at)
                average = _frame(data, second)[0] if _frame_length(data, second) else average
            return average, seconds, variable, level
    else:
        seen, position = set(), at
        while True:
            length = _frame_length(data, position)
            if not length:
                break
            seen.add(_frame(data, position)[0])
            position += length
        if len(seen) == 1:
            return kbps, sound * 8 / 1000 / kbps, False, None
    # no usable header and different frames: count them all
    with open(path, 'rb') as f:
        f.seek(start)
        sound = f.read()
    seconds = sd.mpeg_duration(sound)
    if not seconds:
        raise ValueError(tr('no MP3 audio inside'))
    return len(sound) * 8 / 1000 / seconds, seconds, True, None


def probe(path):
    """{'bitrate', 'duration', 'vbr', 'equivalent', 'artist', 'title'} of an MP3 file."""
    size = os.path.getsize(path)
    with open(path, 'rb') as f:
        head = f.read(10)
        start = 0
        if head[:3] == b'ID3' and len(head) == 10:
            start = 10 + sd.read_syncsafe(head[6:10])
        f.seek(0)
        tag = f.read(start)
        data = f.read(HEAD)
    bitrate, seconds, variable, level = _measure(path, start, size, data)
    texts = {'TPE1': '', 'TIT2': ''}
    try:
        for frame in sd.parse_id3(tag)[2]:
            if frame['id'] in texts and frame['body']:
                texts[frame['id']] = fix_text(sd.decode_text(frame['body'])).strip('\x00 ')
    except Exception:
        pass  # a broken tag: the file name is used
    return {'bitrate': round(bitrate), 'duration': seconds, 'vbr': variable,
            'equivalent': round(constant_equivalent(bitrate, variable, level)),
            'artist': texts['TPE1'], 'title': texts['TIT2']}


def _names(artist, title, path):
    """Artist and title for the list and the search; the file name fills the gaps."""
    artist, title = sd.clean_text(fix_text(artist or '')), sd.clean_text(fix_text(title or ''))
    if not artist or not title:
        stem = re.sub(r'^\d{1,5}\.\s+', '', os.path.splitext(os.path.basename(path))[0])
        first, dash, second = sd.clean_text(stem.replace('_', ' ')).partition(' - ')
        if dash:
            artist, title = artist or first, title or second
        else:
            title = title or first
    return artist, title


def find_tracks(folders=(), db_path=None):
    """[(path, artist, title)]: MP3 files of `folders`, or of the Mixxx library if there are none.

    Returns (tracks, number of library tracks whose file is not there).
    """
    found, missing = {}, 0
    if folders:
        for root in folders:
            if os.path.isfile(root):
                if root.lower().endswith('.mp3'):
                    found[fs.norm_key(root)] = (root, '', '')
                continue
            for folder, dirs, names in os.walk(root):
                dirs[:] = sorted(d for d in dirs if d.lower() not in SKIPPED_FOLDERS)
                for name in sorted(names):
                    if name.lower().endswith('.mp3') and not name.startswith(fs.TMP_PREFIX):
                        path = os.path.join(folder, name)
                        found[fs.norm_key(path)] = (path, '', '')
        return list(found.values()), missing
    db = mx.MixxxDB(db_path)
    try:
        if db.error:
            raise RuntimeError(db.error)
        rows = db.con.execute('SELECT t.location, l.artist, l.title FROM track_locations t '
                              'JOIN library l ON l.location=t.id WHERE NOT coalesce(l.mixxx_deleted, 0)').fetchall()
    finally:
        db.close()
    for location, artist, title in rows:
        path = mx.from_db_path(location or '')
        if not path.lower().endswith('.mp3'):
            continue
        if os.path.isfile(path):
            found[fs.norm_key(path)] = (path, artist, title)
        else:
            missing += 1
    return list(found.values()), missing


def scan(folders=(), limit=320, db_path=None, progress=None, should_stop=None):
    """Returns {'tracks': [...], 'checked', 'missing', 'errors': [...], 'limit', 'stopped'}."""
    files, missing = find_tracks(folders, db_path)
    result = {'tracks': [], 'checked': 0, 'missing': missing, 'errors': [], 'limit': limit, 'stopped': False}
    for number, (path, artist, title) in enumerate(files, 1):
        if should_stop and should_stop():
            result['stopped'] = True
            break
        try:
            info = probe(path)
        except Exception as ex:
            result['errors'].append(f'{path}: {ex}')
        else:
            if info['equivalent'] < limit:
                info['artist'], info['title'] = _names(artist or info['artist'], title or info['title'], path)
                result['tracks'].append(dict(info, path=path))
        result['checked'] = number
        if progress:
            progress(number, len(files))
    result['tracks'].sort(key=lambda t: (t['equivalent'], t['artist'].lower(), t['title'].lower()))
    return result


def quality_text(track):
    """"192", or "~245 VBR" for a variable bitrate."""
    return f"~{track['bitrate']} VBR" if track['vbr'] else str(track['bitrate'])


def length_text(seconds):
    seconds = round(seconds)
    return f'{seconds // 60}:{seconds % 60:02d}'


def summary(result):
    lines = [tr('Files checked: {checked}. Below {limit} kbit/s: {found}.', checked=result['checked'],
                limit=result['limit'], found=len(result['tracks']))]
    if result['stopped']:
        lines.append(tr('The check was stopped, so the list is not complete.'))
    if result['missing']:
        lines.append(tr('Tracks of the library without a file: {n}. Mixxx DB Doctor can look for them.', n=result['missing']))
    if result['errors']:
        lines.append(tr('MP3 files that cannot be read: {n}', n=len(result['errors'])))
    return '\n'.join(lines)


def web_page(result):
    """The list as one HTML file that works without the program and the internet."""
    data = {
        'rows': [{'q': quality_text(t), 'k': t['equivalent'], 'a': t['artist'], 't': t['title'],
                  'l': length_text(t['duration']), 'p': t['path']} for t in result['tracks']],
        'limit': result['limit'],
        'text': {
            'replaced': tr('Replaced'), 'shown': tr('Shown: {n} of {total}', n='%n', total='%t'),
            'nothing': tr('There are no tracks for these settings.'),
        },
    }
    texts = {
        'LANG': current_language(), 'TITLE': tr('Tracks to replace'),
        'SUMMARY': tr('Found below {limit} kbit/s: {found}. The list was made on {date}.', limit=result['limit'],
                      found=len(result['tracks']), date=time.strftime('%d.%m.%Y')),
        'HOW': tr('Click a track: the search opens in a new tab.'),
        'WHERE': tr('Where to search'), 'ENGINES': tr('Search engines'), 'SHOPS': tr('Music stores'),
        'BELOW': tr('Quality below'), 'FILTER': tr('Find in the list'),
        'HIDE': tr('Hide replaced'), 'QUALITY': tr('kbit/s'), 'TRACK': tr('Track'), 'LENGTH': tr('Length'),
        'FILE': tr('File'),
    }
    page = _PAGE
    for key, value in texts.items():
        page = page.replace('{{' + key + '}}', value.replace('&', '&amp;').replace('<', '&lt;').replace('"', '&quot;'))
    return page.replace('{{DATA}}', json.dumps(data, ensure_ascii=False).replace('<', '\\u003c'))


def save_web_page(result, path):
    fs.write_file_atomic(path, web_page(result).encode('utf-8', 'replace'), fs.temp_path_beside(path))


def save_json(result, path):
    """The list for other programs: [{"artist", "title", "duration", "file", "path"}]."""
    rows = [{'artist': t['artist'], 'title': t['title'], 'duration': length_text(t['duration']),
             'file': os.path.basename(t['path']), 'path': t['path']}
            for t in result['tracks']]
    text = json.dumps(rows, ensure_ascii=False, indent=2) + '\n'
    fs.write_file_atomic(path, text.encode('utf-8', 'replace'), fs.temp_path_beside(path))


_PAGE = '''<!DOCTYPE html>
<html lang="{{LANG}}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<title>{{TITLE}}</title>
<style>
*{box-sizing:border-box}
body{margin:0;background:#fff;color:#101c3d;font:16px/1.45 "Segoe UI",system-ui,sans-serif}
header{background:#050b28;color:#fff;padding:28px max(20px,calc(50vw - 560px)) 24px}
h1{margin:0 0 6px;font-size:30px;line-height:1.2}
header p{margin:0;color:#bcc8ee}
form{position:sticky;top:0;z-index:1;display:flex;flex-wrap:wrap;gap:12px 18px;align-items:end;background:#eef1fa;padding:14px max(20px,calc(50vw - 560px));border-bottom:1px solid #c9d1ea}
label{font-size:14px;color:#3b486f}
label span{display:block;margin-bottom:3px}
input:not([type=checkbox]),select{font:inherit;color:#101c3d;background:#fff;border:1px solid #8d99c2;border-radius:4px;padding:6px 8px;height:38px;width:170px}
input:disabled{background:#e2e6f3;color:#68739a}
input[type=checkbox]{width:18px;height:18px;margin:0 6px 0 0;vertical-align:-3px;accent-color:#c2185b}
.check{padding-bottom:8px}
:focus-visible{outline:3px solid #c2185b;outline-offset:2px}
main{padding:14px max(20px,calc(50vw - 560px)) 60px}
table{width:100%;border-collapse:collapse}
th{text-align:left;font-size:14px;color:#3b486f;font-weight:600}
th,td{padding:9px 14px 9px 0;border-bottom:1px solid #dde2f1;vertical-align:top}
.q{white-space:nowrap;font-weight:600;font-variant-numeric:tabular-nums}
.bad{color:#b3134f}
.l{font-variant-numeric:tabular-nums}
a{color:#1a3fa8;font-weight:600}
a:visited{color:#6a3d8f}
.p{font-size:13px;color:#56618a;overflow-wrap:anywhere}
.done a{text-decoration:line-through;font-weight:400}
@media(max-width:700px){.l,.p,.lh,.ph{display:none}input:not([type=checkbox]),select{width:100%}form{position:static}form label{flex:1 1 140px}}
</style>
</head>
<body>
<header><h1>{{TITLE}}</h1><p>{{SUMMARY}}</p><p>{{HOW}}</p></header>
<form id="form">
<label><span>{{WHERE}}</span><select id="where"><optgroup label="{{ENGINES}}" id="engines"></optgroup><optgroup label="{{SHOPS}}" id="shops"></optgroup></select></label>
<label><span>{{BELOW}}</span><select id="below"></select></label>
<label><span>{{FILTER}}</span><input id="filter" type="search"></label>
<label class="check"><input type="checkbox" id="hide">{{HIDE}}</label>
</form>
<main>
<p id="shown" role="status"></p>
<table><thead><tr><th>{{QUALITY}}</th><th>{{TRACK}}</th><th class="lh">{{LENGTH}}</th><th class="ph">{{FILE}}</th><th id="replaced"></th></tr></thead><tbody id="rows"></tbody></table>
</main>
<script>
const DATA = {{DATA}};
const ENGINES = {
  google: ['Google', 'https://www.google.com/search?q='],
  yandex: ['\\u042f\\u043d\\u0434\\u0435\\u043a\\u0441', 'https://yandex.ru/search/?text='],
  duck: ['DuckDuckGo', 'https://duckduckgo.com/?q='],
  bing: ['Bing', 'https://www.bing.com/search?q='],
  yahoo: ['Yahoo', 'https://search.yahoo.com/search?p='],
  rambler: ['\\u0420\\u0430\\u043c\\u0431\\u043b\\u0435\\u0440', 'https://nova.rambler.ru/search?query=']
};
const SHOPS = {
  beatport: ['Beatport', 'https://www.beatport.com/search?q='],
  bandcamp: ['Bandcamp', 'https://bandcamp.com/search?q='],
  juno: ['Juno Download', 'https://www.junodownload.com/search/?q%5Ball%5D%5B%5D=']
};
const $ = id => document.getElementById(id);
const store = {
  get(k, d) { try { return JSON.parse(localStorage.getItem('mp3quality.' + k)) ?? d; } catch { return d; } },
  set(k, v) { try { localStorage.setItem('mp3quality.' + k, JSON.stringify(v)); } catch {} }
};
for (const [box, list] of [['engines', ENGINES], ['shops', SHOPS]])
  for (const key in list) $(box).append(new Option(list[key][0], key));
for (const limit of [320, 256, 192, 128].filter(n => n <= DATA.limit)) $('below').append(new Option(limit, limit));
if (!$('below').options.length) $('below').append(new Option(DATA.limit, DATA.limit));
const done = new Set(store.get('done', []));
const saved = store.get('form', {where: document.documentElement.lang === 'ru' ? 'yandex' : 'google'});
if (saved.where) $('where').value = saved.where;
if (!$('where').value) $('where').value = 'google';
$('replaced').textContent = DATA.text.replaced;

const rows = DATA.rows.map(r => {
  const tr = document.createElement('tr'), cell = (name, text) => {
    const td = tr.insertCell(); td.className = name; td.textContent = text; return td;
  };
  cell('q' + (r.k < 192 ? ' bad' : ''), r.q);
  const a = document.createElement('a');
  a.textContent = [r.a, r.t].filter(Boolean).join(' - '); a.target = '_blank'; a.rel = 'noopener noreferrer';
  cell('t', '').append(a);
  cell('l', r.l); cell('p', r.p);
  const box = document.createElement('input');
  box.type = 'checkbox'; box.checked = done.has(r.p); box.setAttribute('aria-label', DATA.text.replaced + ': ' + a.textContent);
  box.onchange = () => { done[box.checked ? 'add' : 'delete'](r.p); store.set('done', [...done]); show(); };
  cell('d', '').append(box);
  $('rows').append(tr);
  return {r, tr, a, box, text: (a.textContent + ' ' + r.p).toLowerCase()};
});

function links() {
  const where = $('where').value, url = (SHOPS[where] || ENGINES[where])[1];
  // only the artist and the title, without dashes between words
  for (const {r, a} of rows)
    a.href = url + encodeURIComponent((r.a + ' ' + r.t).replace(/(^|\\s)[-\u2013\u2014]+(?=\\s|$)/g, ' ').replace(/\\s+/g, ' ').trim());
  store.set('form', {where});
}
function show() {
  const text = $('filter').value.trim().toLowerCase(), limit = +$('below').value;
  let n = 0;
  for (const {r, tr, box, text: own} of rows) {
    tr.className = box.checked ? 'done' : '';
    tr.hidden = !(r.k < limit && own.includes(text) && !(box.checked && $('hide').checked));
    n += !tr.hidden;
  }
  $('shown').textContent = n ? DATA.text.shown.replace('%n', n).replace('%t', rows.length) : DATA.text.nothing;
}
$('form').oninput = () => { links(); show(); };
$('form').onsubmit = e => e.preventDefault();
links(); show();
</script>
</body>
</html>
'''
