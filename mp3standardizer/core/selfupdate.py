# -*- coding: utf-8 -*-
"""Application self-update from GitHub Releases.

Core module: standard library only, no Tkinter. Used by the CLI
(``--check-updates``), by the windows (``ui/update_dialog.py``) and by the separate
updater EXE (see ``run_updater_cli``). The full and the standalone programs
are published as separate releases; core/product.py says which release tags
and EXE names belong to the running program.

What it does:
  * ``check_update``    - latest stable GitHub release (drafts and prereleases
    are ignored), version comparison;
  * ``prepare_update``  - downloads the release EXE to a temporary file and checks
    its SHA-256 against the ``SHA256SUMS.txt`` asset (a missing or different
    checksum forbids the installation);
  * ``UpdateLock``      - prevents several updates from running at once;
  * ``install_update``  - replaces the EXE, backs up the old version, rolls back on failure;
  * ``run_updater_cli`` - logic of the separate updater EXE: wait for the main
    process to exit, replace the EXE, start the new version.

Security: HTTPS only, the official GitHub repository only, and only our own EXE
is taken from a release after its checksum is verified; no arbitrary code is
downloaded from GitHub or executed. Without an internet connection the
application works normally: all network errors become ``UpdateError`` and do
not interrupt startup.
"""
import argparse
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

from ..i18n import tr
from . import paths, product

try:  # PEP 440 version comparison; numeric tuples are the fallback
    from packaging.version import Version as _PkgVersion
except Exception:  # packaging is not installed (running from source without dependencies)
    _PkgVersion = None

# Repository and addresses (HTTPS only).
GITHUB_REPO = 'paurock/mp3-standardizer'
API_RELEASES_URL = f'https://api.github.com/repos/{GITHUB_REPO}/releases'
RELEASES_PAGE_URL = f'https://github.com/{GITHUB_REPO}/releases'

# Name of the checksum asset in every release.
CHECKSUMS_ASSET = 'SHA256SUMS.txt'

# EXE files of the full program (the standalone renamer has its own, see core/product.py).
GUI_ASSET = product.STANDARDIZER.gui_asset
CLI_ASSET = product.STANDARDIZER.cli_asset
UPDATER_ASSET = product.STANDARDIZER.updater_asset

# Timeouts (s): the short startup check must not delay the work.
STARTUP_TIMEOUT = 5      # background check at application startup
CHECK_TIMEOUT = 15        # explicit check (--check-updates)
DOWNLOAD_TIMEOUT = 120    # EXE download (onefile, ~15 MB)

MAX_JSON_BYTES = 4 * 1024 * 1024

# Age after which the file lock is considered stale.
LOCK_STALE_AFTER = 10 * 60
UPDATE_CHECK_INTERVAL = 24 * 60 * 60


class UpdateError(Exception):
    """Update check/download/install error. Must not interrupt the work."""


# --------------------------------------------------------------------------- versions


def parse_version(text):
    """'v1.2.3' / '1.2.3' -> (1, 2, 3). Non-numeric parts count as zero.

    Suffixes after '-' or '+' (prereleases, builds) are dropped: prereleases
    are ignored when choosing a release, and stable tags have no suffixes.
    """
    s = str(text or '').strip()
    if s[:1].lower() == 'v':
        s = s[1:]
    s = re.split(r'[-+]', s, maxsplit=1)[0]
    parts = []
    for piece in s.split('.'):
        m = re.match(r'\d+', piece.strip())
        parts.append(int(m.group(0)) if m else 0)
    if not parts:
        return (0,)
    return tuple(parts)


