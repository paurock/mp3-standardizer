# -*- coding: utf-8 -*-
"""MP3 Quality Checker: measuring the bitrate, the list and the web page."""
import json
import os
import re
import struct
import subprocess
import sys
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ['MP3STANDARDIZER_LANG'] = 'en'

from mp3standardizer.core import product, quality  # noqa: E402
from tests import test_heal  # noqa: E402
from tests.helpers import free_windows_in_this_thread, make_mp3, mpeg_audio  # noqa: E402


class QualityTests(test_heal.LibraryCase):
    """one.mp3: 128 kbit/s, two.mp3: 320, three.mp3: 192."""

    def setUp(self):
        super().setUp()
        for name, kbps in (('one', 128), ('two', 320), ('three', 192)):
            make_mp3(os.path.join(self.music, name + '.mp3'), 'Artist', 'Song ' + name, name, kbps=kbps)

    def write(self, name, data):
        path = os.path.join(self.music, name)
        with open(path, 'wb') as f:
            f.write(data)
        return path

    def test_constant_bitrate(self):
        for name, kbps in (('one', 128), ('two', 320), ('three', 192)):
            info = quality.probe(os.path.join(self.music, name + '.mp3'))
            self.assertEqual((info['bitrate'], info['vbr'], info['title']), (kbps, False, 'Song ' + name))
            self.assertAlmostEqual(info['duration'], 10, delta=0.3)

    def test_variable_bitrate(self):
        sound = mpeg_audio(1, 128, 5) + mpeg_audio(2, 320, 5)
        without_header = quality.probe(self.write('a.mp3', mpeg_audio(1, 128, 0.5) + sound))
        frames = round(5 * 44100 / 1152) * 2
        frame = bytearray(mpeg_audio(3, 128, 0.03))
        for mark, variable in ((b'Xing', True), (b'Info', False)):
            frame[36:48] = mark + struct.pack('>II', 1, frames)
            body = bytes(frame) + (sound if variable else mpeg_audio(1, 192, 10))
            info = quality.probe(self.write('b.mp3', body))
            self.assertEqual(info['vbr'], variable)
            self.assertAlmostEqual(info['bitrate'], 224 if variable else 192, delta=3)
            self.assertAlmostEqual(info['duration'], 10, delta=0.1)
        self.assertTrue(without_header['vbr'])
        self.assertAlmostEqual(without_header['bitrate'], 220, delta=6)

    def test_variable_bitrate_is_compared_by_quality(self):
        for average, limits in ((250, []), (242, []), (230, [320]), (195, [320, 256]), (150, [320, 256, 192]),
                                (90, [320, 256, 192, 128])):
            same = quality.constant_equivalent(average, True)
            self.assertEqual([n for n in quality.LIMITS if same < n], limits, average)
        for kbps in quality.LIMITS:
            self.assertEqual([n for n in quality.LIMITS if quality.constant_equivalent(kbps * 0.99, False) < n],
                             [n for n in quality.LIMITS if n > kbps])
        # a quiet track made with LAME -V0: the average is low, the quality is the best
        frame = bytearray(mpeg_audio(3, 128, 0.03))
        for level, mode, listed in ((97, 4, 0), (78, 4, 1), (97, 2, 1)):     # -V0, -V2, average bitrate mode
            header = b'Xing' + struct.pack('>III', 15, round(10 * 44100 / 1152), 0) + bytes(100)
            header += struct.pack('>I', level) + b'LAME3.100' + bytes([mode])
            frame[36:36 + len(header)] = header
            folder = os.path.join(self.dir, f'vbr{level}{mode}')
            os.mkdir(folder)
            with open(os.path.join(folder, 'a.mp3'), 'wb') as f:
                f.write(bytes(frame) + mpeg_audio(1, 192, 5) + mpeg_audio(2, 256, 5))
            self.assertEqual(len(quality.scan([folder])['tracks']), listed, (level, mode))

    def test_library_and_folder(self):
        before = self.dump()
        self.sql("UPDATE library SET artist='DJ', title='From Mixxx' WHERE id=1")
        self.sql('UPDATE library SET mixxx_deleted=1 WHERE id=3')
        os.remove(os.path.join(self.music, 'two.mp3'))
        result = quality.scan()
        self.assertEqual([(t['bitrate'], t['artist'], t['title']) for t in result['tracks']],
                         [(128, 'DJ', 'From Mixxx')])
        self.assertEqual((result['checked'], result['missing']), (1, 1))
        self.write('10. Some Artist - Some Title.mp3', mpeg_audio(1, 256, 5))
        self.write('broken.mp3', b'no sound')
        result = quality.scan([self.root])
        self.assertEqual([(t['bitrate'], t['artist'], t['title']) for t in result['tracks']],
                         [(128, 'Artist', 'Song one'), (192, 'Artist', 'Song three'), (256, 'Some Artist', 'Some Title')])
        self.assertEqual(len(result['errors']), 1)
        self.assertEqual(len(quality.scan([self.root], 192)['tracks']), 1)
        self.assertTrue(quality.scan([self.root], should_stop=lambda: True)['stopped'])
        self.sql("UPDATE library SET artist='x', title='one.mp3' WHERE id=1")
        self.sql('UPDATE library SET mixxx_deleted=0 WHERE id=3')
        self.assertEqual(self.dump(), before)

    def test_web_page(self):
        make_mp3(os.path.join(self.music, 'one.mp3'), '</script><b>', 'A & "B"', 1, kbps=128)
        page = quality.web_page(quality.scan([self.music]))
        self.assertNotIn('{{', page)
        self.assertEqual(page.count('</script>'), 1)
        data = json.loads(re.search(r'const DATA = (.*);\n', page).group(1))
        self.assertEqual(data['rows'][0]['a'], '</script><b>')
        self.assertEqual([r['q'] for r in data['rows']], ['128', '192'])

    def test_json(self):
        path = os.path.join(self.dir, 'list.json')
        quality.save_json(quality.scan([self.music], 192), path)
        with open(path, encoding='utf-8') as f:
            self.assertEqual(json.load(f), [{'artist': 'Artist', 'title': 'Song one', 'duration': '0:10', 'file': 'one.mp3',
                                             'path': os.path.join(self.music, 'one.mp3')}])

    def test_command_line(self):
        page = os.path.join(self.dir, 'list.html')
        out = subprocess.run([sys.executable, '-m', 'mp3standardizer.quality', 'scan', self.root, '--json',
                              '--html', page], cwd=ROOT, capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(len(json.loads(out.stdout)['tracks']), 2)
        self.assertTrue(os.path.isfile(page))

    def test_window(self):
        free_windows_in_this_thread(self)
        try:
            import tkinter as tk
            tk.Tk().destroy()
        except Exception as ex:
            self.skipTest(f'no display: {ex}')
        from mp3standardizer.ui import quality_app
        self.addCleanup(product.activate, product.STANDARDIZER)
        page, saved = os.path.join(self.dir, 'list.html'), os.path.join(self.dir, 'list.json')
        real, seen = tk.Tk, []

        def make_root():
            root = real()
            deadline = time.time() + 20

            def step():
                panel = root._quality_panel
                if time.time() > deadline:
                    root.destroy()
                elif not seen:
                    seen.append('started')
                    panel.scan_button.invoke()
                    root.after(50, step)
                elif panel.busy:
                    root.after(50, step)
                elif len(seen) == 1:
                    seen.append(len(panel.table.get_children()))
                    panel.export_button.invoke()
                    panel.json_button.invoke()
                    panel.selector.on_change()      # the list stays after the language is changed
                else:
                    seen.append(len(panel.table.get_children()))
                    root.destroy()
            root.after(300, step)
            return root
        with mock.patch.object(tk, 'Tk', make_root), \
                mock.patch.object(quality_app.filedialog, 'asksaveasfilename', side_effect=[page, saved]), \
                mock.patch.object(quality_app.messagebox, 'showinfo'), \
                mock.patch.object(quality_app.messagebox, 'askyesno', return_value=False):
            quality_app.run_gui()
        self.assertEqual(seen, ['started', 2, 2])
        self.assertTrue(os.path.isfile(saved))
        self.assertTrue(os.path.isfile(page))


if __name__ == '__main__':
    unittest.main()
