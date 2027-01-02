# -*- coding: utf-8 -*-
"""Command-line code shared by mp3std and mp3rename.

Must not import the Mixxx modules (core.mixxx, core.updater, core.pipeline):
the standalone renamer is built without them.
"""
import argparse
import json
import os
import sys

from . import __version__, i18n
from .core import product
from .core import selfupdate as su
from .core import standardize as sd
from .core.files import collect_selected_mp3s, common_folder
from .core.library import NullLibrary
from .core.session import RunInterrupted, unfinished_sessions
from .i18n import tr

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2
EXIT_WARNINGS = 3


# --------------------------------------------------------------------------- common


def setup_stdout():
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, 'reconfigure'):
            try:
                stream.reconfigure(encoding='utf-8', errors='replace')
            except Exception:
                pass


def print_json(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=2, default=str))


def stderr_log(msg):
    print(msg, file=sys.stderr)


def log_fn(json_mode):
    """With --json the log goes to stderr so that stdout stays clean JSON."""
    return stderr_log if json_mode else print


def split_targets(targets):
    folders, files = [], []
    for t in targets or []:
        t = str(t).strip().strip('"')
        if not t:
            continue
        if os.path.isdir(t):
            folders.append(os.path.abspath(t))
        elif os.path.isfile(t):
            files.append(os.path.abspath(t))
    return folders, files


def confirm(question, yes_flag):
    """Ask for confirmation. Without a terminal and without --yes the answer is no (False)."""
    if yes_flag:
        return True
    if not sys.stdin or not sys.stdin.isatty():
        print(tr('Confirmation required: use --yes for non-interactive mode.'), file=sys.stderr)
        return False
    try:
        answer = input(question + ' [y/N] ').strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        return False
    return answer in ('y', 'yes', 'д', 'да', tr('yes').lower())


def conflict_resolver(mode):
    def resolve(_ctx):
        if mode == 'skip':
            return {'action': 'skip'}
        return {'action': 'keep_both'}
    return resolve


def maybe_check_updates(args):
    """Check for updates at startup (if enabled)."""
    if getattr(args, 'no_update_check', False):
        return
    if not su.should_check(disabled=getattr(args, 'no_update_check', False)):
        return
    if not su.auto_check_enabled():
        return
    try:
        info = su.check_update(timeout=su.STARTUP_TIMEOUT)
    except Exception:  # not critical, the application keeps working
        return
    finally:
        su.record_check()
    # In JSON mode stdout must contain JSON only.
    if getattr(args, 'json', False) or not info.get('available'):
        return
    print()
    print('=' * 60)
    print(tr('Update available: {latest} (current version: {current})',
             latest=info['latest'], current=info['current']))
    print(tr('Link: {html_url}', html_url=info['html_url']))
    print('=' * 60)
    print(tr('Updating before the next launch is recommended.'))
    print(tr('You can run: {command} --check-updates', command=product.current().command))
    print(tr('To turn this off: {command} --no-update-check', command=product.current().command))
    print()


def cmd_check_updates(args):
    """Check for updates and exit (non-interactive)."""
    info = su.check_update(timeout=su.CHECK_TIMEOUT)
    if getattr(args, 'json', False):
        print_json(info)
    elif info.get('error'):
        print(tr('Could not check for updates: {error}', error=info['error']), file=sys.stderr)
    elif info.get('available'):
        print(tr('Update available: {latest} (current version: {current})',
                 latest=info['latest'], current=info['current']))
        print(tr('Release page: {html_url}', html_url=info['html_url']))
    else:
        print(tr('You have the latest version: {current}', current=info['current']))
    return EXIT_OK if not info.get('error') else EXIT_ERROR


# --------------------------------------------------------------------------- standardize


def aggregate_std(summaries):
    keys = ('total', 'updated', 'skipped', 'check', 'errors', 'merged', 'later')
    total = {k: sum(int(s.get(k, 0) or 0) for s in summaries) for k in keys}
    total['folders'] = len(summaries)
    total['runs'] = [{k: v for k, v in s.items() if k != 'records'} for s in summaries]
    total['records'] = [r for s in summaries for r in (s.get('records') or [])]
    return total


