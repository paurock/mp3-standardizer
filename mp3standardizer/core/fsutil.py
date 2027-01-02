# -*- coding: utf-8 -*-
"""Path normalization, the JSONL log and safe file operations."""
import errno
import json
import ntpath
import os
import posixpath
import shutil

from . import paths

# Errors after which continuing makes no sense: the disk is full, read-only or gone.
_FATAL_ERRNOS = {getattr(errno, name) for name in
                 ('ENOSPC', 'EDQUOT', 'EIO', 'EROFS', 'ENODEV', 'ENXIO') if hasattr(errno, name)}
# ERROR_WRITE_PROTECT, ERROR_NOT_READY, ERROR_HANDLE_DISK_FULL, ERROR_DISK_FULL,
# ERROR_DEVICE_NOT_CONNECTED
_FATAL_WINERRORS = {19, 21, 39, 112, 1167}

# Free space that must remain after a write.
SPACE_MARGIN = 2 * 1024 * 1024


def is_fatal_disk_error(error):
    """True for a full, read-only or disconnected disk (not for a single locked file)."""
    return (getattr(error, 'errno', None) in _FATAL_ERRNOS
            or getattr(error, 'winerror', None) in _FATAL_WINERRORS)


def require_space(folder, size):
    """Raise OSError(ENOSPC) before writing if `size` bytes do not fit in `folder`."""
    try:
        free = shutil.disk_usage(folder).free
    except OSError:
        return  # unknown (for example, a network drive): the write itself will tell
    if free < size + SPACE_MARGIN:
        raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC), folder)


def fsync_file(stream):
    """Flush file data to the disk; a file system without fsync is tolerated."""
    try:
        os.fsync(stream.fileno())
    except OSError as ex:
        if is_fatal_disk_error(ex):
            raise


def remove_quietly(path):
    try:
        if path:
            os.remove(path)
    except OSError:
        pass


def write_file_atomic(path, data, tmp):
    """Replace `path` with `data` through `tmp`: the old content stays intact until the end."""
    try:
        with open(tmp, 'wb') as f:
            f.write(data)
            f.flush()
            fsync_file(f)
        os.replace(tmp, path)
    except BaseException:
        remove_quietly(tmp)
        raise


TMP_PREFIX = '.mp3std_tmp_'


def temp_path_beside(path):
    """Temporary file name in the same folder: no other drive is ever filled."""
    return os.path.join(os.path.dirname(path), f'{TMP_PREFIX}{os.getpid()}_{os.urandom(4).hex()}')


def rename_file(src, dst):
    """Rename without replacing another file. Changing only the case of a name is allowed."""
    if os.path.exists(dst) and not os.path.samefile(src, dst):
        raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), dst)
    os.rename(src, dst)


class FileLock:
    """Lock between processes. The OS releases it even if the process is killed."""

    def __init__(self, path):
        self.path = path
        self.stream = None

    def acquire(self):
        stream = open(self.path, 'a+b')
        try:
            if os.name == 'nt':
                import msvcrt
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            stream.close()
            return False
        self.stream = stream
        return True

    def release(self):
        if self.stream is not None:
            self.stream.close()
            self.stream = None


def norm_key(path):
    """Normalize a path for comparison regardless of the OS the code runs on."""
    if not path:
        return ''
    value = str(path)
    drive, _ = ntpath.splitdrive(value)
    is_windows = bool(drive) or value.startswith('\\\\')
    if is_windows:
        return ntpath.normcase(ntpath.normpath(value)).replace('\\', '/')
    return posixpath.normpath(value)


def to_db_path(path):
    """Path in the format Mixxx stores: F:/... with forward slashes."""
    p = os.path.abspath(path).replace('\\', '/')
    if len(p) >= 2 and p[1] == ':':
        p = p[0].upper() + p[1:]
    return p


def from_db_path(path):
    """Convert a database path to a regular OS path."""
    return os.path.normpath(str(path))


def path_basename(path):
    return os.path.basename(str(path).replace('\\', '/').rstrip('/'))


def path_dirname(path):
    d = os.path.dirname(str(path).replace('\\', '/').rstrip('/'))
    return to_db_path(d) if d else ''


def is_under_root(path, root_key):
    k = norm_key(path)
    r = norm_key(root_key)
    if not r.endswith('/'):
        r += '/'
    return k == r.rstrip('/') or k.startswith(r)


def is_under_any_root(path, roots):
    return any(is_under_root(path, r) for r in roots or [])


def append_jsonl(path, obj):
    """Append one JSON line and flush it to disk.

    If a previous write was cut off by a crash or a full disk, the torn line is
    closed first so that it cannot damage the new one.
    """
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    line = json.dumps(obj, ensure_ascii=False, separators=(',', ':')) + '\n'
    with open(path, 'a+b') as f:
        if f.seek(0, os.SEEK_END) > 0:
            f.seek(-1, os.SEEK_END)
            if f.read(1) != b'\n':
                line = '\n' + line
        f.write(line.encode('utf-8'))
        f.flush()
        fsync_file(f)


def load_jsonl(path):
    out = []
    if not path or not os.path.isfile(path):
        return out
    with open(path, 'r', encoding='utf-8-sig', errors='replace') as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                o = json.loads(line)
            except Exception:
                continue
            if isinstance(o, dict):
                out.append(o)
    return out


def load_logs(log_path):
    """Entries of the rename log in the order of time, with those of MP3 Renamer if it was used.

    Unfinished steps of the other program are left out: it completes them itself.
    """
    entries = load_jsonl(log_path)
    others = paths.other_rename_logs(log_path) if log_path else []
    if not others:
        return entries
    timed, last = [], ''
    for entry in entries:
        last = max(last, str(entry.get('ts') or ''))  # keeps the order of the file
        timed.append((last, entry))
    for other in others:
        last = ''
        for entry in load_jsonl(other):
            last = max(last, str(entry.get('ts') or ''))
            if entry.get('status') != 'pending':
                timed.append((last, entry))
    return [entry for _, entry in sorted(timed, key=lambda item: item[0])]


def unique_dest_path(folder, filename):
    """Free name in a folder (for moving duplicates/merges)."""
    os.makedirs(folder, exist_ok=True)
    base, ext = os.path.splitext(filename)
    cand = os.path.join(folder, filename)
    k = 2
    while os.path.exists(cand):
        cand = os.path.join(folder, f'{base} ({k}){ext}')
        k += 1
    return cand


def move_file_to_folder(src, dst_folder):
    """Move a file to a folder (across drives this is copy + delete)."""
    dst = unique_dest_path(dst_folder, os.path.basename(src))
    shutil.move(src, dst)
    return dst
