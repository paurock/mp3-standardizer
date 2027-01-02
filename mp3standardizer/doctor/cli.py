# -*- coding: utf-8 -*-
"""Command line of Mixxx DB Doctor: mp3doctor.

Commands:
  check         check the log, the files and the Mixxx database; changes nothing
  heal          the same check, then the repair with --apply
  info          show the version, platform and paths
  gui           open the window

Exit codes are the same as in mp3std (see mp3standardizer.cli).
"""
import argparse
import sys

from ..cli import add_heal_options, cmd_doctor, cmd_heal
from ..cli_common import EXIT_ERROR, EXIT_OK, add_global_options, add_json_option, finish_parser, run_cli
from ..core import product
from ..i18n import tr


def cmd_gui(_args):
    try:
        import tkinter  # noqa: F401
    except ImportError:
        print(tr('Tkinter is not installed, so the window is unavailable. Use the check and heal commands.'),
              file=sys.stderr)
        return EXIT_ERROR
    from ..ui.doctor_app import run_gui
    run_gui()
    return EXIT_OK


def build_parser():
    parser = argparse.ArgumentParser(
        prog='mixxxdoctor',
        description=tr('Mixxx DB Doctor: checks that the Mixxx database matches the files on the disk and '
                       'repairs it. Cues, playlists, rating and history are kept.'))
    add_global_options(parser)
    commands = parser.add_subparsers(dest='command', metavar=tr('COMMAND'))

    command = commands.add_parser('check', help=tr('check the database and the files, change nothing'))
    add_heal_options(command)
    command.set_defaults(func=cmd_heal, apply=False, yes=False)

    command = commands.add_parser('heal', help=tr('check and repair'))
    add_heal_options(command, can_apply=True)
    command.set_defaults(func=cmd_heal)

    command = commands.add_parser('info', aliases=['doctor'],
                                  help=tr('show the version, the platform and the detected paths'))
    add_json_option(command)
    command.set_defaults(func=cmd_doctor)

    command = commands.add_parser('gui', help=tr('open the window (the interface currently targets Windows)'))
    command.set_defaults(func=cmd_gui)

    finish_parser(commands)
    return parser


def main(argv=None):
    product.activate(product.DOCTOR)
    return run_cli(build_parser, argv)
