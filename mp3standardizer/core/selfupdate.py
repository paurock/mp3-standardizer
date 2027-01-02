# -*- coding: utf-8 -*-
"""Автообновление приложения из GitHub Releases (mp3standardizer).

Модуль ядра: только стандартная библиотека, без Tkinter. Используется CLI
(``mp3std --check-updates``), окном (``ui/pipeline_app.py``) и отдельным
updater-EXE (``mp3std_updater.exe``, см. ``run_updater_cli``).

Что делает:
  * ``check_update``      — последний стабильный релиз GitHub (draft и
    prerelease игнорируются), сравнение версий;
  * ``prepare_update``   — скачивание EXE релиза во временный файл с проверкой
    SHA-256 по ассету ``SHA256SUMS.txt`` (нет суммы или не совпала — установка
    запрещена);
  * ``UpdateLock``       — защита от одновременного запуска нескольких обновлений;
  * ``install_update``    — замена EXE с бэкапом старой версии и откатом при сбое;
  * ``run_updater_cli``   — логика отдельного updater-EXE: дождаться выхода
    основного процесса, заменить EXE, запустить новую версию.

Безопасность: только HTTPS, только официальный репозиторий GitHub, из релиза
берётся только наш собственный EXE после сверки контрольной суммы; никакого
произвольного кода из GitHub не загружается и не выполняется. Приложение при
отсутствии интернета работает штатно — все сетевые ошибки превращаются в
``UpdateError`` и не прерывают запуск.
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

from . import paths

try:  # сравнение версий по PEP 440; запасной вариант — числовые кортежи
    from packaging.version import Version as _PkgVersion
except Exception:  # packaging не установлен (запуск из исходников без зависимостей)
    _PkgVersion = None

# Репозиторий и адреса (только HTTPS).
GITHUB_REPO = 'paurock/mp3-standardizer'
API_RELEASES_URL = f'https://api.github.com/repos/{GITHUB_REPO}/releases'
RELEASES_PAGE_URL = f'https://github.com/{GITHUB_REPO}/releases'

# Имя ассета с контрольными суммами в каждом релизе.
CHECKSUMS_ASSET = 'SHA256SUMS.txt'

# Основные EXE-файлы релиза (GUI для пользователей, CLI для серверов/агентов).
GUI_ASSET = 'mp3std_gui.exe'
CLI_ASSET = 'mp3std_cli.exe'
UPDATER_ASSET = 'mp3std_updater.exe'

# Таймауты (сек): короткая проверка при запуске не должна задерживать работу.
STARTUP_TIMEOUT = 5      # фоновая проверка при запуске приложения
CHECK_TIMEOUT = 15        # явная проверка (--check-updates)
DOWNLOAD_TIMEOUT = 120    # загрузка EXE (onedile ~15 МБ)

MAX_JSON_BYTES = 4 * 1024 * 1024

# Возраст файловой блокировки, после которого она считается «зависшей».
LOCK_STALE_AFTER = 10 * 60
UPDATE_CHECK_INTERVAL = 24 * 60 * 60


class UpdateError(Exception):
    """Ошибка проверки/загрузки/установки обновления. Не должна прерывать работу."""


# --------------------------------------------------------------------------- версии


def parse_version(text):
    """'v1.2.3' / '1.2.3' -> (1, 2, 3). Нечисловые части считаются нулём.

    Суффиксы после '-' или '+' (пререлизы, сборки) отбрасываются: сами
    пререлизные релизы при выборе игнорируются, а стабильные теги суффиксов
    не содержат.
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
    """True, если версия remote строго новее local.

    Основной путь — ``packaging.version.Version`` (PEP 440: ``1.10.0`` >
    ``1.9.0``, корректная обработка пререлизов и суффиксов). Если ``packaging``
    недоступен или строка не является валидной версией, используется
    запасное сравнение числовых кортежей из :func:`parse_version`.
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


# --------------------------------------------------------------------------- сеть


def _check_https(url):
    if not str(url).lower().startswith('https://'):
        raise UpdateError('поддерживается только HTTPS: %s' % url)


def _request_headers(extra=None):
    from .. import __version__
    headers = {
        'User-Agent': f'mp3standardizer/{__version__}',
        'Accept': 'application/vnd.github+json',
    }
    if extra:
        headers.update(extra)
    return headers


def http_get_json(url, timeout=CHECK_TIMEOUT):
    """GET по HTTPS, ответ — JSON. Ошибки сети/сервера -> UpdateError."""
    _check_https(url)
    try:
        req = urllib.request.Request(url, headers=_request_headers())
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(MAX_JSON_BYTES + 1)
        if len(raw) > MAX_JSON_BYTES:
            raise UpdateError('слишком большой ответ GitHub API')
        return json.loads(raw.decode('utf-8'))
    except UpdateError:
        raise
    except Exception as ex:
        raise UpdateError(_short_error(ex))


def http_get_text(url, timeout=CHECK_TIMEOUT):
    """GET по HTTPS, ответ — текст (используется для SHA256SUMS.txt)."""
    _check_https(url)
    try:
        req = urllib.request.Request(url, headers=_request_headers())
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(MAX_JSON_BYTES + 1)
        if len(raw) > MAX_JSON_BYTES:
            raise UpdateError('слишком большой файл')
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
        msg = f'сеть недоступна: {reason}'
    return msg.strip()[:200]


# --------------------------------------------------------------------------- релизы


def _normalize_release(entry):
    """Запись GitHub API -> {'version', 'tag', 'html_url', 'assets': {имя: {'url', 'size'}}}."""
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
    return {
        'version': re.sub(r'^[vV]', '', tag),
        'tag': tag,
        'html_url': str(entry.get('html_url') or RELEASES_PAGE_URL),
        'assets': assets,
    }


def fetch_latest_release(timeout=CHECK_TIMEOUT, fetcher=None):
    """Последний стабильный (не draft, не prerelease) релиз или None.

    ``fetcher`` — функция ``fetcher(url, timeout) -> список/объект``, по
    умолчанию настоящий GitHub API (подменяется в тестах).
    """
    fetcher = fetcher or http_get_json
    data = fetcher(API_RELEASES_URL + '?per_page=30', timeout)
    if isinstance(data, dict):
        # GitHub может вернуть объект с ошибкой — без списка релизов.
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
    """Проверить обновление. Никогда не бросает исключений — возвращает отчёт:

    {'available': bool, 'current': str, 'latest': str, 'tag': str,
     'html_url': str, 'assets': {имя: {'url', 'size'}}, 'error': str}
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
    except Exception as ex:  # не должно случаться, но запуск не прерываем
        info['error'] = _short_error(ex)
        return info
    if rel is None:
        info['error'] = 'стабильные релизы не найдены'
        return info
    info['latest'] = rel['version']
    info['tag'] = rel['tag']
    info['html_url'] = rel['html_url']
    info['assets'] = rel['assets']
    info['available'] = is_newer(rel['version'], current)
    return info