def std_exit_code(summary):
    if summary.get('errors', 0):
        return EXIT_ERROR
    if summary.get('check', 0):
        return EXIT_WARNINGS
    return EXIT_OK


def cmd_standardize(args, library_factory=NullLibrary):
    folders, files = split_targets(args.paths)
    if not folders and not files:
        print(tr('Specify a folder with MP3 files or one or more MP3 files.'), file=sys.stderr)
        return EXIT_USAGE
    resolver = conflict_resolver(args.on_conflict)
    kwargs = dict(recursive=args.recursive, number=args.number, online=not args.no_online,
                  preview=args.preview, log=log_fn(args.json), conflict_resolver=resolver,
                  prefer_cued=getattr(args, 'prefer_cued', False), prefer_bitrate=args.prefer_bitrate,
                  fix_translit=args.fix_translit,
                  skip_processed=not args.reprocess,
                  session_meta={'kind': 'standardize', 'on_conflict': args.on_conflict})
    summaries = []
    try:
        for folder in folders:
            summaries.append(sd.process_folder(folder, library=library_factory(), **kwargs))
        if files:
            mp3s = collect_selected_mp3s(files)
            if not mp3s:
                if not summaries:
                    print(tr('There are no MP3 files among the given files.'), file=sys.stderr)
                    return EXIT_USAGE
            else:
                summaries.append(sd.process_folder(common_folder(mp3s), files=mp3s,
                                                   library=library_factory(), **kwargs))
    except SystemExit as ex:
        return report_stop(ex)
    return print_std_result(args, aggregate_std(summaries))


def format_instance(info):
    """Line of `doctor` about the open window."""
    if not info['running']:
        return tr('Open window:      none')
    if not info['responding']:
        return tr('Open window:      process {pid}, does not respond', pid=info['pid'])
    return tr('Open window:      process {pid}, {window}, {state}', pid=info['pid'], window=info['window'],
              state=tr('processing files') if info['processing'] else tr('idle'))


def report_stop(ex):
    """Print why the run stopped and, if it can be continued, how to do that."""
    print(str(ex), file=sys.stderr)
    if isinstance(ex, RunInterrupted):
        print(tr('To continue the interrupted run: {command} resume', command=product.current().command),
              file=sys.stderr)
    return EXIT_ERROR


def print_std_result(args, total):
    if args.json:
        print_json(total)
    else:
        print('=' * 60)
        print(tr('Total: processed {updated}, already standard {skipped}, need review {check}, '
                 'merged {merged}, errors {errors}',
                 updated=total['updated'], skipped=total['skipped'], check=total['check'],
                 merged=total['merged'], errors=total['errors']))
        if total.get('later'):
            print(tr('Left for later: {later}. Continue the run to process these files again.', later=total['later']))
        if getattr(args, 'preview', False):
            print(tr('This was a preview: files and tags were not changed.'))
    return std_exit_code(total)


# --------------------------------------------------------------------------- resume


def cmd_resume(args, library_factory=NullLibrary, resume_pipeline=None):
    """Continue, list or discard interrupted runs."""
    sessions = unfinished_sessions()
    if args.list or args.discard:
        if args.json:
            print_json([{'started': s.start.get('started'), 'folder': s.folder, 'done': len(s.done),
                         'total': len(s.files)} for s in sessions])
        elif not sessions:
            print(tr('There are no interrupted runs.'))
        else:
            for number, session in enumerate(sessions, 1):
                print(f'{number}. {session.describe()}')
        if args.discard and sessions:
            if not confirm(tr('Forget these runs? Files that are already renamed stay renamed.'), args.yes):
                return EXIT_USAGE
            if not all([session.discard() for session in sessions]):
                print(tr('A run is being continued in another window, so it was kept.'), file=sys.stderr)
                return EXIT_ERROR
        return EXIT_OK
    if not sessions:
        if args.json:
            print_json({'resumed': False})
        else:
            print(tr('There are no interrupted runs.'))
        return EXIT_OK
    session = sessions[0]
    resolver = conflict_resolver(session.meta.get('on_conflict') or 'keep-both')
    if session.meta.get('kind') == 'pipeline' and resume_pipeline:
        return resume_pipeline(args, session, resolver)
    try:
        summary = sd.process_folder(session.folder, session=session, library=library_factory(),
                                    log=log_fn(args.json), conflict_resolver=resolver)
    except SystemExit as ex:
        return report_stop(ex)
    return print_std_result(args, aggregate_std([summary]))


