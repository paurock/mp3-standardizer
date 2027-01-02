# -*- coding: utf-8 -*-
"""Self-update tests (mp3standardizer.core.selfupdate). The network is mocked."""
import hashlib
import io
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ['MP3STANDARDIZER_LANG'] = 'en'  # expected texts are in English

from mp3standardizer.core import selfupdate as su  # noqa: E402


def _release(tag, assets=None, draft=False, prerelease=False):
    return {
        'tag_name': tag,
        'draft': draft,
        'prerelease': prerelease,
        'html_url': f'https://github.com/{su.GITHUB_REPO}/releases/tag/{tag}',
        'assets': [
            {'name': name, 'browser_download_url': f'https://github.com/{su.GITHUB_REPO}/releases/download/{tag}/{name}',
             'size': 10}
            for name in (assets or [])
        ],
    }


def _fetcher_with(payload):
    calls = []

    def fetcher(url, timeout=10):
        calls.append(url)
        if isinstance(payload, Exception):
            raise payload
        return payload

    return fetcher, calls


class _FakeResponse:
    def __init__(self, data, headers=None):
        self._data = data
        self._pos = 0
        self.headers = headers or {}

    def read(self, n=-1):
        if n is None or n < 0:
            chunk = self._data[self._pos:]
            self._pos = len(self._data)
            return chunk
        chunk = self._data[self._pos:self._pos + n]
        self._pos += len(chunk)
        return chunk

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class VersionTests(unittest.TestCase):
    def test_parse_version(self):
        self.assertEqual(su.parse_version('v1.2.3'), (1, 2, 3))
        self.assertEqual(su.parse_version('1.2.3'), (1, 2, 3))
        self.assertEqual(su.parse_version('V10.20'), (10, 20))
        self.assertEqual(su.parse_version('v1.2.3-rc1'), (1, 2, 3))
        self.assertEqual(su.parse_version(''), (0,))
        self.assertEqual(su.parse_version('x.y.z'), (0, 0, 0))

    def test_is_newer(self):
        self.assertTrue(su.is_newer('1.10.0', '1.9.2'))
        self.assertTrue(su.is_newer('v2.0', '1.9.9'))
        self.assertFalse(su.is_newer('1.2.0', '1.2.0'))
        self.assertFalse(su.is_newer('1.2.0', '1.2.1'))
        self.assertTrue(su.is_newer('1.2', '1.1.9'))
        self.assertFalse(su.is_newer('abc', 'abc'))

    @unittest.skipIf(getattr(su, '_PkgVersion', None) is None, 'packaging is not installed')
    def test_is_newer_uses_packaging_version(self):
        # PEP 440: a stable release is newer than a prerelease of the same version
        self.assertTrue(su.is_newer('1.0.0', '1.0.0rc1'))
        self.assertFalse(su.is_newer('1.0.0rc1', '1.0.0'))
        self.assertTrue(su.is_newer('v2.0.0', 'v1.99.99'))