# --------------------------------------------------------------------------- суммы и загрузка


def parse_checksums(text):
    """Разобрать SHA256SUMS.txt: строки 'hash  имя_файла' -> {имя: hash}."""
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
    """Имя ассета релиза, соответствующего текущему исполняемому файлу.

    GUI-EXE обновляет mp3std_gui.exe, CLI-EXE — mp3std_cli.exe,
    updater — mp3std_updater.exe. Запуск из исходников Python ('' возвращает
    пустое имя: заменять нечего).
    """
    exe = str(executable or sys.executable).replace('\\', '/')
    base = exe.rsplit('/', 1)[-1].lower()
    if base.startswith('mp3std_gui'):
        return GUI_ASSET
    if base.startswith('mp3std_cli'):
        return CLI_ASSET
    if base.startswith('mp3std_updater'):
        return UPDATER_ASSET
    return ''


def download_file(url, dest, timeout=DOWNLOAD_TIMEOUT, progress_cb=None):
    """Скачать файл по HTTPS в ``dest`` потоками.

    ``progress_cb(received, total)`` вызывается после каждого чанка (total
    может быть 0, если сервер не отдал размер). При любой ошибке временный
    файл удаляется; прерванная загрузка выявляется по несходу размера.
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
        raise UpdateError('загрузка прервана: получено %d из %d байт' % (received, total))
    if received == 0:
        try:
            os.remove(dest)
        except OSError:
            pass
        raise UpdateError('загружен пустой файл')
    return dest


def _release_asset(info, name):
    asset = (info.get('assets') or {}).get(name)
    if not asset or not asset.get('url'):
        raise UpdateError(f'в релизе нет файла {name}')
    return asset


def fetch_checksums(info, timeout=CHECK_TIMEOUT):
    """Скачать и разобрать SHA256SUMS.txt релиза -> {имя: sha256}."""
    asset = _release_asset(info, CHECKSUMS_ASSET)
    text = http_get_text(asset['url'], timeout=timeout)
    return parse_checksums(text)


def prepare_update(info, asset_name=None, work_dir=None, timeout=DOWNLOAD_TIMEOUT,
                   progress_cb=None):
    """Скачать EXE обновления во временный файл и проверить SHA-256.

    Возвращает {'path', 'sha256', 'version', 'asset'}. Бросает UpdateError,
    если ассета нет, контрольной суммы нет или она не совпала — в этом случае
    ничего не устанавливается, временные файлы удаляются.
    """
    if not info or not info.get('available'):
        raise UpdateError('обновление недоступно')
    asset_name = asset_name or target_asset_name()
    if not asset_name:
        raise UpdateError('не удалось определить тип EXE для обновления')
    asset = _release_asset(info, asset_name)
    sums = fetch_checksums(info, timeout=timeout)
    expected = sums.get(asset_name)
    if not expected:
        raise UpdateError(f'в SHA256SUMS.txt нет суммы для {asset_name} — установка запрещена')

    work_dir = work_dir or tempfile.mkdtemp(prefix='mp3std_update_')
    os.makedirs(work_dir, exist_ok=True)
    dest = os.path.join(work_dir, asset_name + '.new')
    try:
        download_file(asset['url'], dest, timeout=timeout, progress_cb=progress_cb)
        actual = sha256_file(dest)
        if actual.lower() != expected.lower():
            raise UpdateError(f'SHA-256 не совпал для {asset_name}: обновление не установлено')
    except Exception:
        try:
            shutil.rmtree(work_dir, ignore_errors=True)
        except Exception:
            pass
        raise
    return {'path': dest, 'sha256': expected.lower(), 'version': info.get('latest', ''),
            'asset': asset_name, 'work_dir': work_dir}


def ensure_updater_exe(info, exe_dir=None, work_dir=None, timeout=DOWNLOAD_TIMEOUT):
    """Путь к локальному mp3std_updater.exe; при отсутствии — скачать и проверить.

    Рядом с EXE приложения updater живёт постоянно (ставится из релиза один раз
    и дальше не меняется).
    """
    exe_dir = os.path.abspath(exe_dir or os.path.dirname(sys.executable))
    local = os.path.join(exe_dir, UPDATER_ASSET)
    if os.path.isfile(local) and os.path.getsize(local) > 0:
        return local
    if not info or not info.get('assets'):
        raise UpdateError('нет данных релиза для загрузки updater')
    asset = _release_asset(info, UPDATER_ASSET)
    sums = fetch_checksums(info, timeout=timeout)
    expected = sums.get(UPDATER_ASSET)
    if not expected:
        raise UpdateError('в SHA256SUMS.txt нет суммы для mp3std_updater.exe')
    work_dir = work_dir or tempfile.mkdtemp(prefix='mp3std_updater_')
    dest = os.path.join(work_dir, UPDATER_ASSET)
    try:
        download_file(asset['url'], dest, timeout=timeout)
        if sha256_file(dest).lower() != expected.lower():
            raise UpdateError('SHA-256 не совпал для mp3std_updater.exe')
        os.makedirs(exe_dir, exist_ok=True)
        shutil.copy2(dest, local)
    finally:
        try:
            shutil.rmtree(work_dir, ignore_errors=True)
        except Exception:
            pass
    if not os.path.isfile(local):
        raise UpdateError('не удалось установить mp3std_updater.exe')
    return local


# --------------------------------------------------------------------------- блокировка


class UpdateLock:
    """Файловая блокировка: два обновления одновременно не запускаются.

    Lock-файл содержит pid и время создания; «зависшая» блокировка старше
    ``stale_after`` секунд снимается автоматически.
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
                raise UpdateError(f'не удалось создать блокировку обновления: {ex}')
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