# --------------------------------------------------------------------------- argument parsing


def add_global_options(parser):
    parser.add_argument('--version', action='version', version=f'%(prog)s {__version__}')
    parser.add_argument('--lang', default='', metavar='CODE',
                        help=tr('interface language: {languages}',
                                languages=', '.join(code for code, _ in i18n.available_languages())))
    parser.add_argument('--check-updates', action='store_true', help=tr('check for an update and exit'))
    parser.add_argument('--no-update-check', action='store_true',
                        help=tr('turn off the automatic update check at startup'))
    parser.add_argument('--json', action='store_true', default=False,
                        help=tr('print the result as JSON (for --check-updates and commands)'))


def add_json_option(parser):
    parser.add_argument('--json', action='store_true', default=argparse.SUPPRESS,
                        help=tr('print the summary as JSON'))


def add_standardize_options(parser):
    """Options shared by every command that standardizes files."""
    parser.add_argument('paths', nargs='+', help=tr('folder with MP3 files and/or MP3 files'))
    parser.add_argument('--recursive', action='store_true', help=tr('include subfolders (for a folder)'))
    parser.add_argument('--number', action='store_true',
                        help=tr('number files 10., 20., … by the time they were added'))
    parser.add_argument('--no-online', action='store_true',
                        help=tr('do not look up album/year/cover in Deezer and iTunes'))
    parser.add_argument('--preview', action='store_true',
                        help=tr('only show what would be done, change nothing'))
    parser.add_argument('--reprocess', action='store_true',
                        help=tr('process again the files that an earlier run has finished'))
    parser.add_argument('--on-conflict', choices=('keep-both', 'skip'), default='keep-both',
                        help=tr('what to do on a name conflict (default: keep both files)'))
    parser.add_argument('--fix-translit', action='store_true',
                        help=tr('write Russian names that are in Latin letters in Cyrillic (the spelling is taken from '
                                'music catalogs)'))
    parser.add_argument('--prefer-bitrate', action='store_true',
                        help=tr('on a conflict of two files of the same length, automatically keep the one with the '
                                'higher bitrate and delete the other one (if both have the same number of cues)'))
    add_json_option(parser)


def add_resume_command(subparsers, func):
    parser = subparsers.add_parser('resume', help=tr('continue an interrupted run from the same file'))
    parser.add_argument('--list', action='store_true', help=tr('only list the interrupted runs'))
    parser.add_argument('--discard', action='store_true', help=tr('forget the interrupted runs'))
    parser.add_argument('--yes', action='store_true', help=tr('do not ask for confirmation (for scripts)'))
    add_json_option(parser)
    parser.set_defaults(func=func)


def finish_parser(subparsers):
    # --no-update-check and --lang are accepted both before and after the command
    for parser in {id(p): p for p in subparsers.choices.values()}.values():  # an alias repeats its parser
        parser.add_argument('--no-update-check', action='store_true', default=argparse.SUPPRESS,
                            help=tr('turn off the automatic update check at startup'))
        parser.add_argument('--lang', default=argparse.SUPPRESS, metavar='CODE', help=argparse.SUPPRESS)


def run_cli(build_parser, argv=None):
    """Common main(): choose the language, parse the arguments, run the command."""
    setup_stdout()
    argv = list(sys.argv[1:] if argv is None else argv)
    # the language is needed before the parser is built, because help texts are translated
    early = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    early.add_argument('--lang', default='')
    i18n.init_language(early.parse_known_args(argv)[0].lang)
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, 'check_updates', False):
        return cmd_check_updates(args)
    if not getattr(args, 'func', None):
        parser.print_help()
        return EXIT_USAGE
    maybe_check_updates(args)
    try:
        return args.func(args)
    except KeyboardInterrupt:
        return report_stop(RunInterrupted(tr('Stopped. The run can be continued later from the same file.')))
