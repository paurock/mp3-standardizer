# -*- coding: utf-8 -*-
"""Командная строка: mp3std / python -m mp3standardizer.

Работает без графического интерфейса на Windows, Linux и macOS (нужен только
Python 3.8+ и стандартная библиотека; Tkinter не требуется).

Команды:
  standardize   стандартизировать имена и теги MP3 (папка целиком или файлы)
  update-db     обновить пути/метаданные в базе Mixxx по журналу (предпросмотр или --apply)
  run           пайплайн: стандартизация выбранных треков + (без --no-db) обновление базы
  doctor        показать версию, платформу и найденные пути (удобно для отчётов об ошибках)
  gui           открыть окно (интерфейс сейчас Windows-ориентированный)

Коды возврата:
  0 — успех;
  1 — ошибка (ошибки обработки файлов, проблема с базой и т.п.);
  2 — неверные аргументы или действие отклонено (например, нет --yes без терминала);
  3 — выполнено, но есть замечания (треки на проверку, конфликты, предупреждения).
"""
import argparse
import json
import os
import sys

from . import __version__
from .core import mixxx as mx
from .core import paths
from .core import pipeline as pipe
from .core import standardize as sd
from .core import updater as up
from .core import selfupdate as su

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2
EXIT_WARNINGS = 3


# --------------------------------------------------------------------------- общее


def _setup_stdout():
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, 'reconfigure'):
            try:
                stream.reconfigure(encoding='utf-8', errors='replace')
            except Exception:
                pass


def _print_json(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=2, default=str))


def _stderr_log(msg):
    print(msg, file=sys.stderr)


def _log_fn(json_mode):
    """В режиме --json журнал идёт в stderr, чтобы stdout оставался чистым JSON."""
    return _stderr_log if json_mode else print


def _split_targets(targets):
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


def _confirm(question, yes_flag):
    """Спросить подтверждение. Без терминала и без --yes — отказ (False)."""
    if yes_flag:
        return True
    if not sys.stdin or not sys.stdin.isatty():
        print('Нужно подтверждение: запустите с ключом --yes для неинтерактивного режима.', file=sys.stderr)
        return False
    try:
        answer = input(question + ' [y/N] ').strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        return False
    return answer in ('y', 'yes', 'д', 'да')


def _conflict_resolver(mode):
    def resolve(_ctx):
        if mode == 'skip':
            return {'action': 'skip'}
        return {'action': 'keep_both'}
    return resolve


def _stdlib_ok():
    return True


def _maybe_check_updates(args):
    """Выполнить проверку обновления при запуске (если включено)."""
    if getattr(args, 'no_update_check', False):
        return
    if not su.should_check(disabled=getattr(args, 'no_update_check', False)):
        return
    if not su.auto_check_enabled():
        return
    try:
        info = su.check_update(timeout=su.STARTUP_TIMEOUT)
    except Exception:  # не критично, приложение продолжает работу
        return
    finally:
        su.record_check()
    # В JSON-режиме stdout должен содержать только JSON.
    if getattr(args, 'json', False) or not info.get('available'):
        return
    print()
    print('=' * 60)
    print(f'Доступно обновление: {info["latest"]} (текущая версия: {info["current"]})')
    print(f'Ссылка: {info["html_url"]}')
    print('=' * 60)
    print('Рекомендуется обновить перед следующим запуском.')
    print('Можно запустить: mp3std --check-updates')
    print('Для отключения: mp3std --no-update-check')
    print()


def cmd_check_updates(args):
    """Проверить обновления и завершить работу (неинтерактивно)."""
    info = su.check_update(timeout=su.CHECK_TIMEOUT)
    if getattr(args, 'json', False):
        _print_json(info)
    elif info.get('error'):
        print(f"Не удалось проверить обновления: {info['error']}", file=sys.stderr)
    elif info.get('available'):
        print(f"Доступно обновление: {info['latest']} (текущая версия: {info['current']})")
        print(f"Страница релиза: {info['html_url']}")
    else:
        print(f"Установлена последняя версия: {info['current']}")
    return EXIT_OK if not info.get('error') else EXIT_ERROR


# --------------------------------------------------------------------------- standardize


def _aggregate_std(summaries):
    keys = ('total', 'updated', 'skipped', 'check', 'errors', 'merged')
    total = {k: sum(int(s.get(k, 0) or 0) for s in summaries) for k in keys}
    total['folders'] = len(summaries)
    total['runs'] = [{k: v for k, v in s.items() if k != 'records'} for s in summaries]
    total['records'] = [r for s in summaries for r in (s.get('records') or [])]
    return total


def _std_exit_code(summary):
    if summary.get('errors', 0):
        return EXIT_ERROR
    if summary.get('check', 0):
        return EXIT_WARNINGS
    return EXIT_OK


