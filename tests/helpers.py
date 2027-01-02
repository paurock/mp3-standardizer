# -*- coding: utf-8 -*-
"""Sample files for tests: MP3 files and a minimal Mixxx database."""
import gc
import hashlib
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from mp3standardizer.core import standardize as sd  # noqa: E402
from tests.test_mixxx_integration import _make_minimal_db  # noqa: E402


def mpeg_audio(seed, kbps, seconds):
    """Valid MPEG-1 Layer III frames (44.1 kHz) with the given bitrate and length."""
    index = {128: 9, 192: 11, 256: 13, 320: 14}[kbps]
    body = hashlib.sha256(str(seed).encode()).digest().replace(b'\xff', b'\x00')
    frame = bytes((0xFF, 0xFB, index << 4, 0)) + body * 40
    return frame[:144000 * kbps // 44100] * round(seconds * 44100 / 1152)


def make_mp3(path, artist, title, seed, kbps=None, seconds=10):
    """Write a small MP3: an ID3v2.3 tag and fake audio that depends on `seed`."""
    frames = b''.join(sd.make_text(fid, text) for fid, text in
                      (('TIT2', title), ('TPE1', artist), ('TALB', 'Album'), ('TCON', 'Pop')))
    audio = b'\xff\xfb\x90\x00' + hashlib.sha256(str(seed).encode()).digest() * 40
    if kbps:
        audio = mpeg_audio(seed, kbps, seconds)
    with open(path, 'wb') as f:
        f.write(b'ID3\x03\x00\x00' + sd.make_syncsafe(len(frames)) + frames + audio)


def audio_md5(path):
    return hashlib.md5(sd.read_mp3_info(path)['audio']).hexdigest()


def make_library(path, root, tracks):
    """tracks: {file name: {'cues': [(type, hotcue)], 'bpm': float, 'playlist': bool}}."""
    con = _make_minimal_db(path)
    con.execute('CREATE TABLE directories (directory TEXT)')
    con.execute('INSERT INTO directories VALUES (?)', (root,))
    for column in ('bpm_lock', 'coverart_digest'):
        con.execute(f'ALTER TABLE library ADD COLUMN {column}')
    for number, (name, data) in enumerate(tracks.items(), 1):
        con.execute('INSERT INTO track_locations VALUES (?, ?, ?, ?, 1, 0, 0)',
                    (number, f'{root}/{name}', name, root))
        con.execute('INSERT INTO library (id, location, artist, title, bpm) VALUES (?, ?, ?, ?, ?)',
                    (number, number, 'x', name, data.get('bpm')))
        for kind, hotcue in data.get('cues', ()):
            con.execute('INSERT INTO cues (track_id, type, hotcue, position) VALUES (?, ?, ?, 100)',
                        (number, kind, hotcue))
        if data.get('playlist'):
            con.execute("INSERT OR IGNORE INTO Playlists (id, name) VALUES (1, 'Set')")
            con.execute('INSERT INTO PlaylistTracks (playlist_id, track_id, position) VALUES (1, ?, 0)',
                        (number,))
    con.commit()
    con.close()


def free_windows_in_this_thread(test):
    """Tk objects must be freed in the thread that made them, and the tests have worker threads.

    So nothing is collected during the test, and everything right after it.
    """
    gc.collect()
    gc.disable()
    test.addCleanup(gc.enable)
    test.addCleanup(gc.collect)
