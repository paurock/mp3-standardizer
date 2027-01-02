# -*- coding: utf-8 -*-
"""Command line: mp3std / python -m mp3standardizer.

Works without a graphical interface on Windows, Linux and macOS (only
Python 3.8+ and the standard library are needed; Tkinter is not required).

Commands:
  standardize   standardize MP3 names and tags (a whole folder or files)
  update-db     update paths/metadata in the Mixxx database from the log (preview or --apply)
  run           pipeline: standardize the chosen tracks + (unless --no-db) update the database
  resume        continue, list or discard an interrupted run
  heal          repair the traces of an interrupted run and of a Mixxx rescan (preview or --apply)
  doctor        show the version, platform and detected paths (handy for bug reports)
  gui           open the window (the interface currently targets Windows)

Exit codes:
  0 - success;
  1 - error (file processing errors, database problems, etc.);
  2 - wrong arguments or a refused action (for example, no --yes without a terminal);
  3 - done, but with remarks (tracks to review, conflicts, warnings).
"""
import argparse
import os
import sys

from . import __version__
from .core import heal as healer
from .core import mixxx as mx
from .core import instance, paths, product
from .core import pipeline as pipe
from .core import updater as up
from .core import selfupdate as su  # noqa: F401  (used through this module by tests and scripts)
from .cli_common import (  # noqa: F401  (re-export)
    EXIT_ERROR, EXIT_OK, EXIT_USAGE, EXIT_WARNINGS, add_global_options, add_json_option,
    add_resume_command, add_standardize_options, cmd_check_updates, confirm, conflict_resolver,
    finish_parser, format_instance, log_fn, print_json, report_stop, run_cli, split_targets)
from . import cli_common
from .i18n import tr

# --------------------------------------------------------------------------- update-db


def cmd_update_db(args):
    db_path = args.db or mx.default_mixxx_db()
    log_path = args.log or mx.default_rename_log()
    if not args.json:
        print(tr('Database: {db_path}', db_path=db_path))
        print(tr('Log: {log_path}', log_path=log_path))
    if not os.path.isfile(db_path):
        print(tr('Mixxx database not found: {db_path}', db_path=db_path), file=sys.stderr)
        return EXIT_ERROR
    if not os.path.isfile(log_path):
        if args.json:
            print_json({'error': 'log_not_found', 'log': log_path, 'applied': False})
        else:
            print(tr('Rename log not found: nothing to update.'))
        return EXIT_OK
    try:
        plan = up.build_plan(db_path=db_path, log_path=log_path, scan_library=not args.no_scan)
    except Exception as ex:
        print(tr('Could not build the plan: {ex}', ex=ex), file=sys.stderr)
        return EXIT_ERROR
    counts = up.plan_counts(plan)
    if not args.json:
        print(up.format_plan(plan))
    result = None
    if args.apply:
        changes = up.plan_changes(plan)
        if changes == 0:
            if not args.json:
                print(tr('\nThe database needs no changes: nothing to apply.'))
        elif mx.is_mixxx_running() is not False:
            print(tr('Mixxx is running. Close Mixxx and try again.'), file=sys.stderr)
            return EXIT_ERROR
        elif not confirm(tr('Apply the changes to the Mixxx database ({changes})?', changes=changes), args.yes):
            return EXIT_USAGE
        else:
            try:
                result = up.apply_plan(plan, move_old=args.move_old,
                                       backup_dir=args.backup_dir or None,
                                       old_dupes_dir=args.old_dupes_dir or None,
                                       log=log_fn(args.json))
            except Exception as ex:
                print(tr('Could not apply the changes: {ex}', ex=ex), file=sys.stderr)
                return EXIT_ERROR
            if not args.json:
                print(up.format_apply_result(result))
    elif not args.json:
        print(tr('\nThis is a preview. Add --apply to apply the changes.'))
    if args.json:
        print_json({'counts': counts, 'applied': result is not None, 'result': result})
    code = EXIT_OK
    if counts.get('conflicts') or counts.get('not_found'):
        code = EXIT_WARNINGS
    if result and result.get('warnings'):
        code = EXIT_WARNINGS
    if result and result.get('integrity') not in ('ok', up.NOT_REQUIRED, None, ''):
        code = EXIT_WARNINGS
    return code


# --------------------------------------------------------------------------- run (pipeline)