def cmd_standardize(args):
    folders, files = _split_targets(args.paths)
    if not folders and not files:
        print('Укажите папку с MP3 или один/несколько MP3-файлов.', file=sys.stderr)
        return EXIT_USAGE
    resolver = _conflict_resolver(args.on_conflict)
    kwargs = dict(recursive=args.recursive, number=args.number, online=not args.no_online,
                  preview=args.preview, log=_log_fn(args.json), conflict_resolver=resolver,
                  prefer_cued=args.prefer_cued)
    summaries = []
    try:
        for folder in folders:
            summaries.append(sd.process_folder(folder, **kwargs))
        if files:
            mp3s = pipe.collect_selected_mp3s(files)
            if not mp3s:
                if not summaries:
                    print('Среди указанных файлов нет MP3.', file=sys.stderr)
                    return EXIT_USAGE
            else:
                summaries.append(sd.process_folder(pipe.common_folder(mp3s), files=mp3s, **kwargs))
    except SystemExit as ex:
        print(str(ex), file=sys.stderr)
        return EXIT_ERROR
    total = _aggregate_std(summaries)
    if args.json:
        _print_json(total)
    else:
        print('=' * 60)
        print(f"Итого: обработано {total['updated']}, уже по стандарту {total['skipped']}, "
              f"требуют проверки {total['check']}, слито {total['merged']}, ошибок {total['errors']}")
        if args.preview:
            print('Это предпросмотр: файлы и теги не изменены.')
    return _std_exit_code(total)


# --------------------------------------------------------------------------- update-db


def cmd_update_db(args):
    db_path = args.db or mx.default_mixxx_db()
    log_path = args.log or mx.default_rename_log()
    if not args.json:
        print(f'База: {db_path}')
        print(f'Журнал: {log_path}')
    if not os.path.isfile(db_path):
        print(f'База Mixxx не найдена: {db_path}', file=sys.stderr)
        return EXIT_ERROR
    if not os.path.isfile(log_path):
        if args.json:
            _print_json({'error': 'log_not_found', 'log': log_path, 'applied': False})
        else:
            print('Журнал переименований не найден — обновлять нечего.')
        return EXIT_OK
    try:
        plan = up.build_plan(db_path=db_path, log_path=log_path, scan_library=not args.no_scan)
    except Exception as ex:
        print(f'Ошибка построения плана: {ex}', file=sys.stderr)
        return EXIT_ERROR
    counts = up.plan_counts(plan)
    if not args.json:
        print(up.format_plan(plan))
    result = None
    if args.apply:
        changes = (counts['update'] + counts['metadata'] + counts['delete_merged']
                   + counts['delete_auto_duplicate'])
        if changes == 0:
            if not args.json:
                print('\nИзменений в базе не требуется — применять нечего.')
        elif mx.is_mixxx_running() is not False:
            print('Mixxx запущен. Закройте Mixxx и повторите.', file=sys.stderr)
            return EXIT_ERROR
        elif not _confirm(f'Применить изменения к базе Mixxx ({changes})?', args.yes):
            return EXIT_USAGE
        else:
            try:
                result = up.apply_plan(plan, move_old=args.move_old,
                                       backup_dir=args.backup_dir or None,
                                       old_dupes_dir=args.old_dupes_dir or None,
                                       log=_log_fn(args.json))
            except Exception as ex:
                print(f'Ошибка применения: {ex}', file=sys.stderr)
                return EXIT_ERROR
            if not args.json:
                print(up.format_apply_result(result))
    elif not args.json:
        print('\nЭто предпросмотр. Для применения добавьте --apply.')
    if args.json:
        _print_json({'counts': counts, 'applied': result is not None, 'result': result})
    code = EXIT_OK
    if counts.get('conflicts') or counts.get('not_found'):
        code = EXIT_WARNINGS
    if result and result.get('warnings'):
        code = EXIT_WARNINGS
    if result and result.get('integrity') not in ('ok', 'не требовалось', None, ''):
        code = EXIT_WARNINGS
    return code


# --------------------------------------------------------------------------- run (пайплайн)


