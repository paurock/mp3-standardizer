# -*- coding: utf-8 -*-
"""Кроссплатформенные пути и системные проверки.

Здесь собрано всё, что зависит от ОС:
  * где лежат база Mixxx, журнал переименований, настройки и резервные копии;
  * запущен ли Mixxx;
  * время добавления файла (для нумерации треков).

Windows-специфика интерфейса (реестр темы, DWM, нативный диалог выбора)
живёт в mp3standardizer.ui и к ядру не относится.

Переменные окружения для переопределения путей:
  * MP3STANDARDIZER_DATA_DIR — папка данных приложения (настройки, журнал, бэкапы файлов);
  * MIXXX_DB_PATH            — путь к базе Mixxx (mixxxdb.sqlite);
  * MP3STANDARDIZER_LOG      — путь к журналу переименований (rename_log.jsonl);
  * MIXXX_BACKUP_DIR         — папка для бэкапов базы Mixxx;
  * MIXXX_OLD_DUPES_DIR      — папка для старых дубликатов файлов.
"""
import os
import subprocess
import sys

# Платформа ('win32', 'darwin', 'linux', ...). Вынесена в константу, чтобы тесты
# могли подменить её без изменения sys.platform.
PLATFORM = sys.platform

APP_DIR_NAME = 'MP3Standardizer'


def _home():
    return os.path.expanduser('~')


def _env_path(name):
    value = (os.environ.get(name) or '').strip()
    return os.path.abspath(value) if value else ''


# --------------------------------------------------------------------------- папки приложения


def app_data_dir():
    """Папка данных приложения (настройки, журнал переименований, бэкапы файлов).

    Windows: %LOCALAPPDATA%\\MP3Standardizer (или ~\\AppData\\Local\\MP3Standardizer)
    macOS:   ~/Library/Application Support/MP3Standardizer
    Linux:   $XDG_DATA_HOME/MP3Standardizer или ~/.local/share/MP3Standardizer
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
    return os.path.join(base, APP_DIR_NAME)


def settings_path():
    return os.path.join(app_data_dir(), 'settings.json')


def default_rename_log():
    """Постоянный JSONL-журнал переименований."""
    env = _env_path('MP3STANDARDIZER_LOG')
    if env:
        return env
    return os.path.join(app_data_dir(), 'rename_log.jsonl')


def backup_base_dir():
    """Папка, в которой стандартизатор создаёт резервные копии и отчёты запусков."""
    return os.path.join(app_data_dir(), 'backup')


# --------------------------------------------------------------------------- база Mixxx

def _mixxx_db_candidates():
    """Возможные пути к базе Mixxx для текущей ОС (первый существующий — основной)."""
    plat = PLATFORM
    if plat == 'win32':
        base = (os.environ.get('LOCALAPPDATA') or '').strip() or os.path.join(_home(), 'AppData', 'Local')
        return [os.path.join(base, 'Mixxx', 'mixxxdb.sqlite')]
    if plat == 'darwin':
        return [os.path.join(_home(), 'Library', 'Application Support', 'Mixxx', 'mixxxdb.sqlite')]
    # Linux, BSD и остальные POSIX: обычная установка, Flatpak, Snap
    home = _home()
    return [
        os.path.join(home, '.mixxx', 'mixxxdb.sqlite'),
        os.path.join(home, '.var', 'app', 'org.mixxx.Mixxx', '.mixxx', 'mixxxdb.sqlite'),
        os.path.join(home, 'snap', 'mixxx', 'current', '.mixxx', 'mixxxdb.sqlite'),
    ]


def default_mixxx_db():
    """База Mixxx по умолчанию. Переопределяется переменной MIXXX_DB_PATH."""
    env = _env_path('MIXXX_DB_PATH')
    if env:
        return env
    candidates = _mixxx_db_candidates()
    for path in candidates:
        if os.path.isfile(path):
            return path
    return candidates[0]


def _xdg_desktop_dir():
    """Рабочий стол в Linux/BSD (учитывает локализованные имена из user-dirs.dirs)."""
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
    """Папка рабочего стола (для бэкапов базы и старых дубликатов)."""
    if PLATFORM in ('win32', 'darwin'):
        return os.path.join(_home(), 'Desktop')
    return _xdg_desktop_dir()


def default_db_backup_dir():
    """Папка бэкапов базы Mixxx. По умолчанию — рабочий стол/MixxxDB_backup."""
    env = _env_path('MIXXX_BACKUP_DIR')
    if env:
        return env
    return os.path.join(desktop_dir(), 'MixxxDB_backup')


def default_old_dupes_dir():
    """Папка для старых файлов-дубликатов (при --move-old)."""
    env = _env_path('MIXXX_OLD_DUPES_DIR')
    if env:
        return env
    return os.path.join(desktop_dir(), 'MP3Standardizer_старые_файлы')


# --------------------------------------------------------------------------- запущен ли Mixxx

def _is_mixxx_name(name):
    # Имя процесса может прийти в Windows-формате и при запуске на POSIX.
    low = str(name or '').replace('\\', '/').rsplit('/', 1)[-1].strip().lower()
    return bool(low) and low.startswith('mixxx')


def _windows_mixxx_running():
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    out = subprocess.run(['tasklist', '/NH', '/FI', 'IMAGENAME eq mixxx.exe'],
                         capture_output=True, text=True, errors='ignore',
                         creationflags=flags, timeout=10)
    return 'mixxx.exe' in ((out.stdout or '') + ' ' + (out.stderr or '')).lower()


def _linux_proc_mixxx_running():
    """Быстрая проверка через /proc (Linux). Возвращает False, если /proc недоступен."""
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
    """Запасная проверка для POSIX через ps (macOS, Linux без /proc, BSD)."""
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
    """True, если процесс Mixxx сейчас запущен (Windows, Linux, macOS).
    Возвращает:
        True  – точно запущен,
        False – точно остановлен,
        None  – состояние неизвестно (ошибка проверки)."""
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


# --------------------------------------------------------------------------- время добавления файла

def _linux_birthtime_ns(path):
    """Время создания файла на Linux через statx(2) (ext4/btrfs/xfs и др.). 0 — если недоступно."""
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
    """Время добавления файла в наносекундах (для сортировки и нумерации треков).

    Windows — время создания файла; macOS/BSD — st_birthtime; Linux — statx btime
    (если ФС его отдаёт), иначе время изменения. При ошибке — 0.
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