def _collect_run_files(args):
    folders, files = split_targets(args.paths)
    mp3s = list(pipe.collect_selected_mp3s(files)) if files else []
    for folder in folders:
        mp3s.extend(pipe.collect_folder_mp3s(folder, recursive=args.recursive))
    # drop duplicates, keep the order
    seen = set()
    out = []
    for p in mp3s:
        k = os.path.normcase(p)
        if k not in seen:
            seen.add(k)
            out.append(p)
    return out


def cmd_run(args):
    files = _collect_run_files(args)
    if not files:
        print(tr('No MP3 files found. Specify a folder or files.'), file=sys.stderr)
        return EXIT_USAGE
    db_path = args.db or mx.default_mixxx_db()
    log_path = args.log or mx.default_rename_log()
    backup_dir = args.backup_dir or ''
    old_dupes_dir = args.old_dupes_dir or mx.default_old_dupes_dir()
    do_db = not args.no_db
    mx_state = mx.is_mixxx_running() if (do_db and not args.preview) else None
    if do_db and not args.preview and mx_state is not False:
        print(tr('Mixxx is running (or its state is unknown). Close Mixxx and try again.'), file=sys.stderr)
        return EXIT_ERROR
    if do_db and not args.preview and mx_state is False and not args.yes:
        msg = (tr('Tracks to process: {files_count}.\nAfter standardization the Mixxx database '
                  'will be updated:\n  {db_path}\nLog: {log_path}\n\nContinue?',
                  files_count=len(files), db_path=db_path, log_path=log_path))
        if not confirm(msg, False):
            return EXIT_USAGE
    try:
        payload = pipe.run_pipeline(
            files, do_db=do_db, number=args.number, online=not args.no_online,
            preview=args.preview, db_path=db_path, log_path=log_path,
            backup_dir=backup_dir, old_dupes_dir=old_dupes_dir,
            scan_library=not args.no_scan, move_old=args.move_old,
            log=log_fn(args.json), conflict_resolver=conflict_resolver(args.on_conflict),
            prefer_cued=args.prefer_cued, prefer_bitrate=args.prefer_bitrate, fix_translit=args.fix_translit,
            skip_processed=not args.reprocess, on_conflict=args.on_conflict)
    except SystemExit as ex:
        return report_stop(ex)
    return print_payload(args, payload)


def cmd_standardize(args):
    return cli_common.cmd_standardize(args, mx.MixxxLibrary)


def cmd_resume(args):
    return cli_common.cmd_resume(args, mx.MixxxLibrary, resume_pipeline)


def resume_pipeline(args, session, resolver):
    try:
        payload = pipe.run_pipeline([], session=session, log=log_fn(args.json), conflict_resolver=resolver)
    except SystemExit as ex:
        return report_stop(ex)
    return print_payload(args, payload)


def print_payload(args, payload):
    code = pipe.payload_exit_code(payload)
    if args.json:
        print_json({'payload': payload, 'exit_code': code})
    else:
        print('=' * 60)
        print(pipe.format_payload_summary(payload))
        if payload.get('std', {}).get('errors'):
            code = EXIT_ERROR
    return code


# --------------------------------------------------------------------------- heal


def _deep_progress(number, total):
    if number % 200 == 0 or number == total:
        print(f'  {number}/{total}', file=sys.stderr)


def cmd_heal(args):
    diagnosis = healer.diagnose(args.db or None, args.log or None, scan_library=not args.no_scan,
                                deep=args.deep, progress=None if args.json else _deep_progress)
    counts = healer.counts(diagnosis)
    result = None
    if not args.json:
        print(healer.format_diagnosis(diagnosis))
    if diagnosis['active']:
        if args.json:
            print_json({'error': 'run_is_active', 'applied': False})
        return EXIT_ERROR
    if args.apply and healer.can_heal(diagnosis):
        if counts['database_changes'] and mx.is_mixxx_running() is not False:
            print(tr('Mixxx is running (or its state is unknown). Close Mixxx and try again.'), file=sys.stderr)
            return EXIT_ERROR
        if not confirm(tr('Fix everything listed above?'), args.yes):
            return EXIT_USAGE
        result = healer.heal(diagnosis, log=log_fn(args.json))
        if not args.json:
            print('\n' + healer.format_result(result))
    elif not args.json and healer.can_heal(diagnosis):
        print('\n' + tr('Nothing was changed. To repair: {command} heal --apply', command=product.current().command))
    if args.json:
        print_json({'counts': counts, 'healthy': healer.is_healthy(diagnosis), 'applied': result is not None,
                    'db_error': diagnosis['db_error'], 'library': diagnosis['library'], 'result': result})
    if diagnosis['sessions'] and not args.json:
        # Mixxx DB Doctor repairs; the run itself is continued by the program that started it
        print('\n' + tr('To continue the interrupted run: {command} resume', command=product.STANDARDIZER.command))
    if result and result['db_error']:
        return EXIT_ERROR
    if any(counts[key] for key in ('manual', 'missing', 'offline', 'damaged')) or diagnosis['db_error'] \
            or (result and result['warnings']):
        return EXIT_WARNINGS
    return EXIT_OK