def is_newer(remote, local):
    """True if the remote version is strictly newer than the local one.

    ``packaging.version.Version`` is used first (PEP 440: ``1.10.0`` > ``1.9.0``,
    correct handling of prereleases and suffixes). If ``packaging`` is unavailable
    or a string is not a valid version, numeric tuples from :func:`parse_version`
    are compared instead.
    """
    if _PkgVersion is not None:
        try:
            r = str(remote or '').strip()
            l = str(local or '').strip()
            if r[:1].lower() == 'v':
                r = r[1:]
            if l[:1].lower() == 'v':
                l = l[1:]
            return _PkgVersion(r) > _PkgVersion(l)
        except Exception:
            pass
    a, b = parse_version(remote), parse_version(local)
    n = max(len(a), len(b))
    a += (0,) * (n - len(a))
    b += (0,) * (n - len(b))
    return a > b


# --------------------------------------------------------------------------- network


def _check_https(url):
    if not str(url).lower().startswith('https://'):
        raise UpdateError(tr('only HTTPS is supported: %s') % url)


def _request_headers(extra=None):
    from .. import __version__
    headers = {
        'User-Agent': f'{product.current().data_dir_name}/{__version__}',
        'Accept': 'application/vnd.github+json',
    }
    if extra:
        headers.update(extra)
    return headers


def http_get_json(url, timeout=CHECK_TIMEOUT):
    """GET over HTTPS, JSON response. Network/server errors become UpdateError."""
    _check_https(url)
    try:
        req = urllib.request.Request(url, headers=_request_headers())
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(MAX_JSON_BYTES + 1)
        if len(raw) > MAX_JSON_BYTES:
            raise UpdateError(tr('the GitHub API response is too large'))
        return json.loads(raw.decode('utf-8'))
    except UpdateError:
        raise
    except Exception as ex:
        raise UpdateError(_short_error(ex))


def http_get_text(url, timeout=CHECK_TIMEOUT):
    """GET over HTTPS, text response (used for SHA256SUMS.txt)."""
    _check_https(url)
    try:
        req = urllib.request.Request(url, headers=_request_headers())
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(MAX_JSON_BYTES + 1)
        if len(raw) > MAX_JSON_BYTES:
            raise UpdateError(tr('the file is too large'))
        return raw.decode('utf-8', errors='replace')
    except UpdateError:
        raise
    except Exception as ex:
        raise UpdateError(_short_error(ex))


def _short_error(ex):
    msg = str(ex) or ex.__class__.__name__
    if isinstance(ex, urllib.error.HTTPError):
        msg = f'HTTP {ex.code} {ex.reason}'
    elif isinstance(ex, urllib.error.URLError):
        reason = getattr(ex, 'reason', ex)
        msg = tr('network unavailable: {reason}', reason=reason)
    return msg.strip()[:200]


# --------------------------------------------------------------------------- releases


def _normalize_release(entry):
    """GitHub API entry -> {'version', 'tag', 'html_url', 'assets': {name: {'url', 'size'}}}.

    Returns None for a release that belongs to the other program.
    """
    if not isinstance(entry, dict):
        return None
    tag = str(entry.get('tag_name') or '').strip()
    if not tag:
        return None
    assets = {}
    for a in entry.get('assets') or []:
        if not isinstance(a, dict):
            continue
        name = str(a.get('name') or '').strip()
        url = str(a.get('browser_download_url') or '').strip()
        if name and url:
            assets[name] = {'url': url, 'size': int(a.get('size') or 0)}
    version = product.current().version_from_tag(tag)
    if not version:
        return None
    return {
        'version': version,
        'tag': tag,
        'html_url': str(entry.get('html_url') or RELEASES_PAGE_URL),
        'assets': assets,
    }


def fetch_latest_release(timeout=CHECK_TIMEOUT, fetcher=None):
    """Latest stable (not draft, not prerelease) release or None.

    ``fetcher`` is a ``fetcher(url, timeout) -> list/object`` function; the real
    GitHub API is the default (tests replace it).
    """
    fetcher = fetcher or http_get_json
    data = fetcher(API_RELEASES_URL + '?per_page=30', timeout)
    if isinstance(data, dict):
        # GitHub may return an error object without a release list.
        return None
    best = None
    for entry in data or []:
        if not isinstance(entry, dict) or entry.get('draft') or entry.get('prerelease'):
            continue
        rel = _normalize_release(entry)
        if rel is None:
            continue
        if best is None or is_newer(rel['version'], best['version']):
            best = rel
    return best


