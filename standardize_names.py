#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Совместимая точка входа первой утилиты (стандартизация имён и тегов MP3).

Код переехал в пакет:
  * ядро:  mp3standardizer.core.standardize (process_folder и т.д.);
  * окно:  mp3standardizer.ui.standardizer_app;
  * CLI:   mp3standardizer.cli (mp3std standardize ...).

Запуск как раньше:
  pythonw standardize_names.py                 — окно (GUI);
  python standardize_names.py "ПАПКА" --cli    — консольный режим;
      [--recursive] [--number] [--no-online] [--preview]

Новый способ (одинаков для всех ОС, без окна):
  python -m mp3standardizer standardize "ПАПКА" --no-online
"""
import sys

from mp3standardizer import __version__
from mp3standardizer.core.standardize import *  # noqa: F401,F403  (совместимость импорта)
from mp3standardizer.core.standardize import process_folder  # noqa: F401


def run_gui(initial_folder=''):
    from mp3standardizer.ui.standardizer_app import run_gui as _run_gui
    return _run_gui(initial_folder)


def main(argv=None):
    import argparse
    from mp3standardizer import cli

    argv = list(sys.argv[1:] if argv is None else argv)
    ap = argparse.ArgumentParser(
        description='Стандартизировать имена — приведение имён и тегов MP3 к стандарту '
                    '(совместимая обёртка; см. mp3std standardize)')
    ap.add_argument('folder', nargs='?', default='', help='папка с MP3 (если не указана — откроется окно)')
    ap.add_argument('--cli', action='store_true', help='консольный режим без окна')
    ap.add_argument('--recursive', action='store_true', help='включая подпапки')
    ap.add_argument('--number', action='store_true', help='нумеровать файлы 10., 20., … по времени добавления')
    ap.add_argument('--no-online', action='store_true', help='не искать альбом/год/обложку в сети')
    ap.add_argument('--preview', action='store_true', help='только показать, ничего не менять')
    ap.add_argument('--on-conflict', choices=('keep-both', 'skip'), default=None,
                    help='что делать при конфликте имён (CLI)')
    ap.add_argument('--version', action='version', version=f'%(prog)s {__version__}')
    args = ap.parse_args(argv)

    folder = args.folder.strip().strip('"')
    cli_mode = bool(args.cli or args.recursive or args.number or args.preview or args.on_conflict)
    if not cli_mode:
        # как раньше: без ключей — окно (с заполненной папкой, если она передана)
        run_gui(folder)
        return 0
    if not folder:
        ap.error('нужно указать папку')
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