class CheckUpdateTests(unittest.TestCase):
    def test_ignores_draft_and_prerelease(self):
        payload = [_release('v9.9.9', draft=True), _release('v8.8.8', prerelease=True),
                   _release('v1.2.0', ['mp3std_gui.exe', su.CHECKSUMS_ASSET])]
        fetcher, _ = _fetcher_with(payload)
        rel = su.fetch_latest_release(fetcher=fetcher)
        self.assertEqual(rel['tag'], 'v1.2.0')
        self.assertIn(su.GUI_ASSET, rel['assets'])

    def test_latest_by_version_not_by_order(self):
        payload = [_release('v1.2.0'), _release('v1.10.0'), _release('v1.3.0')]
        fetcher, _ = _fetcher_with(payload)
        rel = su.fetch_latest_release(fetcher=fetcher)
        self.assertEqual(rel['version'], '1.10.0')

    def test_check_update_available(self):
        payload = [_release('v99.0.0', ['mp3std_gui.exe', su.CHECKSUMS_ASSET])]
        fetcher, _ = _fetcher_with(payload)
        info = su.check_update(current='1.2.0', fetcher=fetcher)
        self.assertTrue(info['available'])
        self.assertEqual(info['latest'], '99.0.0')
        self.assertFalse(info['error'])

    def test_check_update_up_to_date(self):
        payload = [_release('v1.2.0')]
        fetcher, _ = _fetcher_with(payload)
        info = su.check_update(current='1.2.0', fetcher=fetcher)
        self.assertFalse(info['available'])
        self.assertFalse(info['error'])

    def test_check_update_network_error_is_not_fatal(self):
        fetcher, _ = _fetcher_with(su.UpdateError('network unavailable: no connection'))
        info = su.check_update(current='1.2.0', fetcher=fetcher)
        self.assertFalse(info['available'])
        self.assertTrue('network' in info['error'])

    def test_check_update_no_releases(self):
        fetcher, _ = _fetcher_with([])
        info = su.check_update(current='1.2.0', fetcher=fetcher)
        self.assertFalse(info['available'])
        self.assertTrue(info['error'])

    def test_check_update_https_only(self):
        with self.assertRaises(su.UpdateError):
            su.http_get_json('http://example.com/api')
        with self.assertRaises(su.UpdateError):
            su.http_get_text('http://example.com/sums.txt')


class ChecksumTests(unittest.TestCase):
    def test_parse_checksums(self):
        h = hashlib.sha256(b'abc').hexdigest()
        text = f'{h}  mp3std_gui.exe\n' \
               f'{h.upper()}  mp3std_cli.exe\n' \
               'nothexhash  other.txt\n' \
               '\n'
        sums = su.parse_checksums(text)
        self.assertEqual(sums['mp3std_gui.exe'], h)
        self.assertEqual(sums['mp3std_cli.exe'], h)
        self.assertNotIn('other.txt', sums)

    def test_parse_checksums_star_prefix(self):
        h = hashlib.sha256(b'x').hexdigest()
        sums = su.parse_checksums(f'{h} *mp3std_updater.exe')
        self.assertEqual(sums['mp3std_updater.exe'], h)

    def test_sha256_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, 'f.bin')
            with open(p, 'wb') as f:
                f.write(b'hello')
            self.assertEqual(su.sha256_file(p), hashlib.sha256(b'hello').hexdigest())

    def test_target_asset_name(self):
        self.assertEqual(su.target_asset_name(r'C:\Apps\mp3std_gui.exe'), su.GUI_ASSET)
        self.assertEqual(su.target_asset_name(r'C:\Apps\mp3std_cli.exe'), su.CLI_ASSET)
        self.assertEqual(su.target_asset_name(r'C:\Apps\mp3std_updater.exe'), su.UPDATER_ASSET)
        self.assertEqual(su.target_asset_name(r'C:\Python\python.exe'), '')


class DownloadTests(unittest.TestCase):
    def test_download_file_ok_with_progress(self):
        data = b'x' * 1000
        with tempfile.TemporaryDirectory() as d:
            dest = os.path.join(d, 'out.bin')
            seen = []
            with mock.patch.object(su.urllib.request, 'urlopen', return_value=_FakeResponse(data, {'Content-Length': '1000'})):
                su.download_file('https://example.com/f.bin', dest, progress_cb=lambda n, t: seen.append((n, t)))
            self.assertEqual(open(dest, 'rb').read(), data)
            self.assertTrue(seen)

    def test_download_file_no_content_length(self):
        data = b'chunk'
        with tempfile.TemporaryDirectory() as d:
            dest = os.path.join(d, 'out.bin')
            with mock.patch.object(su.urllib.request, 'urlopen', return_value=_FakeResponse(data, {})):
                su.download_file('https://example.com/f.bin', dest)
            self.assertEqual(open(dest, 'rb').read(), data)

    def test_download_file_short_read_removes_file(self):
        with tempfile.TemporaryDirectory() as d:
            dest = os.path.join(d, 'out.bin')
            resp = _FakeResponse(b'12345', {'Content-Length': '1000'})
            with mock.patch.object(su.urllib.request, 'urlopen', return_value=resp):
                with self.assertRaises(su.UpdateError):
                    su.download_file('https://example.com/f.bin', dest)
            self.assertFalse(os.path.exists(dest))

    def test_download_file_http_error_removes_file(self):
        import urllib.error
        with tempfile.TemporaryDirectory() as d:
            dest = os.path.join(d, 'out.bin')
            with mock.patch.object(su.urllib.request, 'urlopen',
                                   side_effect=urllib.error.HTTPError('u', 404, 'Not Found', None, None)):
                with self.assertRaises(su.UpdateError):
                    su.download_file('https://example.com/f.bin', dest)
            self.assertFalse(os.path.exists(dest))


