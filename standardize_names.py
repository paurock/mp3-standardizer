#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Compatibility entry point of the first utility (MP3 name and tag standardization).

The code moved into the package:
  * core:   mp3standardizer.core.standardize (process_folder etc.);
  * window: mp3standardizer.ui.standardizer_app;
  * CLI:    mp3standardizer.cli (mp3std standardize ...).

Usage, same as before:
  pythonw standardize_names.py                 - window (GUI);
  python standardize_names.py "FOLDER" --cli   - console mode;
      [--recursive] [--number] [--no-online] [--preview]

New way (the same on every OS, no window):
  python -m mp3standardizer standardize "FOLDER" --no-online
"""
import sys

from mp3standardizer import __version__
from mp3standardizer.i18n import tr
from mp3standardizer.core.standardize import *  # noqa: F401,F403  (import compatibility)
from mp3standardizer.core import standardize as _standardize
from mp3standardizer.core.mixxx import MixxxLibrary


def process_folder(folder, **kwargs):
    """Old entry point: works with the Mixxx library, as it always did."""
    kwargs.setdefault('library', MixxxLibrary())
    return _standardize.process_folder(folder, **kwargs)


def run_gui(initial_folder=''):
    from mp3standardizer.ui.standardizer_app import run_gui as _run_gui
    return _run_gui(initial_folder, library_factory=MixxxLibrary)


def main(argv=None):
    import argparse
    from mp3standardizer import cli

    argv = list(sys.argv[1:] if argv is None else argv)
    ap = argparse.ArgumentParser(
        description=tr('Standardize names: bring MP3 names and tags to the standard (compatibility '
                       'wrapper; see mp3std standardize)'))
    ap.add_argument('folder', nargs='?', default='', help=tr('folder with MP3 files (a window '
                                                             'opens if omitted)'))
    ap.add_argument('--cli', action='store_true', help=tr('console mode without a window'))
    ap.add_argument('--recursive', action='store_true', help=tr('include subfolders'))
    ap.add_argument('--number', action='store_true', help=tr('number files 10., 20., … by the time '
                                                             'they were added'))
    ap.add_argument('--no-online', action='store_true', help=tr('do not look up album/year/cover '
                                                                'online'))
    ap.add_argument('--preview', action='store_true', help=tr('only show what would be done, '
                                                              'change nothing'))
    ap.add_argument('--on-conflict', choices=('keep-both', 'skip'), default=None,
                    help=tr('what to do on a name conflict (CLI)'))
    ap.add_argument('--version', action='version', version=f'%(prog)s {__version__}')
    args = ap.parse_args(argv)

    folder = args.folder.strip().strip('"')
    cli_mode = bool(args.cli or args.recursive or args.number or args.preview or args.on_conflict)
    if not cli_mode:
        # as before: no flags means the window (with the folder filled in, if given)
        run_gui(folder)
        return 0
    if not folder:
        ap.error(tr('a folder is required'))
    cli_argv = ['standardize', folder]
    if args.recursive:
        cli_argv.append('--recursive')
    if args.number:
        cli_argv.append('--number')
    if args.no_online:
        cli_argv.append('--no-online')
    if args.preview:
        cli_argv.append('--preview')
    if args.on_conflict:
        cli_argv += ['--on-conflict', args.on_conflict]
    return cli.main(cli_argv)


if __name__ == '__main__':
    sys.exit(main())
