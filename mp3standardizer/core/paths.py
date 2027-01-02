# -*- coding: utf-8 -*-
"""Cross-platform paths and system checks.

Everything that depends on the OS lives here:
  * where the Mixxx database, the rename log, settings and reports are;
  * whether Mixxx is running;
  * the time a file was added (for numbering tracks).

Windows-specific interface code (theme registry, DWM, native file dialog)
lives in mp3standardizer.ui and is not part of the core.

Environment variables that override the paths:
  * MP3STANDARDIZER_DATA_DIR - application data folder (settings, log, reports);
  * MIXXX_DB_PATH            - path to the Mixxx database (mixxxdb.sqlite);
  * MP3STANDARDIZER_LOG      - path to the rename log (rename_log.jsonl);
  * MIXXX_BACKUP_DIR         - if set, the Mixxx database is copied here before each update;
  * MIXXX_OLD_DUPES_DIR      - folder for old duplicate files.
"""
import os
import subprocess
import sys

from . import product

# Platform ('win32', 'darwin', 'linux', ...). Kept in a constant so that tests
# can override it without changing sys.platform.
PLATFORM = sys.platform

def _home():
    return os.path.expanduser('~')


def _env_path(name):
    value = (os.environ.get(name) or '').strip()
    return os.path.abspath(value) if value else ''


# --------------------------------------------------------------------------- application folders


def app_data_dir(program=None):
    """Application data folder (settings, rename log, reports).

    The folder name is MP3Standardizer for the full program and MP3Renamer for
    the standalone one, so the two never share settings or logs. Mixxx DB Doctor uses
    the folder of MP3 Standardizer: it works with the same log.

    Windows: %LOCALAPPDATA%\\<name> (or ~\\AppData\\Local\\<name>)
    macOS:   ~/Library/Application Support/<name>
    Linux:   $XDG_DATA_HOME/<name> or ~/.local/share/<name>
    """
    override = _env_path('MP3STANDARDIZER_DATA_DIR')
    if override:
        return override
    plat = PLATFORM
    if plat == 'win32':
        base = (os.environ.get('LOCALAPPDATA') or '').strip() or os.path.join(_home(), 'AppData', 'Local')
    elif plat == 'darwin':
        base = os.path.join(_home(), 'Library', 'Application Support')
    else:
        base = (os.environ.get('XDG_DATA_HOME') or '').strip() or os.path.join(_home(), '.local', 'share')
    return os.path.join(base, (program or product.current()).data_dir_name)


def settings_path():
    return os.path.join(app_data_dir(), product.current().settings_name)


def default_rename_log():
    """Permanent JSONL rename log."""
    env = _env_path('MP3STANDARDIZER_LOG')
    if env:
        return env
    return os.path.join(app_data_dir(), 'rename_log.jsonl')


def other_rename_logs(log_path):
    """Logs to read together with the default one: files renamed by MP3 Renamer are in its own log."""
    if _env_path('MP3STANDARDIZER_DATA_DIR') or _env_path('MP3STANDARDIZER_LOG') \
            or os.path.abspath(log_path) != os.path.abspath(default_rename_log()):
        return []
    path = os.path.join(app_data_dir(product.RENAMER), 'rename_log.jsonl')
    return [path] if os.path.isfile(path) and os.path.abspath(path) != os.path.abspath(log_path) else []


def reports_dir():
    """Folder with the run reports."""
    return os.path.join(app_data_dir(), 'reports')


# --------------------------------------------------------------------------- Mixxx database

def _mixxx_db_candidates():
    """Possible Mixxx database paths for the current OS (the first existing one wins)."""
    plat = PLATFORM
    if plat == 'win32':
        base = (os.environ.get('LOCALAPPDATA') or '').strip() or os.path.join(_home(), 'AppData', 'Local')
        return [os.path.join(base, 'Mixxx', 'mixxxdb.sqlite')]
    if plat == 'darwin':
        return [os.path.join(_home(), 'Library', 'Application Support', 'Mixxx', 'mixxxdb.sqlite')]
    # Linux, BSD and other POSIX systems: regular install, Flatpak, Snap
    home = _home()
    return [
        os.path.join(home, '.mixxx', 'mixxxdb.sqlite'),
        os.path.join(home, '.var', 'app', 'org.mixxx.Mixxx', '.mixxx', 'mixxxdb.sqlite'),
        os.path.join(home, 'snap', 'mixxx', 'current', '.mixxx', 'mixxxdb.sqlite'),
    ]


def default_mixxx_db():
    """Default Mixxx database. Overridden by the MIXXX_DB_PATH variable."""
    env = _env_path('MIXXX_DB_PATH')
    if env:
        return env
    candidates = _mixxx_db_candidates()
    for path in candidates:
        if os.path.isfile(path):
            return path
    return candidates[0]


def _xdg_desktop_dir():
    """Desktop on Linux/BSD (respects localized names from user-dirs.dirs)."""
    config_home = (os.environ.get('XDG_CONFIG_HOME') or '').strip() or os.path.join(_home(), '.config')
    cfg = os.path.join(config_home, 'user-dirs.dirs')
    try:
        with open(cfg, 'r', encoding='utf-8', errors='ignore') as f:
            for line in f:
                line = line.strip()
                if line.startswith('XDG_DESKTOP_DIR='):
                    value = line.split('=', 1)[1].strip().strip('"')
                    value = value.replace('$HOME', _home())
                    if value and os.path.isdir(value):
                        return value
    except OSError:
        pass
    candidate = os.path.join(_home(), 'Desktop')
    if os.path.isdir(candidate):
        return candidate
    return _home()