def check_update(current=None, timeout=CHECK_TIMEOUT, fetcher=None):
    """Check for an update. Never raises; returns a report:

    {'available': bool, 'current': str, 'latest': str, 'tag': str,
     'html_url': str, 'assets': {name: {'url', 'size'}}, 'error': str}
    """
    from .. import __version__
    current = current or __version__
    info = {'available': False, 'current': current, 'latest': '', 'tag': '',
            'html_url': RELEASES_PAGE_URL, 'assets': {}, 'error': ''}
    try:
        rel = fetch_latest_release(timeout=timeout, fetcher=fetcher)
    except UpdateError as ex:
        info['error'] = str(ex)
        return info
    except Exception as ex:  # should not happen, but startup must not be interrupted
        info['error'] = _short_error(ex)
        return info
    if rel is None:
        info['error'] = tr('no stable releases found')
        return info
    info['latest'] = rel['version']
    info['tag'] = rel['tag']
    info['html_url'] = rel['html_url']
    info['assets'] = rel['assets']
    info['available'] = is_newer(rel['version'], current)
    return info


# --------------------------------------------------------------------------- checksums and download


def parse_checksums(text):
    """Parse SHA256SUMS.txt: 'hash  file_name' lines -> {name: hash}."""
    out = {}
    for line in str(text or '').splitlines():
        line = line.strip()
        if not line:
            continue
        parts = line.split(None, 1)
        if len(parts) != 2:
            continue
        digest = parts[0].strip().lower()
        name = parts[1].strip().lstrip('*')
        name = os.path.basename(name.replace('\\', '/'))
        if re.fullmatch(r'[0-9a-f]{64}', digest) and name:
            out[name] = digest
    return out


def sha256_file(path, chunk_size=1024 * 1024):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        while True:
            chunk = f.read(chunk_size)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def target_asset_name(executable=None):
    """Name of the release asset that matches the current executable.

    The GUI EXE updates the GUI asset, the CLI EXE the CLI asset, the updater
    the updater asset. Running from Python source returns an empty name:
    there is nothing to replace.
    """
    exe = str(executable or sys.executable).replace('\\', '/')
    base = exe.rsplit('/', 1)[-1].lower()
    program = product.current()
    for asset in (program.gui_asset, program.cli_asset, program.updater_asset):
        kind = asset[asset.rindex('_'):-len('.exe')]
        if base.startswith((asset[:-len('.exe')], program.download_prefix + kind)):
            return asset
    return ''


def download_file(url, dest, timeout=DOWNLOAD_TIMEOUT, progress_cb=None):
    """Download a file over HTTPS to ``dest`` in chunks.

    ``progress_cb(received, total)`` is called after every chunk (total may be 0
    if the server did not send the size). The temporary file is deleted on any
    error; an interrupted download is detected by a size mismatch.
    """
    _check_https(url)
    dest = os.path.abspath(dest)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    received = 0
    try:
        req = urllib.request.Request(url, headers=_request_headers())
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            header = resp.headers.get('Content-Length') if resp.headers else ''
            total = int(header) if header and str(header).strip().isdigit() else 0
            with open(dest, 'wb') as f:
                while True:
                    chunk = resp.read(64 * 1024)
                    if not chunk:
                        break
                    f.write(chunk)
                    received += len(chunk)
                    if progress_cb is not None:
                        try:
                            progress_cb(received, total)
                        except Exception:
                            pass
    except Exception as ex:
        try:
            if os.path.exists(dest):
                os.remove(dest)
        except OSError:
            pass
        raise UpdateError(_short_error(ex))
    if total and received != total:
        try:
            os.remove(dest)
        except OSError:
            pass
        raise UpdateError(tr('download interrupted: got %d of %d bytes') % (received, total))
    if received == 0:
        try:
            os.remove(dest)
        except OSError:
            pass
        raise UpdateError(tr('an empty file was downloaded'))
    return dest


