# -*- coding: utf-8 -*-
"""Оркестрация пайплайна: выбранные файлы → стандартизация → (необязательно) база Mixxx.

Не зависит от Tkinter: используется и окном (mp3standardizer.ui.pipeline_app),
и командной строкой (mp3standardizer.cli: mp3std run ...).
"""
import ntpath
import os
import traceback

from . import mixxx as mx
from . import standardize as sd
from . import updater as up
from .paths import file_added_ns


def collect_folder_mp3s(folder, recursive=False):
    """Найти MP3 в папке (как это делает стандартизатор)."""
    folder = os.path.abspath(folder)
    files = []
    if not os.path.isdir(folder):
        return files
    if recursive:
        for dp, dn, fn in os.walk(folder):
            dn[:] = [d for d in dn if not d.lower().startswith(('_backup', '.', 'mp3_backup'))]
            for f in fn:
                if f.lower().endswith('.mp3'):
                    files.append(os.path.join(dp, f))
    else:
        try:
            for name in os.listdir(folder):
                p = os.path.join(folder, name)
                if name.lower().endswith('.mp3') and os.path.isfile(p):
                    files.append(p)
        except OSError:
            pass
    files.sort(key=file_added_ns)
    return files


def collect_selected_mp3s(paths):
    """Отфильтровать и нормализовать список файлов, выбранных пользователем."""
    seen = set()
    files = []
    for p in paths or []:
        ap = os.path.abspath(str(p))
        if not ap.lower().endswith('.mp3'):
            continue
        k = os.path.normcase(ap)
        if k in seen:
            continue
        seen.add(k)
        if os.path.isfile(ap):
            files.append(ap)
    files.sort(key=file_added_ns)
    return files


def common_folder(paths):
    """Общая папка выбранных файлов (для имени резервной копии и отчёта)."""
    values = [str(path) for path in paths or []]
    if not values:
        return ''
    is_windows = all(ntpath.splitdrive(path)[0] or '\\' in path for path in values)
    pathmod = ntpath if is_windows else os.path
    dirs = [pathmod.dirname(pathmod.abspath(path)) for path in values]
    try:
        return pathmod.commonpath(dirs)
    except ValueError:
        return dirs[0]


def run_pipeline(files, folder=None, *, do_db=False, number=False, online=True, preview=False,
                 db_path=None, log_path=None, backup_dir=None, old_dupes_dir=None,
                 scan_library=True, move_old=False, log=None, progress=None,
                 conflict_resolver=None, stage=None, plan_ts=None, prefer_cued=False):
    """Стандартизировать выбранные файлы и (необязательно) обновить базу Mixxx.

    Повторяет шаг 3 пайплайна:
      1) standardize.process_folder(..., files=files, recursive=False);
      2) если do_db и не preview — build_plan() и apply_plan() для базы Mixxx
         (с проверкой, что Mixxx закрыт, и бэкапом базы).

    Колбэки:
      log(msg)                 — строка журнала;
      progress(i, total)       — прогресс стандартизации;
      conflict_resolver(ctx)   — решение по конфликту имён (None → «оставить оба»);
      stage(text, mode)        — текущий этап ('std' | 'busy').

    Возвращает словарь-результат (payload) для итогового экрана:
      {'std': summary, 'do_db': bool, 'db_result': dict|None, 'db_error': str,
       'plan_counts': dict|None, 'files_count': int}.
    Исключения стандартизации (SystemExit/Exception) пробрасываются наружу.
    """
    log = log or (lambda _m: None)
    stage = stage or (lambda _text, _mode='std': None)
    files = [os.path.abspath(str(p)) for p in (files or [])]
    folder = os.path.abspath(folder) if folder else common_folder(files)
    n_files = len(files)
    do_db_effective = bool(do_db and not preview)

    log('=== СТАНДАРТИЗАЦИЯ ИМЁН ===')
    stage('Стандартизация имён…', 'std')
    std = sd.process_folder(
        folder, recursive=False, number=number, online=online, preview=preview,
        log=log, progress=progress, conflict_resolver=conflict_resolver, files=files,
        prefer_cued=prefer_cued)

    db_result = None
    db_error = ''
    plan_c = None
    if preview and do_db:
        log('Предпросмотр: обновление базы Mixxx не выполняется.')
    elif do_db_effective:
        log('')
        log('=== ОБНОВЛЕНИЕ БАЗЫ MIXXX ===')
        stage('Обновление базы Mixxx…', 'busy')
        try:
            if mx.is_mixxx_running() is not False:
                raise RuntimeError('Mixxx запущен (или состояние не определено). Закройте Mixxx и повторите обновление базы.')
            db_file = db_path or mx.default_mixxx_db()
            log_file = log_path or mx.default_rename_log()
            log(f'База: {db_file}')
            log(f'Журнал: {log_file}')
            if not os.path.isfile(log_file):
                log('Журнал переименований не найден — обновлять нечего.')
                plan_c = {'update': 0, 'metadata': 0, 'delete_merged': 0,
                          'delete_auto_duplicate': 0, 'conflicts': 0, 'not_found': 0}
                db_result = {'applied': 0, 'metadata_only': 0, 'deleted': 0, 'moved_old': [],
                             'warnings': [], 'backup': '', 'report': '',
                             'integrity': 'не требовалось'}
            else:
                plan = up.build_plan(db_path=db_file, log_path=log_file, scan_library=scan_library)
                plan_c = up.plan_counts(plan)
                log(up.format_plan(plan, with_details=True))
                changes = (plan_c['update'] + plan_c['metadata'] + plan_c['delete_merged']
                           + plan_c['delete_auto_duplicate'])
                if changes == 0:
                    if plan_c['conflicts'] or plan_c['not_found']:
                        log('Изменений к применению нет; конфликты и ненайденные записи не применяются.')
                    else:
                        log('Изменений в базе не требуется.')
                    db_result = {'applied': 0, 'metadata_only': 0, 'deleted': 0, 'moved_old': [],
                                 'warnings': [], 'backup': '', 'report': '',
                                 'integrity': 'не требовалось'}
                else:
                    log('')
                    log('Применяю изменения к базе…')
                    db_result = up.apply_plan(plan, move_old=move_old, backup_dir=backup_dir,
                                              old_dupes_dir=old_dupes_dir, log=log, ts=plan_ts)
                    log(up.format_apply_result(db_result))
        except (Exception, SystemExit) as ex:
            if isinstance(ex, (SystemExit, RuntimeError)):
                db_error = str(ex)
            else:
                db_error = traceback.format_exc()
            log('ОШИБКА обновления базы: ' + db_error)

    return {
        'std': std,
        'do_db': do_db_effective,
        'db_result': db_result,
        'db_error': db_error,
        'plan_counts': plan_c,
        'files_count': n_files,
    }


