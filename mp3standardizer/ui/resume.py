# -*- coding: utf-8 -*-
"""Question about a run that was interrupted (Tkinter)."""

from ..core.session import unfinished_sessions
from ..i18n import tr
from . import dialogs as messagebox


def ask_to_resume(root, pipeline=True):
    """Offer to continue the latest interrupted run.

    Returns the session to continue or None. "No" forgets the run, "Cancel"
    leaves the question for the next launch. With `pipeline=False` runs of the
    step-by-step window are left alone: they may still need their database stage.
    """
    for session in unfinished_sessions():
        if session.meta.get('kind') == 'pipeline' and not pipeline:
            continue
        answer = messagebox.askyesnocancel(
            tr('Interrupted run'),
            tr('The previous run was not finished:\n{run}\n\nContinue from the same file?\n\n'
               'Yes: continue. No: forget this run (renamed files stay renamed). '
               'Cancel: decide later.', run=session.describe()),
            parent=root)
        if answer:
            return session
        if answer is None:
            return None
        session.discard()
    return None


def ask_to_stop(root):
    """Confirm closing the window while files are being processed."""
    return messagebox.askyesno(
        tr('Processing'),
        tr('Files are being processed. Stop after the current file and close the window? '
           'The run can be continued at the next launch.'), parent=root)


def database_busy_text():
    return tr('Do not close this window and do not open Mixxx: the database is being updated. It can take '
              'several minutes.\n\nIf the power goes out or the program crashes, nothing is lost: the database '
              'stays as it was. Start the program again, click “Continue”, and open Mixxx only after that. '
              'If the window has not responded for more than 10 minutes, end the program in the Task Manager '
              'and do the same.')


def warn_database_busy(root):
    """The window cannot be closed now: the database is updated as a whole."""
    messagebox.showwarning(tr('The Mixxx database is being updated'), database_busy_text(), parent=root)
