# -*- coding: utf-8 -*-
"""One running window per program and data folder, and one writer at a time.

  * Instance    - the window that owns <data>/instance.lock. A second launch finds
    the lock taken, sends ACTIVATE to the owner and exits. The OS releases the lock
    when the process ends in any way, so it can never become stale;
  * work_lock() - held while MP3 files, the log or the Mixxx database are written, by
    the windows and by the command line.

The owner listens on 127.0.0.1; the port and a random key are in <data>/instance.json,
which only the user can read. Programs with different data folders are independent.
"""
import contextlib
import json
import os
import signal
import socket
import threading
import time

from ..i18n import tr
from . import fsutil as fs
from . import paths, product

ANSWER_TIMEOUT = 6.0
MAX_LOG_BYTES = 1024 * 1024
_work = {'count': 0, 'lock': None, 'owner': None}
_work_guard = threading.Lock()


def _path(name):
    return os.path.join(paths.app_data_dir(), name)


def log_event(event, **values):
    """Add a line to <data>/events.log. Never fails: it is only a diagnostic aid."""
    try:
        path = _path('events.log')
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if os.path.exists(path) and os.path.getsize(path) > MAX_LOG_BYTES:
            os.replace(path, path + '.old')
        details = ' '.join(f'{k}={v!r}' for k, v in values.items())
        with open(path, 'a', encoding='utf-8') as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} pid={os.getpid()} {event} {details}".rstrip() + '\n')
    except OSError:
        pass


@contextlib.contextmanager
def work_lock():
    """Allow one process (and one thread of it) to write at a time. Can be nested."""
    with _work_guard:
        if _work['count'] and _work['owner'] != threading.get_ident():
            raise SystemExit(_busy_text())
        if not _work['count']:
            if old_version_running():
                raise SystemExit(old_version_text())
            os.makedirs(paths.app_data_dir(), exist_ok=True)
            lock = fs.FileLock(_path('work.lock'))
            if not lock.acquire():
                raise SystemExit(_busy_text())
            _work.update(lock=lock, owner=threading.get_ident())
        _work['count'] += 1
    try:
        yield
    finally:
        with _work_guard:
            _work['count'] -= 1
            if not _work['count']:
                _work['lock'].release()
                _work.update(lock=None, owner=None)


def old_version_running():
    """True if a window of MP3 Standardizer older than 1.2.0 is open: it does not know about the locks.

    A window of this version is two processes of the EXE: the program and its starter.
    """
    if os.environ.get('MP3STANDARDIZER_DATA_DIR') or product.current() is product.RENAMER:
        return False
    ours = 2 if is_running(product.STANDARDIZER) else 0
    return paths.count_processes(product.STANDARDIZER.gui_asset) > ours


def old_version_text():
    return tr('An older version of MP3 Standardizer is running. Wait until it finishes, close it and try again.')


def _busy_text():
    return tr('Files are being processed in another window. Wait until it finishes or stop it first.')


class Instance:
    """The only window of a data folder. Use acquire(), then serve()."""

    def __init__(self, lock):
        self.lock = lock
        self.key = os.urandom(16).hex()
        self.server = None
        self.requests = []          # [(command, args, answer dict, Event)] for the interface thread
        self._guard = threading.Lock()

    @classmethod
    def acquire(cls):
        """Become the owner. Returns None if another window owns this data folder."""
        os.makedirs(paths.app_data_dir(), exist_ok=True)
        lock = fs.FileLock(_path(product.current().instance_name + '.lock'))
        if not lock.acquire():
            return None
        instance = cls(lock)
        instance._listen()
        log_event('START')
        return instance

    def _listen(self):
        self.server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.server.bind(('127.0.0.1', 0))
        self.server.listen(8)
        info = {'pid': os.getpid(), 'port': self.server.getsockname()[1], 'key': self.key}
        tmp = _path(product.current().instance_name + '.json.tmp')
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
        with os.fdopen(os.open(tmp, flags, 0o600), 'w', encoding='utf-8') as f:
            json.dump(info, f)
        os.replace(tmp, _path(product.current().instance_name + '.json'))
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            try:
                client, _ = self.server.accept()
            except OSError:
                return  # closed
            threading.Thread(target=self._answer, args=(client,), daemon=True).start()

    def _answer(self, client):
        try:
            with client:
                client.settimeout(ANSWER_TIMEOUT)
                request = json.loads(client.makefile('r', encoding='utf-8').readline(65536))
                if request.get('key') != self.key:
                    return
                answer, done = {'ok': True, 'pid': os.getpid()}, threading.Event()
                with self._guard:
                    self.requests.append((request.get('command'), request.get('args') or [], answer, done))
                if not done.wait(ANSWER_TIMEOUT - 1):
                    answer = {'ok': False, 'pid': os.getpid()}  # the interface thread is stuck
                client.sendall((json.dumps(answer) + '\n').encode('utf-8'))
        except (OSError, ValueError, AttributeError):
            pass

    def take_requests(self):
        """Requests received since the last call; the interface thread calls this regularly."""
        with self._guard:
            taken, self.requests = self.requests, []
        return taken

    def close(self):
        if self.server is not None:
            self.server.close()
        fs.remove_quietly(_path(product.current().instance_name + '.json'))
        self.lock.release()
        log_event('EXIT')


def _owner():
    try:
        with open(_path(product.current().instance_name + '.json'), encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def send(command, args=(), wait=ANSWER_TIMEOUT):
    """Send a command to the owner. Returns its answer, or None if it does not respond."""
    deadline = time.monotonic() + wait
    while True:
        owner = _owner()  # the owner may be just starting: read its address again
        try:
            with socket.create_connection(('127.0.0.1', owner['port']), timeout=2) as client:
                client.settimeout(ANSWER_TIMEOUT)
                message = {'key': owner['key'], 'command': command, 'args': list(args)}
                client.sendall((json.dumps(message) + '\n').encode('utf-8'))
                answer = json.loads(client.makefile('r', encoding='utf-8').readline())
                return answer if answer.get('ok') else None
        except (OSError, ValueError, KeyError, TypeError):
            if time.monotonic() >= deadline:
                return None
            time.sleep(0.2)


def is_running(program=None):
    """True if a window of this (or the given) program owns the data folder right now."""
    name = (program or product.current()).instance_name
    path = _path(name + '.lock')
    if not os.path.exists(path):
        return False
    lock = fs.FileLock(path)
    try:
        if not lock.acquire():
            return True
        lock.release()
    except OSError:
        pass
    return False


def status():
    """Information for `doctor`: the owner, its window and who holds the locks."""
    if not is_running():
        return {'running': False}
    answer = send('status', wait=1.0)
    return {'running': True, 'pid': _owner().get('pid'), 'responding': answer is not None,
            'window': (answer or {}).get('window', ''), 'processing': (answer or {}).get('processing')}


def owner_pid():
    return _owner().get('pid')


def terminate_owner():
    """Force the unresponsive owner to end. Call only after the user has agreed."""
    pid = owner_pid()
    if not pid or not is_running():
        return
    log_event('TERMINATE', target=pid)
    os.kill(int(pid), getattr(signal, 'SIGKILL', signal.SIGTERM))
    deadline = time.monotonic() + 10
    while is_running() and time.monotonic() < deadline:
        time.sleep(0.2)