def _release_asset(info, name):
    asset = (info.get('assets') or {}).get(name)
    if not asset or not asset.get('url'):
        raise UpdateError(tr('the release has no file {name}', name=name))
    return asset


def fetch_checksums(info, timeout=CHECK_TIMEOUT):
    """Download and parse the release SHA256SUMS.txt -> {name: sha256}."""
    asset = _release_asset(info, CHECKSUMS_ASSET)
    text = http_get_text(asset['url'], timeout=timeout)
    return parse_checksums(text)


def prepare_update(info, asset_name=None, work_dir=None, timeout=DOWNLOAD_TIMEOUT,
                   progress_cb=None):
    """Download the update EXE to a temporary file and check its SHA-256.

    Returns {'path', 'sha256', 'version', 'asset'}. Raises UpdateError if the
    asset is missing or the checksum is missing or different; in that case
    nothing is installed and the temporary files are deleted.
    """
    if not info or not info.get('available'):
        raise UpdateError(tr('no update is available'))
    asset_name = asset_name or target_asset_name()
    if not asset_name:
        raise UpdateError(tr('could not determine the EXE type for the update'))
    asset = _release_asset(info, asset_name)
    sums = fetch_checksums(info, timeout=timeout)
    expected = sums.get(asset_name)
    if not expected:
        raise UpdateError(tr('SHA256SUMS.txt has no checksum for {asset_name}: installation refused',
                             asset_name=asset_name))

    work_dir = work_dir or tempfile.mkdtemp(prefix='mp3std_update_')
    os.makedirs(work_dir, exist_ok=True)
    # the updater takes the new version from this name (see renamed_for_version)
    dest = os.path.join(work_dir, f"{asset_name[:-len('.exe')]}_{info.get('latest', '')}.exe.new")
    try:
        download_file(asset['url'], dest, timeout=timeout, progress_cb=progress_cb)
        actual = sha256_file(dest)
        if actual.lower() != expected.lower():
            raise UpdateError(tr('SHA-256 mismatch for {asset_name}: the update was not installed',
                                 asset_name=asset_name))
    except Exception:
        try:
            shutil.rmtree(work_dir, ignore_errors=True)
        except Exception:
            pass
        raise
    return {'path': dest, 'sha256': expected.lower(), 'version': info.get('latest', ''),
            'asset': asset_name, 'work_dir': work_dir}


def ensure_updater_exe(info, exe_dir=None, work_dir=None, timeout=DOWNLOAD_TIMEOUT):
    """Path to the local updater EXE; downloads and verifies it if it is missing or old.

    The updater stays next to the application EXE. If a newer one cannot be downloaded,
    the old one does the work.
    """
    updater_asset = product.current().updater_asset
    exe_dir = os.path.abspath(exe_dir or os.path.dirname(sys.executable))
    local = os.path.join(exe_dir, updater_asset)
    if os.path.isfile(local) and os.path.getsize(local) > 0:
        try:
            if fetch_checksums(info, timeout=CHECK_TIMEOUT).get(updater_asset, '').lower() != sha256_file(local).lower():
                _download_updater(info, updater_asset, exe_dir, local, work_dir, timeout)
        except Exception:
            pass
        return local
    return _download_updater(info, updater_asset, exe_dir, local, work_dir, timeout)