def desktop_dir():
    """Desktop folder (for old duplicates)."""
    if PLATFORM in ('win32', 'darwin'):
        return os.path.join(_home(), 'Desktop')
    return _xdg_desktop_dir()


def default_db_backup_dir():
    """Folder for copies of the Mixxx database, or '' (the default): no copies are made."""
    return _env_path('MIXXX_BACKUP_DIR') or ''


def default_old_dupes_dir():
    """Folder for old duplicate files (with --move-old)."""
    env = _env_path('MIXXX_OLD_DUPES_DIR')
    if env:
        return env
    # Folder name used before 1.2.0: keep using it if it is already there.
    legacy = os.path.join(desktop_dir(), 'MP3Standardizer_\u0441\u0442\u0430\u0440\u044b\u0435_\u0444\u0430\u0439\u043b\u044b')
    return legacy if os.path.isdir(legacy) else os.path.join(desktop_dir(), 'MP3Standardizer_old_files')


# --------------------------------------------------------------------------- is Mixxx running

def _is_mixxx_name(name):
    # The process name may come in Windows format even when running on POSIX.
    low = str(name or '').replace('\\', '/').rsplit('/', 1)[-1].strip().lower()
    return bool(low) and low.startswith('mixxx')


def _windows_mixxx_running():
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    out = subprocess.run(['tasklist', '/NH', '/FI', 'IMAGENAME eq mixxx.exe'],
                         capture_output=True, text=True, errors='ignore',
                         creationflags=flags, timeout=10)
    return 'mixxx.exe' in ((out.stdout or '') + ' ' + (out.stderr or '')).lower()


def count_processes(image):
    """Number of Windows processes with this EXE name (0 on other systems or if unknown)."""
    if PLATFORM != 'win32':
        return 0
    try:
        out = subprocess.run(['tasklist', '/NH', '/FO', 'CSV', '/FI', f'IMAGENAME eq {image}'],
                             capture_output=True, text=True, errors='ignore',
                             creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), timeout=10)
    except Exception:
        return 0
    return (out.stdout or '').lower().count(f'"{image.lower()}"')


def _linux_proc_mixxx_running():
    """Quick check through /proc (Linux). Returns None if /proc is unavailable."""
    try:
        pids = os.listdir('/proc')
    except OSError:
        return None
    me = str(os.getpid())
    for pid in pids:
        if not pid.isdigit() or pid == me:
            continue
        names = []
        try:
            with open('/proc/%s/comm' % pid, 'r', encoding='utf-8', errors='ignore') as f:
                names.append(f.read().strip())
        except OSError:
            pass
        try:
            with open('/proc/%s/cmdline' % pid, 'rb') as f:
                raw = f.read(4096)
            for arg in raw.split(b'\x00')[:2]:
                if arg:
                    names.append(os.path.basename(arg.decode('utf-8', 'ignore')))
        except OSError:
            pass
        if any(_is_mixxx_name(n) for n in names if n):
            return True
    return False


def _ps_mixxx_running():
    """Fallback POSIX check through ps (macOS, Linux without /proc, BSD)."""
    try:
        out = subprocess.run(['ps', '-A', '-o', 'comm='], capture_output=True, text=True,
                             errors='ignore', timeout=10)
    except Exception:
        return None
    for line in (out.stdout or '').splitlines():
        if _is_mixxx_name(line.strip()):
            return True
    return False


def is_mixxx_running():
    """Check whether a Mixxx process is running (Windows, Linux, macOS).

    Returns:
        True  - definitely running,
        False - definitely stopped,
        None  - unknown (the check failed).
    """
    try:
        if PLATFORM == 'win32':
            return _windows_mixxx_running()
        if PLATFORM.startswith('linux'):
            res = _linux_proc_mixxx_running()
            if res is not None:
                return res
        return _ps_mixxx_running()
    except Exception:
        return None


# --------------------------------------------------------------------------- file added time

def _linux_birthtime_ns(path):
    """File creation time on Linux through statx(2) (ext4/btrfs/xfs etc.). 0 if unavailable."""
    try:
        import ctypes
        import struct

        libc = ctypes.CDLL(None, use_errno=True)
        statx = getattr(libc, 'statx', None)
        if statx is None:
            return 0
        at_fdcwd = -100
        statx_btime = 0x0800
        buf = ctypes.create_string_buffer(256)
        statx.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_uint, ctypes.c_void_p]
        statx.restype = ctypes.c_int
        if statx(at_fdcwd, os.fsencode(path), 0, statx_btime, buf) != 0:
            return 0
        mask = struct.unpack_from('<I', buf.raw, 0)[0]
        if not (mask & statx_btime):
            return 0
        sec, nsec = struct.unpack_from('<qI', buf.raw, 80)
        if sec <= 0:
            return 0
        return sec * 1_000_000_000 + nsec
    except Exception:
        return 0


def file_added_ns(path):
    """Time a file was added, in nanoseconds (for sorting and numbering tracks).

    Windows: file creation time; macOS/BSD: st_birthtime; Linux: statx btime
    (if the file system provides it), otherwise the modification time. 0 on error.
    """
    try:
        st = os.stat(path)
    except OSError:
        return 0
    if PLATFORM == 'win32':
        return getattr(st, 'st_ctime_ns', 0)
    birth = getattr(st, 'st_birthtime_ns', None)
    if birth is None and hasattr(st, 'st_birthtime'):
        birth = int(st.st_birthtime * 1_000_000_000)
    if birth:
        return birth
    if PLATFORM.startswith('linux'):
        b = _linux_birthtime_ns(path)
        if b:
            return b
    return getattr(st, 'st_mtime_ns', 0) or int(st.st_mtime * 1_000_000_000)