def _collect_run_files(args):
    folders, files = _split_targets(args.paths)
    mp3s = list(pipe.collect_selected_mp3s(files)) if files else []
    for folder in folders:
        mp3s.extend(pipe.collect_folder_mp3s(folder, recursive=args.recursive))
    # убрать дубликаты, сохранив порядок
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
        print('Не найдено ни одного MP3. Укажите папку или файлы.', file=sys.stderr)
        return EXIT_USAGE
    db_path = args.db or mx.default_mixxx_db()
    log_path = args.log or mx.default_rename_log()
    backup_dir = args.backup_dir or mx.default_db_backup_dir()
    old_dupes_dir = args.old_dupes_dir or mx.default_old_dupes_dir()
    do_db = not args.no_db
    mx_state = mx.is_mixxx_running() if (do_db and not args.preview) else None
    if do_db and not args.preview and mx_state is not False:
        print('Mixxx запущен (или состояние не определено). Закройте Mixxx и повторите.', file=sys.stderr)
        return EXIT_ERROR
    if do_db and not args.preview and mx_state is False and not args.yes:
        msg = (f'Будет обработано треков: {len(files)}.\n'
               f'После стандартизации база Mixxx будет обновлена:\n  {db_path}\n'
               f'Журнал: {log_path}\nБэкап базы: {backup_dir}\n\nПродолжить?')
        if not _confirm(msg, False):
            return EXIT_USAGE
    try:
        payload = pipe.run_pipeline(
            files, do_db=do_db, number=args.number, online=not args.no_online,
            preview=args.preview, db_path=db_path, log_path=log_path,
            backup_dir=backup_dir, old_dupes_dir=old_dupes_dir,
            scan_library=not args.no_scan, move_old=args.move_old,
            log=_log_fn(args.json), conflict_resolver=_conflict_resolver(args.on_conflict),
            prefer_cued=args.prefer_cued)
    except SystemExit as ex:
        print(str(ex), file=sys.stderr)
        return EXIT_ERROR
    code = pipe.payload_exit_code(payload)
    if args.json:
        _print_json({'payload': payload, 'exit_code': code})
    else:
        print('=' * 60)
        print(pipe.format_payload_summary(payload))
        if payload.get('std', {}).get('errors'):
            code = EXIT_ERROR
    return code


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
    }


def cmd_doctor(args):
    info = _doctor_info()
    if args.json:
        _print_json(info)
        return EXIT_OK
    print(f"mp3std {info['version']} — Python {info['python']} ({info['platform']})")
    print(f"Папка данных:   {info['data_dir']}")
    print(f"Журнал:         {info['rename_log']}")
    print(f"База Mixxx:     {info['mixxx_db']}" + ('' if info['mixxx_db_exists'] else '  (не найдена)'))
    print(f"Бэкапы базы:    {info['db_backup_dir']}")
    print(f"Старые дубликаты: {info['old_dupes_dir']}")
    st = info['mixxx_running']
    print(f"Mixxx запущен:  {'да' if st is True else ('неизвестно' if st is None else 'нет')}")
    print(f"Tkinter (GUI):  {'есть' if info['tkinter'] else 'нет'}")
    return EXIT_OK


def cmd_gui(args):
    try:
        import tkinter  # noqa: F401
    except Exception:
        print('Tkinter не установлен — окно недоступно. Используйте команды standardize / update-db / run.',
              file=sys.stderr)
        return EXIT_ERROR
    if sys.platform != 'win32':
        print('Примечание: интерфейс сейчас ориентирован на Windows (тема и диалог выбора файлов — '
              'Windows; будет светлая тема). Командная строка работает на любой ОС.', file=sys.stderr)
    target = args.target or 'pipeline'
    if target == 'pipeline':
        from .ui.pipeline_app import run_gui
        run_gui()
    elif target == 'standardize':
        from .ui.standardizer_app import run_gui
        run_gui(args.path or '')
    elif target == 'update-db':
        from .ui.updater_app import run_gui
        run_gui()
    else:
        print(f'Неизвестное окно: {target}', file=sys.stderr)
        return EXIT_USAGE
    return EXIT_OK


# --------------------------------------------------------------------------- разбор аргументов