# --------------------------------------------------------------------------- процессы


def process_alive(pid):
    """True, если процесс с таким pid существует (Windows: OpenProcess)."""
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
            # Ошибка доступа (5) — процесс жив, но чужой; остальное — процесс умер.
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
    """Дождаться завершения процесса pid. True — завершился, False — таймаут."""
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
    """Запустить процесс, независимый от текущего (для updater/новой версии)."""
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


# --------------------------------------------------------------------------- установка


def install_update(target_exe, new_exe, backup_dir=None, expected_sha256=None,
                   relaunch=True, relaunch_args=None):
    """Заменить target_exe на new_exe с бэкапом старой версии и откатом при сбое.

    Вызывается updater-EXE, когда основной процесс уже завершился.
    Возвращает отчёт:
      {'ok': bool, 'installed': путь, 'backup': путь, 'rolled_back': bool,
       'relaunched': bool, 'error': str}
    """
    report = {'ok': False, 'installed': '', 'backup': '', 'rolled_back': False,
              'relaunched': False, 'error': ''}
    target_exe = os.path.abspath(target_exe)
    new_exe = os.path.abspath(new_exe)
    report['installed'] = target_exe
    if not os.path.isfile(new_exe):
        report['error'] = f'новый файл не найден: {new_exe}'
        return report
    if not os.path.isfile(target_exe):
        report['error'] = f'заменяемый EXE не найден: {target_exe}'
        return report
    try:
        actual = sha256_file(new_exe)
    except Exception as ex:
        report['error'] = f'не удалось прочитать новый файл: {ex}'
        return report
    if expected_sha256 and actual.lower() != str(expected_sha256).lower():
        report['error'] = 'SHA-256 нового файла не совпал — установка отменена'
        return report

    backup_dir = os.path.abspath(backup_dir or os.path.join(os.path.dirname(target_exe),
                                                            '.update_backup'))
    try:
        os.makedirs(backup_dir, exist_ok=True)
    except Exception as ex:
        report['error'] = f'не удалось создать папку бэкапа: {ex}'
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
        report['error'] = f'не удалось создать бэкап старой версии: {ex}'
        return report
    report['backup'] = backup

    staged = ''
    try:
        # Сначала копируем файл на том же диске, что и target: os.replace()
        # между разными томами Windows не поддерживается.
        fd, staged = tempfile.mkstemp(
            prefix='.' + base + '.', suffix='.update',
            dir=os.path.dirname(target_exe) or os.curdir)
        os.close(fd)
        shutil.copy2(new_exe, staged)
        staged_sha = sha256_file(staged)
        if expected_sha256 and staged_sha.lower() != str(expected_sha256).lower():
            raise UpdateError('SHA-256 временной копии не совпал — установка отменена')
        os.replace(staged, target_exe)
        staged = ''
        try:
            os.remove(new_exe)
        except OSError:
            pass
    except Exception as ex:
        report['error'] = f'не удалось заменить EXE: {ex}'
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
        # Откат: восстановить бэкап поверх испорченного файла.
        rollback_ok = False
        try:
            shutil.copy2(backup, target_exe)
            rollback_ok = True
        except Exception:
            pass
        report['rolled_back'] = rollback_ok
        report['error'] = 'после установки SHA-256 не совпал — выполнен откат на старую версию'
        return report

    report['ok'] = True
    if relaunch:
        try:
            launch_detached([target_exe] + list(relaunch_args or []),
                            cwd=os.path.dirname(target_exe) or None)
            report['relaunched'] = True
        except Exception as ex:
            # Обновление уже установлено — откатывать не нужно, просто сообщаем.
            report['error'] = f'установлено, но не удалось запустить новую версию: {ex}'
    return report


