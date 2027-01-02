# -*- coding: utf-8 -*-
"""Remaining time of a run.

Files finished by an earlier run are skipped in an instant, while the others take
seconds, so the average over all files says nothing. Only the files that need work are
counted, by the speed of the last ones. Waiting for an answer of the user is left out.
"""
import time
from collections import deque

from ..i18n import tr


class RunClock:
    WINDOW = 60         # files the speed is measured by
    MIN_FILES = 5
    MIN_SECONDS = 10

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.started = clock()
        self.waited = 0.0
        self.work_left = None
        self.points = deque(maxlen=self.WINDOW + 1)     # (working time, files left that need work)

    def _working_time(self):
        return self.clock() - self.started - self.waited

    def pause(self, seconds):
        """The program was waiting for the user this long."""
        self.waited += seconds

    def update(self, work_left):
        """Call before each file."""
        if work_left != self.work_left or not self.points:
            self.work_left = work_left
            self.points.append((self._working_time(), work_left))

    def elapsed(self):
        return self.clock() - self.started

    def seconds_per_file(self):
        """Speed of the last files, or None while it is too early to tell."""
        if not self.points:
            return None
        (first_time, first_left), (last_time, last_left) = self.points[0], self.points[-1]
        if first_left - last_left < self.MIN_FILES or last_time - first_time < self.MIN_SECONDS:
            return None
        return (last_time - first_time) / (first_left - last_left)

    def remaining(self):
        """Seconds left for the files, or None if unknown."""
        if self.work_left == 0:
            return 0
        pace = self.seconds_per_file()
        if pace is None:
            return None
        current = min(self._working_time() - self.points[-1][0], pace)  # already spent on this file
        return self.work_left * pace - current


def format_duration(seconds):
    minutes = int(seconds / 60 + 0.5)
    if minutes < 1:
        return tr('less than a minute')
    if minutes < 60:
        return tr('{minutes} min', minutes=minutes)
    return tr('{hours} h {minutes} min', hours=minutes // 60, minutes=minutes % 60)


def format_clock(clock):
    """Line for the window: time passed, left and in total."""
    passed, left = clock.elapsed(), clock.remaining()
    if left is None:
        return tr('Passed: {passed}. The remaining time is being estimated…', passed=format_duration(passed))
    if clock.work_left == 0:
        return tr('Passed: {passed}. Almost done.', passed=format_duration(passed))
    return tr('Passed: {passed}. Left: about {left} (about {total} in total).', passed=format_duration(passed),
              left=format_duration(left), total=format_duration(passed + left))