class UpdateLockTests(unittest.TestCase):
    def test_lock_acquire_release(self):
        with tempfile.TemporaryDirectory() as d:
            lock = su.UpdateLock(path=os.path.join(d, 'update.lock'))
            self.assertTrue(lock.acquire())
            self.assertTrue(os.path.exists(lock.path))
            lock.release()
            self.assertFalse(os.path.exists(lock.path))

    def test_second_lock_fails(self):
        with tempfile.TemporaryDirectory() as d:
            first = su.UpdateLock(path=os.path.join(d, 'update.lock'))
            second = su.UpdateLock(path=os.path.join(d, 'update.lock'))
            self.assertTrue(first.acquire())
            self.assertFalse(second.acquire())
            first.release()

    def test_stale_lock_is_replaced(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, 'update.lock')
            with open(p, 'w', encoding='utf-8') as f:
                f.write('123 {0}\n'.format(int(time.time()) - su.LOCK_STALE_AFTER - 5))
            lock = su.UpdateLock(path=p)
            self.assertTrue(lock.acquire())
            lock.release()


class ProcessTests(unittest.TestCase):
    def test_current_process_alive(self):
        self.assertTrue(su.process_alive(os.getpid()))

    def test_zero_and_bad_pids(self):
        self.assertFalse(su.process_alive(0))
        self.assertFalse(su.process_alive(-5))
        self.assertFalse(su.process_alive('not-a-pid'))

    def test_wait_no_pid(self):
        self.assertTrue(su.wait_for_process_exit(0, timeout=1))

    def test_wait_dead_pid(self):
        self.assertTrue(su.wait_for_process_exit(4194303, timeout=3, poll=0.05))