# --------------------------------------------------------------------------- doctor / gui


def _doctor_info():
    db = mx.default_mixxx_db()
    try:
        import tkinter  # noqa: F401
        tkinter_ok = True
    except Exception:
        tkinter_ok = False
    return {
        'version': __version__,
        'python': sys.version.split()[0],
        'platform': sys.platform,
        'executable': sys.executable,
        'data_dir': paths.app_data_dir(),
        'settings': paths.settings_path(),
        'rename_log': mx.default_rename_log(),
        'mixxx_db': db,
        'mixxx_db_exists': os.path.isfile(db),
        'db_backup_dir': mx.default_db_backup_dir(),
        'old_dupes_dir': mx.default_old_dupes_dir(),
        'mixxx_running': mx.is_mixxx_running(),
        'tkinter': tkinter_ok,
        'instance': instance.status(),
        'events_log': os.path.join(paths.app_data_dir(), 'events.log'),
    }


def cmd_doctor(args):
    info = _doctor_info()
    if args.json:
        print_json(info)
        return EXIT_OK
    print(f"{product.current().command} {info['version']} — Python {info['python']} ({info['platform']})")
    print(tr('Data folder:      {data_dir}', data_dir=info['data_dir']))
    print(tr('Log:              {rename_log}', rename_log=info['rename_log']))
    print(tr('Mixxx database:   {mixxx_db}', mixxx_db=info['mixxx_db']) + ('' if info['mixxx_db_exists'] else tr('  (not '
                                                                                         'found)')))
    if info['db_backup_dir']:
        print(tr('Database backups: {db_backup_dir}', db_backup_dir=info['db_backup_dir']))
    print(tr('Old duplicates:   {old_dupes_dir}', old_dupes_dir=info['old_dupes_dir']))
    st = info['mixxx_running']
    print(tr('Mixxx running:    {value}',
             value=tr('yes') if st is True else tr('unknown') if st is None else tr('no')))
    print(format_instance(info['instance']))
    print(f"Tkinter (GUI):  {tr('available') if info['tkinter'] else tr('no')}")
    return EXIT_OK


def cmd_gui(args):
    """Open a window, or show the one that is already open."""
    try:
        import tkinter  # noqa: F401
    except Exception:
        print(tr('Tkinter is not installed, so the window is unavailable. Use the standardize / '
                 'update-db / run commands.'),
              file=sys.stderr)
        return EXIT_ERROR
    if sys.platform != 'win32':
        print(tr('Note: the interface currently targets Windows (the theme and the file dialog are '
                 'Windows-specific; the light theme will be used). The command line works on any '
                 'OS.'), file=sys.stderr)
    target = args.target or 'pipeline'
    if target == 'pipeline':
        from .ui.pipeline_app import run_gui
        run_gui(paths=[args.path] if args.path else [])
    elif target == 'standardize':
        from .ui.standardizer_app import run_gui
        run_gui(args.path or '', library_factory=mx.MixxxLibrary)
    elif target == 'update-db':
        from .ui.updater_app import run_gui
        run_gui()
    else:
        print(tr('Unknown window: {target}', target=target), file=sys.stderr)
        return EXIT_USAGE
    return EXIT_OK


# --------------------------------------------------------------------------- argument parsing


def add_heal_options(p, can_apply=False):
    """Options of `mp3std heal`, `mixxxdoctor check` and `mixxxdoctor heal`."""
    if can_apply:
        p.add_argument('--apply', action='store_true', help=tr('apply the changes (preview otherwise)'))
        p.add_argument('--yes', action='store_true', help=tr('do not ask for confirmation (for scripts)'))
    p.add_argument('--deep', action='store_true', help=tr('also read every MP3 file to find damaged ones (slow)'))
    p.add_argument('--db', default='', help=tr('path to the Mixxx database'))
    p.add_argument('--log', default='', help=tr('path to the rename log'))
    p.add_argument('--no-scan', action='store_true', help=tr('do not search the whole library for a file'))
    add_json_option(p)