def build_parser():
    ap = argparse.ArgumentParser(
        prog='mp3std',
        description='MP3 Standardizer + Mixxx Path Updater: стандартизация имён и тегов MP3 и '
                    'безопасное обновление базы Mixxx. Командная строка работает без окна и Tkinter.')
    ap.add_argument('--version', action='version', version=f'mp3std {__version__}')
    ap.add_argument('--check-updates', action='store_true',
                    help='проверить наличие обновления и завершить работу')
    ap.add_argument('--no-update-check', action='store_true',
                    help='отключить автоматическую проверку обновлений при запуске')
    ap.add_argument('--json', action='store_true', default=False,
                    help='вывести результат в JSON (для --check-updates и команд)')
    sub = ap.add_subparsers(dest='command', metavar='КОМАНДА')

    # standardize
    p = sub.add_parser('standardize', help='стандартизировать имена и теги MP3 (папка или файлы)')
    p.add_argument('paths', nargs='+', help='папка с MP3 и/или MP3-файлы')
    p.add_argument('--recursive', action='store_true', help='включая подпапки (для папки)')
    p.add_argument('--number', action='store_true', help='нумеровать файлы 10., 20., … по времени добавления')
    p.add_argument('--no-online', action='store_true', help='не искать альбом/год/обложку в Deezer и iTunes')
    p.add_argument('--preview', action='store_true', help='только показать, ничего не менять')
    p.add_argument('--on-conflict', choices=('keep-both', 'skip'), default='keep-both',
                   help='что делать при конфликте имён (по умолчанию оставить оба файла)')
    p.add_argument('--prefer-cued', action='store_true',
                   help='при конфликте автоматически оставить файл с метками Mixxx, если метки есть только у него')
    p.add_argument('--json', action='store_true', default=argparse.SUPPRESS, help='вывести итог в JSON')
    p.set_defaults(func=cmd_standardize)

    # update-db
    p = sub.add_parser('update-db', help='обновить пути и метаданные в базе Mixxx по журналу')
    p.add_argument('--apply', action='store_true', help='применить изменения (иначе предпросмотр)')
    p.add_argument('--yes', action='store_true', help='не спрашивать подтверждение (для скриптов)')
    p.add_argument('--db', default='', help='путь к базе Mixxx (по умолчанию — автоопределение)')
    p.add_argument('--log', default='', help='путь к журналу переименований')
    p.add_argument('--backup-dir', default='', help='папка для бэкапа базы')
    p.add_argument('--old-dupes-dir', default='', help='папка для старых дубликатов файлов')
    p.add_argument('--move-old', action='store_true', help='перемещать старые дубликаты в папку старых файлов')
    p.add_argument('--no-scan', action='store_true', help='не искать файл по всей библиотеке')
    p.add_argument('--json', action='store_true', default=argparse.SUPPRESS, help='вывести итог в JSON')
    p.set_defaults(func=cmd_update_db)

    # run
    p = sub.add_parser('run', help='пайплайн: стандартизация + обновление базы Mixxx')
    p.add_argument('paths', nargs='+', help='папка с MP3 и/или MP3-файлы')
    p.add_argument('--recursive', action='store_true', help='включая подпапки (для папки)')
    p.add_argument('--number', action='store_true', help='нумеровать файлы 10., 20., …')
    p.add_argument('--no-online', action='store_true', help='не искать альбом/год/обложку в сети')
    p.add_argument('--preview', action='store_true', help='только показать, ничего не менять')
    p.add_argument('--no-db', action='store_true', help='не обновлять базу Mixxx')
    p.add_argument('--yes', action='store_true', help='не спрашивать подтверждение (для скриптов)')
    p.add_argument('--db', default='', help='путь к базе Mixxx')
    p.add_argument('--log', default='', help='путь к журналу переименований')
    p.add_argument('--backup-dir', default='', help='папка для бэкапа базы')
    p.add_argument('--old-dupes-dir', default='', help='папка для старых дубликатов файлов')
    p.add_argument('--move-old', action='store_true', help='перемещать старые дубликаты')
    p.add_argument('--no-scan', action='store_true', help='не искать файл по всей библиотеке')
    p.add_argument('--on-conflict', choices=('keep-both', 'skip'), default='keep-both',
                   help='что делать при конфликте имён')
    p.add_argument('--prefer-cued', action='store_true',
                   help='при конфликте автоматически оставить файл с метками Mixxx, если метки есть только у него')
    p.add_argument('--json', action='store_true', default=argparse.SUPPRESS, help='вывести итог в JSON')
    p.set_defaults(func=cmd_run)

    # doctor
    p = sub.add_parser('doctor', help='показать версию, платформу и найденные пути')
    p.add_argument('--json', action='store_true', default=argparse.SUPPRESS, help='вывести в JSON')
    p.set_defaults(func=cmd_doctor)

    # gui
    p = sub.add_parser('gui', help='открыть окно (интерфейс сейчас Windows-ориентированный)')
    p.add_argument('target', nargs='?', default='pipeline',
                   choices=('pipeline', 'standardize', 'update-db'), help='какое окно открыть')
    p.add_argument('--path', default='', help='папка для окна standardize')
    p.set_defaults(func=cmd_gui)

    # --no-update-check принимается и до, и после команды
    for sub_action in sub.choices.values():
        sub_action.add_argument('--no-update-check', action='store_true', default=argparse.SUPPRESS,
                                help='отключить автоматическую проверку обновлений при запуске')
    return ap


def main(argv=None):
    _setup_stdout()
    ap = build_parser()
    args = ap.parse_args(argv)
    if getattr(args, 'check_updates', False):
        return cmd_check_updates(args)
    if not getattr(args, 'func', None):
        ap.print_help()
        return EXIT_USAGE
    _maybe_check_updates(args)
    return args.func(args)