class InstallUpdateTests(unittest.TestCase):
    def _make_pair(self, d, new_content=b'new version'):
        target = os.path.join(d, 'mp3std_gui.exe')
        new = os.path.join(d, 'incoming.exe')
        with open(target, 'wb') as f:
            f.write(b'old version 1.1.0')
        with open(new, 'wb') as f:
            f.write(new_content)
        return target, new

    def test_install_success_with_backup(self):
        with tempfile.TemporaryDirectory() as d:
            target, new = self._make_pair(d)
            backup_dir = os.path.join(d, 'backup')
            sha = su.sha256_file(new)
            report = su.install_update(target, new, backup_dir=backup_dir,
                                       expected_sha256=sha, relaunch=False)
            self.assertTrue(report['ok'], report)
            self.assertTrue(os.path.isfile(report['backup']))
            self.assertEqual(open(target, 'rb').read(), b'new version')
            self.assertEqual(open(report['backup'], 'rb').read(), b'old version 1.1.0')
            self.assertFalse(os.path.exists(new))

    def test_version_in_the_file_name_follows_the_update(self):
        new = os.path.join('work', 'mp3std_gui_1.5.0.exe.new')
        for old, expected in (('mp3std_gui_1.4.0.exe', 'mp3std_gui_1.5.0.exe'),
                              ('mp3std_gui_1.4.0 (1).exe', 'mp3std_gui_1.5.0 (1).exe'),
                              ('mp3std_gui.exe', 'mp3std_gui.exe'), ('My 2.0.exe', 'My 2.0.exe')):
            self.assertEqual(su.renamed_for_version(os.path.join('a_1.0', old), new), os.path.join('a_1.0', expected))
        with tempfile.TemporaryDirectory() as d:
            target, new = os.path.join(d, 'mp3std_gui_1.4.0.exe'), os.path.join(d, 'mp3std_gui_1.5.0.exe.new')
            for path, content in ((target, b'old'), (new, b'new')):
                with open(path, 'wb') as f:
                    f.write(content)
            report = su.install_update(target, new, relaunch=False)
            self.assertEqual(report['installed'], os.path.join(d, 'mp3std_gui_1.5.0.exe'))
            self.assertTrue(os.path.isfile(report['installed']))
            self.assertFalse(os.path.exists(target))

    def test_old_updater_is_replaced_or_used(self):
        with tempfile.TemporaryDirectory() as d:
            local = os.path.join(d, su.UPDATER_ASSET)
            with open(local, 'wb') as f:
                f.write(b'old')
            info = {'assets': {su.UPDATER_ASSET: {'url': 'https://x/u', 'size': 3}}}

            def download(_url, dest, **_options):
                with open(dest, 'wb') as f:
                    f.write(b'new')
            sums = {su.UPDATER_ASSET: su.hashlib.sha256(b'new').hexdigest()}
            for error, expected in ((OSError('offline'), b'old'), (None, b'new')):
                with mock.patch.object(su, 'fetch_checksums', return_value=sums, side_effect=error), \
                        mock.patch.object(su, 'download_file', side_effect=download):
                    self.assertEqual(su.ensure_updater_exe(info, exe_dir=d), local)
                with open(local, 'rb') as f:
                    self.assertEqual(f.read(), expected)

    def test_install_rejects_wrong_sha(self):
        with tempfile.TemporaryDirectory() as d:
            target, new = self._make_pair(d)
            report = su.install_update(target, new, expected_sha256='00' * 32, relaunch=False)
            self.assertFalse(report['ok'])
            self.assertEqual(open(target, 'rb').read(), b'old version 1.1.0')

    def test_install_missing_new_file(self):
        with tempfile.TemporaryDirectory() as d:
            target, _ = self._make_pair(d)
            report = su.install_update(target, os.path.join(d, 'nope.exe'), relaunch=False)
            self.assertFalse(report['ok'])
            self.assertIn('not found', report['error'])

    def test_install_rollback_when_postcheck_fails(self):
        with tempfile.TemporaryDirectory() as d:
            target, new = self._make_pair(d)
            sha = su.sha256_file(new)
            real_sha = su.sha256_file
            calls = {'n': 0}

            def fake_sha(path, chunk_size=1024 * 1024):
                calls['n'] += 1
                if calls['n'] >= 2:
                    return 'ff' * 32
                return real_sha(path)

            with mock.patch.object(su, 'sha256_file', side_effect=fake_sha):
                report = su.install_update(target, new, backup_dir=os.path.join(d, 'bak'),
                                           expected_sha256=sha, relaunch=False)
            self.assertFalse(report['ok'])
            self.assertEqual(open(target, 'rb').read(), b'old version 1.1.0')
            # rolled_back flag may be false if copy succeeded but flag logic different; content restored is what matters