def build_parser():
    ap = argparse.ArgumentParser(
        prog='mp3std',
        description=tr('MP3 Standardizer + Mixxx Path Updater: standardizes MP3 names and tags and '
                       'safely updates the Mixxx database. The command line works without a window '
                       'or Tkinter.'))
    add_global_options(ap)
    sub = ap.add_subparsers(dest='command', metavar=tr('COMMAND'))

    # standardize
    p = sub.add_parser('standardize', help=tr('standardize MP3 names and tags (folder or files)'))
    add_standardize_options(p)
    p.add_argument('--prefer-cued', action='store_true',
                   help=tr('on a conflict, automatically keep the file with more Mixxx cues and delete the '
                           'other one'))
    p.set_defaults(func=cmd_standardize)

    # update-db
    p = sub.add_parser('update-db', help=tr('update paths and metadata in the Mixxx database from '
                                            'the log'))
    p.add_argument('--apply', action='store_true', help=tr('apply the changes (preview otherwise)'))
    p.add_argument('--yes', action='store_true', help=tr('do not ask for confirmation (for scripts)'))
    p.add_argument('--db', default='', help=tr('path to the Mixxx database (default: detected '
                                               'automatically)'))
    p.add_argument('--log', default='', help=tr('path to the rename log'))
    p.add_argument('--backup-dir', default='', help=tr('copy the database to this folder first (no copy by default)'))
    p.add_argument('--old-dupes-dir', default='', help=tr('folder for old duplicate files'))
    p.add_argument('--move-old', action='store_true', help=tr('move old duplicates to the '
                                                              'old-files folder'))
    p.add_argument('--no-scan', action='store_true', help=tr('do not search the whole library for '
                                                             'a file'))
    p.add_argument('--json', action='store_true', default=argparse.SUPPRESS, help=tr('print the '
                                                                                     'summary as '
                                                                                     'JSON'))
    p.set_defaults(func=cmd_update_db)

    # run
    p = sub.add_parser('run', help=tr('pipeline: standardization + Mixxx database update'))
    add_standardize_options(p)
    p.add_argument('--prefer-cued', action='store_true',
                   help=tr('on a conflict, automatically keep the file with more Mixxx cues and delete the '
                           'other one'))
    p.add_argument('--no-db', action='store_true', help=tr('do not update the Mixxx database'))
    p.add_argument('--yes', action='store_true', help=tr('do not ask for confirmation (for scripts)'))
    p.add_argument('--db', default='', help=tr('path to the Mixxx database'))
    p.add_argument('--log', default='', help=tr('path to the rename log'))
    p.add_argument('--backup-dir', default='', help=tr('copy the database to this folder first (no copy by default)'))
    p.add_argument('--old-dupes-dir', default='', help=tr('folder for old duplicate files'))
    p.add_argument('--move-old', action='store_true', help=tr('move old duplicates'))
    p.add_argument('--no-scan', action='store_true', help=tr('do not search the whole library for '
                                                             'a file'))
    p.set_defaults(func=cmd_run)

    # resume
    add_resume_command(sub, cmd_resume)

    # heal
    p = sub.add_parser('heal', aliases=['check-and-heal'],
                       help=tr('find and repair the traces of an interrupted run and of a Mixxx rescan'))
    add_heal_options(p, can_apply=True)
    p.set_defaults(func=cmd_heal)

    # doctor
    p = sub.add_parser('doctor', help=tr('show the version, the platform and the detected paths'))
    p.add_argument('--json', action='store_true', default=argparse.SUPPRESS, help=tr('print as JSON'))
    p.set_defaults(func=cmd_doctor)

    # gui
    p = sub.add_parser('gui', help=tr('open the window (the interface currently targets Windows)'))
    p.add_argument('target', nargs='?', default='pipeline',
                   choices=('pipeline', 'standardize', 'update-db'), help=tr('which window to open'))
    p.add_argument('--path', default='', help=tr('folder to open in the window'))
    p.set_defaults(func=cmd_gui)

    finish_parser(sub)
    return ap


def main(argv=None):
    product.activate(product.STANDARDIZER)
    return run_cli(build_parser, argv)