def _download_updater(info, updater_asset, exe_dir, local, work_dir, timeout):
    if not info or not info.get('assets'):
        raise UpdateError(tr('no release data for downloading the updater'))
    asset = _release_asset(info, updater_asset)
    sums = fetch_checksums(info, timeout=timeout)
    expected = sums.get(updater_asset)
    if not expected:
        raise UpdateError(tr('SHA256SUMS.txt has no checksum for {asset_name}: installation refused',
                             asset_name=updater_asset))
    work_dir = work_dir or tempfile.mkdtemp(prefix='mp3std_updater_')
    dest = os.path.join(work_dir, updater_asset)
    try:
        download_file(asset['url'], dest, timeout=timeout)
        if sha256_file(dest).lower() != expected.lower():
            raise UpdateError(tr('SHA-256 mismatch for {asset_name}: the update was not installed',
                                 asset_name=updater_asset))
        os.makedirs(exe_dir, exist_ok=True)
        shutil.copy2(dest, local)
    finally:
        try:
            shutil.rmtree(work_dir, ignore_errors=True)
        except Exception:
            pass
    if not os.path.isfile(local):
        raise UpdateError(tr('could not install {asset_name}', asset_name=updater_asset))
    return local


# --------------------------------------------------------------------------- locking


class UpdateLock:
    """File lock: two updates never run at the same time.

    The lock file holds the pid and the creation time; a stale lock older than
    ``stale_after`` seconds is removed automatically.
    """

    def __init__(self, path=None, stale_after=LOCK_STALE_AFTER):
        self.path = os.path.abspath(path or os.path.join(paths.app_data_dir(), 'update.lock'))
        self.stale_after = stale_after
        self.acquired = False

    def acquire(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        for _ in range(3):
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                if self._is_stale():
                    try:
                        os.remove(self.path)
                    except OSError:
                        pass
                    continue
                return False
            except OSError as ex:
                raise UpdateError(tr('could not create the update lock: {ex}', ex=ex))
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                f.write(f'{os.getpid()} {int(time.time())}\n')
            self.acquired = True
            return True
        return False

    def _is_stale(self):
        try:
            with open(self.path, 'r', encoding='utf-8') as f:
                raw = f.read(64).split()
            ts = int(raw[1]) if len(raw) >= 2 and raw[1].isdigit() else 0
        except Exception:
            ts = 0
        if not ts:
            try:
                ts = int(os.path.getmtime(self.path))
            except OSError:
                return True
        return (time.time() - ts) > self.stale_after

    def release(self):
        if self.acquired:
            try:
                os.remove(self.path)
            except OSError:
                pass
            self.acquired = False

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, _exc_type, _exc, _tb):
        self.release()
        return False


# --------------------------------------------------------------------------- processes