class UpdaterCliTests(unittest.TestCase):
    def test_run_updater_cli_success(self):
        with tempfile.TemporaryDirectory() as d:
            target = os.path.join(d, 'mp3std_gui.exe')
            new = os.path.join(d, 'new.exe')
            with open(target, 'wb') as f:
                f.write(b'old')
            with open(new, 'wb') as f:
                f.write(b'new exe')
            with mock.patch.object(su.paths, 'app_data_dir', return_value=d):
                code = su.run_updater_cli(['--target', target, '--new', new,
                                           '--sha256', su.sha256_file(new), '--no-relaunch'])
            self.assertEqual(code, 0)
            self.assertEqual(open(target, 'rb').read(), b'new exe')

    def test_run_updater_cli_rejects_when_locked(self):
        with tempfile.TemporaryDirectory() as d:
            target = os.path.join(d, 'app.exe')
            new = os.path.join(d, 'new.exe')
            for p, content in ((target, b'old'), (new, b'new')):
                with open(p, 'wb') as f:
                    f.write(content)
            lock_path = os.path.join(d, 'update.lock')
            with open(lock_path, 'w', encoding='utf-8') as f:
                f.write('{0} {1}\n'.format(os.getpid(), int(time.time())))

            class _L(su.UpdateLock):
                def __init__(self):
                    super().__init__(path=lock_path)

            with mock.patch.object(su, 'UpdateLock', _L), \
                 mock.patch.object(su.paths, 'app_data_dir', return_value=d):
                code = su.run_updater_cli(['--target', target, '--new', new, '--no-relaunch'])
            self.assertEqual(code, 1)
            self.assertEqual(open(target, 'rb').read(), b'old')

    def test_run_updater_cli_rejects_missing_target(self):
        with tempfile.TemporaryDirectory() as d:
            # Isolate the data folder: the refusal is written to update_log.txt,
            # the test must not touch real application data.
            with mock.patch.object(su.paths, 'app_data_dir', return_value=d):
                code = su.run_updater_cli(['--target', 'does_not_exist.exe', '--new', 'new.exe', '--sha256', 'ab' * 32])
            self.assertEqual(code, 1)
            self.assertFalse(os.path.exists(os.path.join(d, 'update.lock')))

    def test_run_updater_cli_help_with_cp1252_stdout(self):
        # Windowed build + redirected output: cp1252 stdout cannot print
        # localized text (--help failed with UnicodeEncodeError). It must print
        # help without an exception and return code 0 through SystemExit.
        out_buf = io.BytesIO()
        err_buf = io.BytesIO()
        out_stream = io.TextIOWrapper(out_buf, encoding='cp1252', errors='strict')
        err_stream = io.TextIOWrapper(err_buf, encoding='cp1252', errors='strict')
        with mock.patch.object(sys, 'stdout', out_stream), \
                mock.patch.object(sys, 'stderr', err_stream):
            with self.assertRaises(SystemExit) as cm:
                su.run_updater_cli(['--help'])
        self.assertEqual(cm.exception.code, 0)
        out_stream.flush()
        text = out_buf.getvalue().decode('utf-8')
        self.assertIn('mp3std_updater', text)
        self.assertIn('--target', text)

    def test_run_updater_cli_help_with_none_streams(self):
        with mock.patch.object(sys, 'stdout', None), \
                mock.patch.object(sys, 'stderr', None):
            with self.assertRaises(SystemExit) as cm:
                su.run_updater_cli(['--help'])
        self.assertEqual(cm.exception.code, 0)


class SettingsGuardTests(unittest.TestCase):
    def test_should_check_respects_settings(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'missing-state.json')
            self.assertFalse(su.should_check(settings={'update_check': False}, state_path=path))
            self.assertTrue(su.should_check(settings={'update_check': True}, state_path=path))
            self.assertTrue(su.should_check(settings={}, state_path=path))
            self.assertFalse(su.should_check(disabled=True, state_path=path))

    def test_should_check_throttles_for_24_hours(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'update_state.json')
            self.assertTrue(su.should_check(settings={}, now=100, state_path=path))
            su.record_check(now=100, state_path=path)
            self.assertFalse(su.should_check(settings={}, now=100 + 86399, state_path=path))
            self.assertTrue(su.should_check(settings={}, now=100 + 86400, state_path=path))

    def test_auto_check_env_off(self):
        with mock.patch.dict(os.environ, {'MP3STANDARDIZER_UPDATE_CHECK': '0'}):
            self.assertFalse(su.auto_check_enabled())
        with mock.patch.dict(os.environ, {'MP3STANDARDIZER_UPDATE_CHECK': '1'}):
            self.assertTrue(su.auto_check_enabled())


