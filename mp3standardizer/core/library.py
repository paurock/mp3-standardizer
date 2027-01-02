# -*- coding: utf-8 -*-
"""Music library interface used by the standardizer.

A DJ library knows its root folders and which files it contains. The full
program passes core.mixxx.MixxxLibrary. NullLibrary stands for "no DJ library":
files are simply renamed on disk.
"""


class NullLibrary:
    name = ''           # shown in conflict texts; empty means there is no library
    error = ''          # why the library cannot be used

    def check_ready(self):
        """Raise SystemExit if files must not be changed right now."""

    def check_still_ready(self):
        """Raise RunInterrupted if the run must stop, for example because Mixxx was started."""

    def roots(self):
        return []

    def is_in_library(self, _path):
        return False

    def get_track_full(self, path=None, loc_id=None):
        return None

    def close(self):
        pass