def process_alive(pid):
    """True if a process with this pid exists (Windows: OpenProcess)."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.name == 'nt':
        import ctypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        kernel32 = ctypes.windll.kernel32
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        kernel32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            # Access denied (5): the process is alive but not ours; anything else: it is gone.
            if ctypes.GetLastError() == 5:
                return True
            return False
        try:
            code = ctypes.c_uint32()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def wait_for_process_exit(pid, timeout=120, poll=0.5):
    """Wait for process pid to exit. True - it exited, False - timeout."""
    if not pid or pid <= 0:
        return True
    deadline = time.time() + max(int(timeout), 0)
    while True:
        if not process_alive(pid):
            return True
        if time.time() >= deadline:
            return False
        time.sleep(poll)


def launch_detached(args, cwd=None):
    """Start a process independent of the current one (for the updater/new version)."""
    kwargs = {
        'cwd': cwd,
        'stdin': subprocess.DEVNULL,
        'stdout': subprocess.DEVNULL,
        'stderr': subprocess.DEVNULL,
        'close_fds': True,
    }
    if os.name == 'nt':
        DETACHED_PROCESS = 0x00000008
        CREATE_NEW_PROCESS_GROUP = 0x00000200
        kwargs['creationflags'] = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        kwargs['start_new_session'] = True
    return subprocess.Popen(list(args), **kwargs)


# --------------------------------------------------------------------------- installation


_VERSION_IN_NAME = re.compile(r'_(\d+(?:\.\d+)+)(?=[^.]*\.exe(?:\.new)?$)', re.IGNORECASE)


def renamed_for_version(target_exe, new_exe):
    """Path of the updated EXE: "mp3std_gui_1.4.0.exe" must not keep the old number in its name."""
    folder, base = os.path.split(target_exe)
    version = _VERSION_IN_NAME.search(os.path.basename(new_exe))
    if not version:
        return target_exe
    return os.path.join(folder, _VERSION_IN_NAME.sub('_' + version.group(1), base))


def install_update(target_exe, new_exe, backup_dir=None, expected_sha256=None,
                   relaunch=True, relaunch_args=None):
    """Replace target_exe with new_exe, backing up the old version and rolling back on failure.

    Called by the updater EXE after the main process has exited.
    Returns a report:
      {'ok': bool, 'installed': path, 'backup': path, 'rolled_back': bool,
       'relaunched': bool, 'error': str}
    """
    report = {'ok': False, 'installed': '', 'backup': '', 'rolled_back': False,
              'relaunched': False, 'error': ''}
    target_exe = os.path.abspath(target_exe)
    new_exe = os.path.abspath(new_exe)
    report['installed'] = target_exe
    if not os.path.isfile(new_exe):
        report['error'] = tr('new file not found: {new_exe}', new_exe=new_exe)
        return report
    if not os.path.isfile(target_exe):
        report['error'] = tr('EXE to replace not found: {target_exe}', target_exe=target_exe)
        return report
    try:
        actual = sha256_file(new_exe)
    except Exception as ex:
        report['error'] = tr('could not read the new file: {ex}', ex=ex)
        return report
    if expected_sha256 and actual.lower() != str(expected_sha256).lower():
        report['error'] = tr('SHA-256 mismatch for the new file: installation cancelled')
        return report

    backup_dir = os.path.abspath(backup_dir or os.path.join(os.path.dirname(target_exe),
                                                            '.update_backup'))
    try:
        os.makedirs(backup_dir, exist_ok=True)
    except Exception as ex:
        report['error'] = tr('could not create the backup folder: {ex}', ex=ex)
        return report
    base = os.path.basename(target_exe)
    stamp = time.strftime('%Y%m%d_%H%M%S')
    backup = os.path.join(backup_dir, f'{base}.{stamp}.bak')
    k = 2
    while os.path.exists(backup):
        backup = os.path.join(backup_dir, f'{base}.{stamp}_{k}.bak')
        k += 1
    try:
        shutil.copy2(target_exe, backup)
    except Exception as ex:
        report['error'] = tr('could not back up the old version: {ex}', ex=ex)
        return report
    report['backup'] = backup

    staged = ''
    try:
        # First copy the file to the same drive as the target: os.replace()
        # does not work across Windows volumes.
        fd, staged = tempfile.mkstemp(
            prefix='.' + base + '.', suffix='.update',
            dir=os.path.dirname(target_exe) or os.curdir)
        os.close(fd)
        shutil.copy2(new_exe, staged)
        staged_sha = sha256_file(staged)
        if expected_sha256 and staged_sha.lower() != str(expected_sha256).lower():
            raise UpdateError(tr('SHA-256 mismatch for the temporary copy: installation cancelled'))
        os.replace(staged, target_exe)
        staged = ''
        try:
            os.remove(new_exe)
        except OSError:
            pass
    except Exception as ex:
        report['error'] = tr('could not replace the EXE: {ex}', ex=ex)
        return report
    finally:
        if staged and os.path.exists(staged):
            try:
                os.remove(staged)
            except OSError:
                pass

    try:
        installed_sha = sha256_file(target_exe)
    except Exception:
        installed_sha = ''
    if expected_sha256 and installed_sha.lower() != str(expected_sha256).lower():
        # Rollback: restore the backup over the damaged file.
        rollback_ok = False
        try:
            shutil.copy2(backup, target_exe)
            rollback_ok = True
        except Exception:
            pass
        report['rolled_back'] = rollback_ok
        report['error'] = tr('SHA-256 mismatch after installation: rolled back to the old version')
        return report

    report['ok'] = True
    renamed = renamed_for_version(target_exe, new_exe)
    if renamed != target_exe and not os.path.exists(renamed):
        try:
            os.rename(target_exe, renamed)
            report['installed'] = target_exe = renamed
        except OSError:
            pass  # the old name works too
    if relaunch:
        try:
            launch_detached([target_exe] + list(relaunch_args or []),
                            cwd=os.path.dirname(target_exe) or None)
            report['relaunched'] = True
        except Exception as ex:
            # The update is already installed: no rollback needed, just report it.
            report['error'] = tr('installed, but the new version could not be started: {ex}', ex=ex)
    return report


def launch_updater(updater_exe, target_exe, new_exe, sha256, backup_dir=None,
                   wait_pid=None, timeout=120):
    """Start the updater EXE in a separate process (it waits for the application to exit).

    ``wait_pid`` is the pid of the main application; the updater waits for it to
    exit, replaces the EXE and starts the new version. The call itself does not block.
    """
    updater_exe = os.path.abspath(updater_exe)
    if not os.path.isfile(updater_exe):
        raise UpdateError(tr('updater not found: {updater_exe}', updater_exe=updater_exe))
    args = [
        updater_exe,
        '--target', os.path.abspath(target_exe),
        '--new', os.path.abspath(new_exe),
        '--sha256', str(sha256 or ''),
        '--timeout', str(int(timeout)),
    ]
    if backup_dir:
        args += ['--backup-dir', os.path.abspath(backup_dir)]
    if wait_pid:
        args += ['--pid', str(int(wait_pid))]
    try:
        launch_detached(args, cwd=os.path.dirname(os.path.abspath(target_exe)) or None)
    except Exception as ex:
        raise UpdateError(tr('could not start the updater: {ex}', ex=ex))


def _updater_log(message):
    """Updater EXE log, kept with the application data (update_log.txt)."""
    try:
        path = os.path.join(paths.app_data_dir(), 'update_log.txt')
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'a', encoding='utf-8') as f:
            f.write(f'{time.strftime("%Y-%m-%d %H:%M:%S")} {message}\n')
    except Exception:
        pass
    try:
        print(message)
    except Exception:
        pass


def _safe_std_stream(stream):
    """Prepare stdout/stderr for a windowed PyInstaller build.

    The stream may be None (no console) or a text stream with an encoding such
    as cp1252 that cannot print localized text (``--help`` and argparse errors
    used to fail with UnicodeEncodeError and hang the process on a modal
    traceback window). Returns a stream that safely writes UTF-8 and replaces
    unprintable characters.
    """
    if stream is None:
        try:
            return open(os.devnull, 'w', encoding='utf-8')
        except Exception:
            return stream
    try:
        stream.reconfigure(encoding='utf-8', errors='replace')
        return stream
    except Exception:
        pass
    buffer = getattr(stream, 'buffer', None)
    if buffer is not None:
        try:
            return io.TextIOWrapper(buffer, encoding='utf-8', errors='replace',
                                    line_buffering=True)
        except Exception:
            pass
    return stream


def run_updater_cli(argv=None):
    """Updater EXE entry point. Wait for the application, replace the EXE,
    start the new version. Codes: 0 - success, 1 - error/refusal.
    """
    # In a windowed PyInstaller build stdout/stderr may be None or use
    # a non-UTF-8 encoding; argparse and print must not crash because of that.
    sys.stdout = _safe_std_stream(sys.stdout)
    sys.stderr = _safe_std_stream(sys.stderr)
    from .. import __version__
    ap = argparse.ArgumentParser(
        prog=product.current().updater_asset[:-len('.exe')],
        description=tr('Updater: replaces the application EXE after the '
                       'application closes.'))
    ap.add_argument('--version', action='version', version=f'%(prog)s {__version__}')
    ap.add_argument('--target', required=True, help=tr('application EXE to replace'))
    ap.add_argument('--new', required=True, help=tr('new EXE (already downloaded and verified)'))
    ap.add_argument('--backup-dir', default='', help=tr('folder for the backup of the old version'))
    ap.add_argument('--pid', type=int, default=0, help=tr('pid of the main application (wait for '
                                                          'it to exit)'))
    ap.add_argument('--sha256', default='', help=tr('expected SHA-256 of the new EXE'))
    ap.add_argument('--timeout', type=int, default=120, help=tr('how long to wait for the '
                                                                'application to exit (seconds)'))
    ap.add_argument('--no-relaunch', action='store_true', help=tr('do not start the new version '
                                                                  'after installation'))
    args = ap.parse_args(argv)

    lock = UpdateLock()
    try:
        if not lock.acquire():
            _updater_log(tr('refused: another update is already running'))
            return 1
    except UpdateError as ex:
        _updater_log(tr('refused: {ex}', ex=ex))
        return 1
    try:
        if args.pid and not wait_for_process_exit(args.pid, timeout=args.timeout):
            _updater_log(tr('refused: the application (pid {pid}) did not exit within {timeout} s',
                            pid=args.pid, timeout=args.timeout))
            return 1
        report = install_update(args.target, args.new, backup_dir=args.backup_dir or None,
                                expected_sha256=args.sha256 or None,
                                relaunch=not args.no_relaunch)
        if report.get('ok'):
            msg = tr('updated {installed}; backup: {backup}',
                     installed=report['installed'], backup=report.get('backup') or '-')
            if report.get('error'):
                msg += tr('; note: {error}', error=report['error'])
            _updater_log(msg)
            return 0
        _updater_log(tr('installation error: {error} (backup: {backup}, rollback: {rolled_back})',
                        error=report.get('error') or tr('unknown error'), backup=report.get('backup') or '-',
                        rolled_back=tr('yes') if report.get('rolled_back') else tr('no')))
        return 1
    finally:
        lock.release()


# --------------------------------------------------------------------------- settings


def _update_state_path():
    return os.path.join(paths.app_data_dir(), 'update_state.json')


def record_check(now=None, state_path=None):
    """Save the time of the last automatic check without affecting startup."""
    temp_path = ''
    try:
        path = state_path or _update_state_path()
        state = {}
        try:
            with open(path, 'r', encoding='utf-8') as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                state = loaded
        except (OSError, ValueError, TypeError):
            pass
        state['last_check'] = float(time.time() if now is None else now)
        folder = os.path.dirname(os.path.abspath(path))
        os.makedirs(folder, exist_ok=True)
        fd, temp_path = tempfile.mkstemp(prefix='.update_state_', suffix='.tmp', dir=folder)
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(state, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp_path, path)
        return True
    except Exception:
        return False
    finally:
        if temp_path and os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except OSError:
                pass


def should_check(settings=None, disabled=False, now=None, state_path=None):
    """Whether an automatic check is allowed, at most once a day."""
    if disabled:
        return False
    if settings is None:
        try:
            from .settings import load_settings
            settings = load_settings()
        except Exception:
            settings = {}
    try:
        if not bool(settings.get('update_check', True)):
            return False
    except Exception:
        return True
    try:
        with open(state_path or _update_state_path(), 'r', encoding='utf-8') as f:
            last_check = float(json.load(f).get('last_check', 0))
    except (OSError, ValueError, TypeError, AttributeError):
        return True
    current = time.time() if now is None else float(now)
    return current - last_check >= UPDATE_CHECK_INTERVAL


def auto_check_enabled(disabled=False):
    """Automatic check at startup: on by default in the built EXE files.

    Running from source (python -m ...) does not touch the network, which keeps
    tests fast; force it with MP3STANDARDIZER_UPDATE_CHECK=1 and turn it off
    with =0 (or --no-update-check).
    """
    if disabled:
        return False
    env = (os.environ.get('MP3STANDARDIZER_UPDATE_CHECK') or '').strip().lower()
    if env in ('0', 'false', 'no', 'off'):
        return False
    if env in ('1', 'true', 'yes', 'on'):
        return True
    return bool(getattr(sys, 'frozen', False))