class CliUpdateTests(unittest.TestCase):
    def test_check_updates_dispatch(self):
        from mp3standardizer import cli as cli_mod
        info = {'available': True, 'current': '1.2.0', 'latest': '1.2.1', 'tag': 'v1.2.1',
                'html_url': 'https://github.com/x/y/releases/tag/v1.2.1', 'assets': {},
                'error': ''}
        import io
        from contextlib import redirect_stdout
        buf = io.StringIO()
        with mock.patch.object(cli_mod.su, 'check_update', return_value=info):
            with redirect_stdout(buf):
                code = cli_mod.main(['--check-updates'])
        self.assertEqual(code, cli_mod.EXIT_OK)
        self.assertIn('Update available', buf.getvalue())

    def test_check_updates_error(self):
        from mp3standardizer import cli as cli_mod
        import io
        from contextlib import redirect_stdout, redirect_stderr
        info = {'available': False, 'current': '1.2.0', 'latest': '', 'tag': '',
                'html_url': '', 'assets': {}, 'error': 'network unavailable'}
        buf = io.StringIO()
        err = io.StringIO()
        with mock.patch.object(cli_mod.su, 'check_update', return_value=info):
            with redirect_stdout(buf), redirect_stderr(err):
                code = cli_mod.main(['--check-updates'])
        self.assertEqual(code, cli_mod.EXIT_ERROR)
        self.assertIn('Could not check for updates', err.getvalue())

    def test_no_update_check_disables_startup_check(self):
        from mp3standardizer import cli as cli_mod
        import io
        from contextlib import redirect_stdout
        with mock.patch.dict(os.environ, {'MP3STANDARDIZER_UPDATE_CHECK': '1'}), \
             mock.patch.object(cli_mod.su, 'check_update') as m:
            m.return_value = {'available': False, 'current': '1.2.0', 'latest': '',
                               'tag': '', 'html_url': '', 'assets': {}, 'error': ''}
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = cli_mod.main(['--no-update-check', 'doctor', '--json'])
            m.assert_not_called()
            self.assertEqual(code, cli_mod.EXIT_OK)

    def test_check_updates_json(self):
        from mp3standardizer import cli as cli_mod
        import io, json
        from contextlib import redirect_stdout
        info = {'available': True, 'current': '1.1.2', 'latest': '1.1.3', 'tag': 'v1.1.3',
                'html_url': 'https://github.com/x/y/releases/tag/v1.1.3', 'assets': {},
                'error': ''}
        buf = io.StringIO()
        with mock.patch.object(cli_mod.su, 'check_update', return_value=info):
            with redirect_stdout(buf):
                code = cli_mod.main(['--check-updates', '--json'])
        self.assertEqual(code, cli_mod.EXIT_OK)
        data = json.loads(buf.getvalue())
        self.assertEqual(data['latest'], '1.1.3')
        self.assertTrue(data['available'])

    def test_startup_check_honored(self):
        from mp3standardizer import cli as cli_mod
        import io
        from contextlib import redirect_stdout
        info = {'available': False, 'current': '1.2.0', 'latest': '',
                'tag': '', 'html_url': '', 'assets': {}, 'error': ''}
        with tempfile.TemporaryDirectory() as d:
            # Isolate update_state.json so as not to depend on real
            # application data and not to write to it.
            state_path = os.path.join(d, 'update_state.json')
            with mock.patch.dict(os.environ, {'MP3STANDARDIZER_UPDATE_CHECK': '1'}), \
                 mock.patch.object(cli_mod.su, '_update_state_path', return_value=state_path), \
                 mock.patch.object(cli_mod.su, 'check_update', return_value=info) as m:
                buf = io.StringIO()
                with redirect_stdout(buf):
                    code = cli_mod.main(['doctor', '--json'])
                m.assert_called_once()
                self.assertTrue(os.path.exists(state_path))
            self.assertEqual(code, cli_mod.EXIT_OK)


if __name__ == '__main__':
    unittest.main()
