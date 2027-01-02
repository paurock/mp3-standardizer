# -*- coding: utf-8 -*-
"""Command line of MP3 Quality Checker: mp3quality.

Commands:
  scan          list the tracks with a low bitrate; --html saves a page with search links
  info          show the version, platform and paths
  gui           open the window

Nothing is changed in the files and in the Mixxx database. Exit codes are the same as in mp3std.
"""
import argparse
import os
import sys

from ..cli import cmd_doctor
from ..cli_common import EXIT_ERROR, EXIT_OK, EXIT_USAGE, add_global_options, add_json_option, finish_parser, \
    print_json, run_cli
from ..core import product, quality
from ..i18n import tr


def cmd_scan(args):
    for path in args.paths:
        if not os.path.exists(path):
            print(tr('Folder not found: {path}', path=path), file=sys.stderr)
            return EXIT_USAGE
    try:
        result = quality.scan(args.paths, args.below, args.db or None)
        if args.html:
            quality.save_web_page(result, os.path.abspath(args.html))
            result['html'] = os.path.abspath(args.html)
    except (RuntimeError, OSError) as ex:
        print(str(ex), file=sys.stderr)
        return EXIT_ERROR
    if args.json:
        print_json(result)
        return EXIT_OK
    for track in result['tracks']:
        print(f"{quality.quality_text(track):>9}  {' - '.join(filter(None, (track['artist'], track['title'])))}  ({track['path']})")
    print(quality.summary(result))
    for line in result['errors']:
        print('  ' + line)
    if args.html:
        print(tr('The web page is saved:\n{path}', path=result['html']))
    return EXIT_OK


def cmd_gui(_args):
    try:
        import tkinter  # noqa: F401
    except ImportError:
        print(tr('Tkinter is not installed, so the window is unavailable. Use the scan command.'), file=sys.stderr)
        return EXIT_ERROR
    from ..ui.quality_app import run_gui
    run_gui()
    return EXIT_OK


def build_parser():
    parser = argparse.ArgumentParser(
        prog='mp3quality',
        description=tr('MP3 Quality Checker: finds tracks with a low bitrate and makes a web page with a search link for '
                       'each of them. Changes nothing.'))
    add_global_options(parser)
    commands = parser.add_subparsers(dest='command', metavar=tr('COMMAND'))

    command = commands.add_parser('scan', help=tr('list the tracks with a low bitrate'))
    command.add_argument('paths', nargs='*', help=tr('folders or MP3 files (the Mixxx library if omitted)'))
    command.add_argument('--below', type=int, default=320, metavar='KBPS',
                         help=tr('list the files below this bitrate (320 by default)'))
    command.add_argument('--html', default='', metavar='FILE', help=tr('save a web page with search links'))
    command.add_argument('--db', default='', help=tr('path to mixxxdb.sqlite'))
    add_json_option(command)
    command.set_defaults(func=cmd_scan)

    command = commands.add_parser('info', aliases=['doctor'],
                                  help=tr('show the version, the platform and the detected paths'))
    add_json_option(command)
    command.set_defaults(func=cmd_doctor)

    command = commands.add_parser('gui', help=tr('open the window (the interface currently targets Windows)'))
    command.set_defaults(func=cmd_gui)

    finish_parser(commands)
    return parser


def main(argv=None):
    product.activate(product.QUALITY)
    return run_cli(build_parser, argv)