def format_payload_summary(payload):
    """Краткая текстовая сводка результата run_pipeline (для командной строки)."""
    std = payload.get('std') or {}
    lines = [
        f"Стандартизация: обработано {std.get('updated', 0)}, уже по стандарту {std.get('skipped', 0)}, "
        f"требуют проверки {std.get('check', 0)}, ошибок {std.get('errors', 0)}.",
    ]
    if payload.get('do_db'):
        db_error = payload.get('db_error') or ''
        res = payload.get('db_result') or {}
        pc = payload.get('plan_counts') or {}
        if db_error:
            first = db_error.strip().splitlines()[-1] if db_error.strip() else 'неизвестная ошибка'
            lines.append(f'База Mixxx: не обновлена — {first}')
        else:
            changed = (res.get('applied', 0) + res.get('metadata_only', 0) + res.get('deleted', 0))
            if changed == 0 and not res.get('backup'):
                lines.append('База Mixxx: изменений не потребовалось.')
            else:
                lines.append(
                    f"База Mixxx: обновлено путей {res.get('applied', 0)}, "
                    f"только метаданные {res.get('metadata_only', 0)}, "
                    f"удалено записей {res.get('deleted', 0)}.")
            if pc.get('conflicts') or pc.get('not_found'):
                lines.append(f"Не применено: конфликтов {pc.get('conflicts', 0)}, "
                             f"не найдено {pc.get('not_found', 0)}.")
            if res.get('backup'):
                lines.append(f"Бэкап базы: {res['backup']}")
            if res.get('report'):
                lines.append(f"Отчёт по базе: {res['report']}")
            if res.get('warnings'):
                lines.append(f"Предупреждений по базе: {len(res['warnings'])}.")
    if std.get('backup'):
        lines.append(f"Резервная копия файлов и отчёт: {std['backup']}")
    return '\n'.join(lines)


def payload_exit_code(payload):
    """Код возврата для CLI: 0 — успех, 1 — ошибка, 3 — есть замечания."""
    std = payload.get('std') or {}
    if std.get('errors', 0) or payload.get('db_error'):
        return 1
    if std.get('check', 0):
        return 3
    if payload.get('do_db'):
        pc = payload.get('plan_counts') or {}
        if pc.get('conflicts') or pc.get('not_found'):
            return 3
        res = payload.get('db_result') or {}
        if res.get('warnings'):
            return 3
        if res.get('integrity') not in ('ok', 'не требовалось', None, ''):
            return 3
    return 0
