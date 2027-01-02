# -*- coding: utf-8 -*-
"""Crash-safe run journal: lets an interrupted run continue from the same file.

Every run that changes files has its own <data>/sessions/<run id>.jsonl. It is
append-only and flushed to disk before each step:

  start   - file list and options of the run;
  intent  - what is about to be done to one file (written BEFORE the change);
  done    - the file is finished, with its result;
  stage   - all files are finished, the next stage (database update) remains.

The file is deleted when the run completes. A remaining journal means that the
run was interrupted: the program was closed, the computer lost power or the
disk became full. At most one intent can be open, because files are processed
one by one; process_folder() settles it when the run is resumed.
"""
import os
import time

from ..i18n import tr
from . import fsutil as fs
from . import paths


class RunInterrupted(SystemExit):
    """The run stopped safely between two steps and can be resumed."""


def sessions_dir():
    return os.path.join(paths.app_data_dir(), 'sessions')


class Session:
    def __init__(self, path):
        self.path = path
        self.lock = fs.FileLock(path + '.lock')
        self.start = {}
        self.done = {}          # index in start['files'] -> done entry
        self.intent = None      # open intent, if any
        self.stage = 'files'

    # ---- creating and loading ----

    @classmethod
    def create(cls, run_id, files, folder, options, report_dir, meta=None):
        folder_path = sessions_dir()
        os.makedirs(folder_path, exist_ok=True)
        session = cls(fs.unique_dest_path(folder_path, run_id + '.jsonl'))
        session.lock.acquire()
        session.start = {'type': 'start', 'run_id': run_id, 'started': time.strftime('%Y-%m-%d %H:%M:%S'),
                         'folder': folder, 'files': list(files), 'options': dict(options),
                         'report_dir': report_dir, 'meta': dict(meta or {})}
        try:
            fs.append_jsonl(session.path, session.start)
        except OSError:
            session.discard()
            raise
        return session

    @classmethod
    def load(cls, path):
        """Read a journal. Returns None if it has no usable start entry."""
        session = cls(path)
        for entry in fs.load_jsonl(path):
            kind = entry.get('type')
            if kind == 'start':
                session.start = entry
            elif kind == 'intent':
                session.intent = entry
            elif kind == 'done':
                session.done[entry['index']] = entry
                session.intent = None
            elif kind == 'stage':
                session.stage = entry.get('stage', '')
        return session if session.start.get('files') else None

    # ---- properties ----

    @property
    def folder(self):
        return self.start.get('folder', '')

    @property
    def files(self):
        return self.start.get('files') or []

    @property
    def options(self):
        return self.start.get('options') or {}

    @property
    def meta(self):
        return self.start.get('meta') or {}

    def describe(self):
        return tr('{started}: {folder} ({done} of {total} files done)',
                  started=self.start.get('started', ''), folder=self.folder,
                  done=len(self.done) - len(self.left_for_later), total=len(self.files))

    # ---- journal entries ----

    def write_intent(self, entry):
        entry = dict(entry, type='intent')
        fs.append_jsonl(self.path, entry)
        self.intent = entry

    def write_done(self, index, records, renamed=None, removed=None, retry=False):
        """`retry` marks a file that is left for later: locked, unreadable or a postponed conflict."""
        entry = {'type': 'done', 'index': index, 'records': records}
        if retry:
            entry['retry'] = True
        if renamed:
            entry['renamed'] = renamed
        if removed:
            entry['removed'] = removed
        fs.append_jsonl(self.path, entry)
        self.done[index] = entry
        self.intent = None

    def write_stage(self, stage):
        fs.append_jsonl(self.path, {'type': 'stage', 'stage': stage})
        self.stage = stage

    @property
    def left_for_later(self):
        return [index for index, entry in self.done.items() if entry.get('retry')]

    def requeue(self):
        """Put the files that were left for later back into the queue."""
        for index in self.left_for_later:
            del self.done[index]

    # ---- lifetime ----

    def finish(self):
        """The run is complete: forget it, or keep it if some files were left for later."""
        if self.left_for_later:
            self.release()
        else:
            self.discard()

    def acquire(self):
        return self.lock.stream is not None or self.lock.acquire()

    def release(self):
        self.lock.release()

    def discard(self):
        """Forget the run. Returns False if another window is continuing it right now."""
        try:
            if not self.acquire():
                return False
        except OSError:
            pass  # the folder is unavailable: removing the files below will tell
        if self.intent:
            fs.remove_quietly(self.intent.get('tmp'))
        fs.remove_quietly(self.path)
        self.release()
        fs.remove_quietly(self.lock.path)
        return True


def unfinished_sessions():
    """Interrupted runs, newest first. Runs that are still working are left out."""
    folder = sessions_dir()
    try:
        names = sorted((n for n in os.listdir(folder) if n.endswith('.jsonl')), reverse=True)
    except OSError:
        return []
    found = []
    for name in names:
        session = Session.load(os.path.join(folder, name))
        try:
            probe = session or Session(os.path.join(folder, name))
            if not probe.acquire():
                continue
            probe.release()
        except OSError:
            continue
        if session is None:
            probe.discard()  # cut off while being created: no file was touched yet
        else:
            found.append(session)
    return found


def is_run_active():
    """True if a run is working right now in this or another window."""
    try:
        names = [n for n in os.listdir(sessions_dir()) if n.endswith('.jsonl')]
    except OSError:
        return False
    for name in names:
        lock = fs.FileLock(os.path.join(sessions_dir(), name + '.lock'))
        try:
            if not lock.acquire():
                return True
            lock.release()
        except OSError:
            continue
    return False
