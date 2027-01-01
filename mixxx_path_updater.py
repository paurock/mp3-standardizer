#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Совместимая точка входа второй утилиты (обновление базы Mixxx).

Код переехал в пакет:
  * ядро:  mp3standardizer.core.updater (build_plan, apply_plan и т.д.);
  * окно:  mp3standardizer.ui.updater_app;
  * CLI:   mp3standardizer.cli (mp3std update-db ...).

Запуск как раньше:
  pythonw mixxx_path_updater.py              — окно;
  python mixxx_path_updater.py --cli         — предпросмотр в консоли;
  python mixxx_path_updater.py --cli --apply — применить (с бэкапом базы);
      [--db PATH] [--log PATH] [--backup-dir DIR] [--old-dupes-dir DIR]
      [--move-old] [--no-scan]

Новый способ (одинаков для всех ОС, без окна):
  python -m mp3standardizer update-db
  python -m mp3standardizer update-db --apply --yes
"""
import sys

from mp3standardizer import __version__
from mp3standardizer.core.updater import *  # noqa: F401,F403  (совместимость импорта)
from mp3standardizer.core.updater import apply_plan, build_plan  # noqa: F401


def run_gui():
    from mp3standardizer.ui.updater_app import run_gui as _run_gui
    return _run_gui()


def main(argv=None):
    import argparse
    from mp3standardizer import cli

    argv = list(sys.argv[1:] if argv is None else argv)
    ap = argparse.ArgumentParser(
        description='Обновить пути и метаданные в базе Mixxx по журналу стандартизации '
                    '(совместимая обёртка; см. mp3std update-db)')
    ap.add_argument('--cli', action='store_true', help='консольный режим')
    ap.add_argument('--apply', action='store_true', help='применить изменения (иначе только предпросмотр)')
    ap.add_argument('--yes', action='store_true', help='не спрашивать подтверждение (для скриптов)')
    ap.add_argument('--db', default='', help='путь к базе Mixxx (по умолчанию — реальная база)')
    ap.add_argument('--log', default='', help='путь к журналу переименований')
    ap.add_argument('--backup-dir', default='', help='папка для бэкапа базы')
    ap.add_argument('--old-dupes-dir', default='', help='папка для старых дубликатов')
    ap.add_argument('--move-old', action='store_true', help='перемещать старые дубликаты в папку старых файлов')
    ap.add_argument('--no-scan', action='store_true', help='не искать файл по всей библиотеке')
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
