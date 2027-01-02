#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Compatibility entry point of the second utility (Mixxx database update).

The code moved into the package:
  * core:   mp3standardizer.core.updater (build_plan, apply_plan, etc.);
  * window: mp3standardizer.ui.updater_app;
  * CLI:    mp3standardizer.cli (mp3std update-db ...).

Usage, same as before:
  pythonw mixxx_path_updater.py              - window;
  python mixxx_path_updater.py --cli         - preview in the console;
  python mixxx_path_updater.py --cli --apply - apply (with a database backup);
      [--db PATH] [--log PATH] [--backup-dir DIR] [--old-dupes-dir DIR]
      [--move-old] [--no-scan]

New way (the same on every OS, no window):
  python -m mp3standardizer update-db
  python -m mp3standardizer update-db --apply --yes
"""
import sys

from mp3standardizer import __version__
from mp3standardizer.i18n import tr
from mp3standardizer.core.updater import *  # noqa: F401,F403  (import compatibility)
from mp3standardizer.core.updater import apply_plan, build_plan  # noqa: F401


def run_gui():
    from mp3standardizer.ui.updater_app import run_gui as _run_gui
    return _run_gui()


def main(argv=None):
    import argparse
    from mp3standardizer import cli

    argv = list(sys.argv[1:] if argv is None else argv)
    ap = argparse.ArgumentParser(
        description=tr('Update paths and metadata in the Mixxx database from the standardization '
                       'log (compatibility wrapper; see mp3std update-db)'))
    ap.add_argument('--cli', action='store_true', help=tr('console mode'))
    ap.add_argument('--apply', action='store_true', help=tr('apply the changes (preview only '
                                                            'otherwise)'))
    ap.add_argument('--yes', action='store_true', help=tr('do not ask for confirmation (for '
                                                          'scripts)'))
    ap.add_argument('--db', default='', help=tr('path to the Mixxx database (default: the real '
                                                'database)'))
    ap.add_argument('--log', default='', help=tr('path to the rename log'))
    ap.add_argument('--backup-dir', default='', help=tr('folder for the database backup'))
    ap.add_argument('--old-dupes-dir', default='', help=tr('folder for old duplicates'))
    ap.add_argument('--move-old', action='store_true', help=tr('move old duplicates to the '
                                                               'old-files folder'))
    ap.add_argument('--no-scan', action='store_true', help=tr('do not search the whole library for '
                                                              'a file'))
    ap.add_argument('--version', action='version', version=f'%(prog)s {__version__}')
    args = ap.parse_args(argv)
    cli_mode = bool(args.cli or args.apply or args.yes or args.db or args.log or args.backup_dir
                    or args.old_dupes_dir or args.move_old or args.no_scan)
    if not cli_mode:
        run_gui()
        return 0
    cli_argv = ['update-db']
    if args.apply:
        cli_argv.append('--apply')
    if args.yes:
        cli_argv.append('--yes')
    if args.db:
        cli_argv += ['--db', args.db]
    if args.log:
        cli_argv += ['--log', args.log]
    if args.backup_dir:
        cli_argv += ['--backup-dir', args.backup_dir]
    if args.old_dupes_dir:
        cli_argv += ['--old-dupes-dir', args.old_dupes_dir]
    if args.move_old:
        cli_argv.append('--move-old')
    if args.no_scan:
        cli_argv.append('--no-scan')
    return cli.main(cli_argv)


if __name__ == '__main__':
    sys.exit(main())