def launch_updater(updater_exe, target_exe, new_exe, sha256, backup_dir=None,
                   wait_pid=None, timeout=120):
    """Запустить updater-EXE в отдельном процессе (он дождётся выхода приложения).

    ``wait_pid`` — pid основного приложения; updater ждёт его завершения,
    заменяет EXE и запускает новую версию. Сам вызов ничего не блокирует.
    """
    updater_exe = os.path.abspath(updater_exe)
    if not os.path.isfile(updater_exe):
        raise UpdateError(f'updater не найден: {updater_exe}')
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
        raise UpdateError(f'не удалось запустить updater: {ex}')


def _updater_log(message):
    """Журнал updater-EXE: рядом с данными приложения (update_log.txt)."""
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
    """Подготовить stdout/stderr для windowed-сборки PyInstaller.

    Поток может быть None (нет консоли) или текстовым потоком с кодировкой
    вроде cp1252, которая не умеет печатать русский текст (``--help``,
    сообщения об ошибках argparse падали с UnicodeEncodeError и вешали
    процесс из-за модального окна с трейсбеком). Возвращает поток, который
    безопасно пишет в UTF-8 с заменой непечатаемых символов.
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
    """Точка входа mp3std_updater.exe. Дождаться приложения, заменить EXE,
    запустить новую версию. Коды: 0 — успех, 1 — ошибка/отказ."""
    # В windowed-сборке PyInstaller stdout/stderr могут быть None или с
    # не-UTF-8 кодировкой — argparse и print не должны из-за этого падать.
    sys.stdout = _safe_std_stream(sys.stdout)
    sys.stderr = _safe_std_stream(sys.stderr)
    from .. import __version__
    ap = argparse.ArgumentParser(
        prog='mp3std_updater',
        description='MP3 Standardizer updater: заменяет EXE приложения после его закрытия.')
    ap.add_argument('--version', action='version', version=f'mp3std_updater {__version__}')
    ap.add_argument('--target', required=True, help='заменяемый EXE приложения')
    ap.add_argument('--new', required=True, help='новый EXE (уже скачан и проверен)')
    ap.add_argument('--backup-dir', default='', help='папка для бэкапа старой версии')
    ap.add_argument('--pid', type=int, default=0, help='pid основного приложения (ждать его выхода)')
    ap.add_argument('--sha256', default='', help='ожидаемый SHA-256 нового EXE')
    ap.add_argument('--timeout', type=int, default=120, help='сколько ждать выхода приложения (сек)')
    ap.add_argument('--no-relaunch', action='store_true', help='не запускать новую версию после установки')
    args = ap.parse_args(argv)

    lock = UpdateLock()
    try:
        if not lock.acquire():
            _updater_log('отказ: другое обновление уже выполняется')
            return 1
    except UpdateError as ex:
        _updater_log(f'отказ: {ex}')
        return 1
    try:
        if args.pid and not wait_for_process_exit(args.pid, timeout=args.timeout):
            _updater_log(f'отказ: приложение (pid {args.pid}) не завершилось за {args.timeout} сек')
            return 1
        report = install_update(args.target, args.new, backup_dir=args.backup_dir or None,
                                expected_sha256=args.sha256 or None,
                                relaunch=not args.no_relaunch)
        if report.get('ok'):
            msg = f"обновлён {report['installed']}; бэкап: {report.get('backup') or '-'}"
            if report.get('error'):
                msg += f"; замечание: {report['error']}"
            _updater_log(msg)
            return 0
        _updater_log(f"ошибка установки: {report.get('error') or 'неизвестная'}"
                     f" (бэкап: {report.get('backup') or '-'}"
                     f", откат: {'да' if report.get('rolled_back') else 'нет'})")
        return 1
    finally:
        lock.release()


# --------------------------------------------------------------------------- настройки


def _update_state_path():
    return os.path.join(paths.app_data_dir(), 'update_state.json')


def record_check(now=None, state_path=None):
    """Сохранить время последней автоматической проверки без влияния на запуск."""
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
    """Разрешена ли автоматическая проверка, но не чаще одного раза в сутки."""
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
    """Авто-проверка при запуске: включена по умолчанию для собранных EXE.

    Запуск из исходников (python -m ...) сеть не трогает — это ускоряет
    тесты; форсировать можно переменной MP3STANDARDIZER_UPDATE_CHECK=1,
    отключить — =0 (или --no-update-check).
    """
    if disabled:
        return False
    env = (os.environ.get('MP3STANDARDIZER_UPDATE_CHECK') or '').strip().lower()
    if env in ('0', 'false', 'no', 'off'):
        return False
    if env in ('1', 'true', 'yes', 'on'):
        return True
    return bool(getattr(sys, 'frozen', False))
