# -*- coding: utf-8 -*-
"""Command line of the standalone renamer: mp3rename.

Commands:
  standardize   standardize MP3 names and tags (a whole folder or files)
  resume        continue, list or discard an interrupted run
  doctor        show the version, platform and paths
  gui           open the window

Exit codes are the same as in mp3std (see mp3standardizer.cli).
"""
import argparse
import sys

from .. import __version__
from ..cli_common import (EXIT_ERROR, EXIT_OK, add_global_options, add_json_option, add_resume_command,
                          add_standardize_options, cmd_resume, cmd_standardize, finish_parser, format_instance,
                          print_json, run_cli)
from ..core import instance, paths, product
from ..i18n import tr


def cmd_doctor(args):
    info = {
        'version': __version__,
        'python': sys.version.split()[0],
        'platform': sys.platform,
        'data_dir': paths.app_data_dir(),
        'settings': paths.settings_path(),
        'rename_log': paths.default_rename_log(),
        'instance': instance.status(),
    }
    if args.json:
        print_json(info)
    else:
        print(f"mp3rename {info['version']} — Python {info['python']} ({info['platform']})")
        print(tr('Data folder:      {data_dir}', data_dir=info['data_dir']))
        print(tr('Log:              {rename_log}', rename_log=info['rename_log']))
        print(format_instance(info['instance']))
    return EXIT_OK


def cmd_gui(args):
    try:
        import tkinter  # noqa: F401
    except ImportError:
        print(tr('Tkinter is not installed, so the window is unavailable. Use the standardize command.'),
              file=sys.stderr)
        return EXIT_ERROR
    from .app import run_gui
    run_gui(args.path)
    return EXIT_OK


def build_parser():
    parser = argparse.ArgumentParser(
        prog='mp3rename',
        description=tr('MP3 Renamer: standardizes MP3 names and tags on disk. It does not use or '
                       'change any DJ software database.'))
    add_global_options(parser)
    commands = parser.add_subparsers(dest='command', metavar=tr('COMMAND'))

    command = commands.add_parser('standardize', help=tr('standardize MP3 names and tags (folder or files)'))
    add_standardize_options(command)
    command.set_defaults(func=cmd_standardize)

    add_resume_command(commands, cmd_resume)

    command = commands.add_parser('doctor', help=tr('show the version, the platform and the detected paths'))
    add_json_option(command)
    command.set_defaults(func=cmd_doctor)

    command = commands.add_parser('gui', help=tr('open the window (the interface currently targets Windows)'))
    command.add_argument('--path', default='', help=tr('folder to open in the window'))
    command.set_defaults(func=cmd_gui)

    finish_parser(commands)
    return parser


def main(argv=None):
    product.activate(product.RENAMER)
    return run_cli(build_parser, argv)
