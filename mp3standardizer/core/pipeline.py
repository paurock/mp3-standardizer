# -*- coding: utf-8 -*-
"""Pipeline orchestration: chosen files → standardization → (optional) Mixxx database.

Does not depend on Tkinter: used both by the window (mp3standardizer.ui.pipeline_app)
and by the command line (mp3standardizer.cli: mp3std run ...).
"""
import os
import traceback

from ..i18n import tr
from . import mixxx as mx
from . import standardize as sd
from . import updater as up
from .instance import work_lock
from .files import collect_folder_mp3s, collect_selected_mp3s, common_folder  # noqa: F401  (re-export)


def run_pipeline(files, folder=None, **options):
    """See _run_pipeline. Nobody else can write between its two stages."""
    if options.get('preview') and options.get('session') is None:
        return _run_pipeline(files, folder, **options)
    with work_lock():
        return _run_pipeline(files, folder, **options)


def _run_pipeline(files, folder=None, *, do_db=False, number=False, online=True, preview=False,
                 db_path=None, log_path=None, backup_dir=None, old_dupes_dir=None,
                 scan_library=True, move_old=False, log=None, progress=None,
                 conflict_resolver=None, stage=None, plan_ts=None, prefer_cued=False, prefer_bitrate=False, fix_translit=False,
                 session=None, should_stop=None, on_conflict='', skip_processed=False,
                 conflicts_last=False, observer=None, files_done=None):
    """Standardize the chosen files and (optionally) update the Mixxx database.

    Does what step 3 of the pipeline starts:
      1) standardize.process_folder(..., files=files, recursive=False);
      2) if do_db and not preview: build_plan() and apply_plan() for the Mixxx database
         (after checking that Mixxx is closed, in one transaction).

    Callbacks:
      log(msg)                 - log line;
      progress(i, total)       - standardization progress;
      conflict_resolver(ctx)   - name conflict decision (None means "keep both");
      files_done(summary)      - the files are finished, the database stage comes next;
      stage(text, mode)        - current stage ('std' | 'busy');
      should_stop()            - True asks to stop safely between two files.

    `session` is an unfinished core.session.Session to continue.

    Returns a result dictionary (payload) for the final screen:
      {'std': summary, 'do_db': bool, 'db_result': dict|None, 'db_error': str,
       'plan_counts': dict|None, 'plan_text': str, 'files_count': int}.
    Standardization exceptions (SystemExit/Exception) propagate to the caller.
    """
    log = log or (lambda _m: None)
    stage = stage or (lambda _text, _mode='std': None)
    if session is not None:  # continue an interrupted run with its own settings
        meta = session.meta
        files, folder, do_db, preview = session.files, session.folder, bool(meta.get('do_db')), False
        db_path, log_path = meta.get('db_path') or db_path, meta.get('log_path') or log_path
        backup_dir = meta.get('backup_dir') or backup_dir
        old_dupes_dir = meta.get('old_dupes_dir') or old_dupes_dir
        scan_library = bool(meta.get('scan_library', scan_library))
        move_old = bool(meta.get('move_old', move_old))
    files = [os.path.abspath(str(p)) for p in (files or [])]
    folder = os.path.abspath(folder) if folder else common_folder(files)
    n_files = len(files)
    do_db_effective = bool(do_db and not preview)

    log(tr('=== NAME STANDARDIZATION ==='))
    stage(tr('Standardizing names…'), 'std')
    std = sd.process_folder(
        folder, recursive=False, number=number, online=online, preview=preview,
        log=log, progress=progress, conflict_resolver=conflict_resolver, files=files,
        prefer_cued=prefer_cued, prefer_bitrate=prefer_bitrate, fix_translit=fix_translit,
        skip_processed=skip_processed, conflicts_last=conflicts_last,
        observer=observer, library=mx.MixxxLibrary(db_path),
        session=session, should_stop=should_stop, keep_session=do_db_effective,
        session_meta={'kind': 'pipeline', 'do_db': do_db_effective, 'db_path': db_path, 'log_path': log_path,
                      'backup_dir': backup_dir, 'old_dupes_dir': old_dupes_dir,
                      'scan_library': scan_library, 'move_old': move_old, 'on_conflict': on_conflict})
    session = std.pop('session', None)
    if files_done:
        files_done(std)

    db_result = None
    db_error = ''
    plan_c = None
    plan_text = ''
    if preview and do_db:
        log(tr('Preview: the Mixxx database is not updated.'))
    elif do_db_effective:
        log('')
        log(tr('=== MIXXX DATABASE UPDATE ==='))
        stage(tr('Updating the Mixxx database…'), 'busy')
        try:
            if mx.is_mixxx_running() is not False:
                raise RuntimeError(tr('Mixxx is running (or its state is unknown). Close Mixxx and '
                                      'repeat the database update.'))
            db_file = db_path or mx.default_mixxx_db()
            log_file = log_path or mx.default_rename_log()
            log(tr('Database: {db_file}', db_file=db_file))
            log(tr('Log: {log_file}', log_file=log_file))
            if not os.path.isfile(log_file):
                log(tr('Rename log not found: nothing to update.'))
                plan_c = up.plan_counts({})
                db_result = None
            else:
                plan = up.build_plan(db_path=db_file, log_path=log_file, scan_library=scan_library)
                plan_c = up.plan_counts(plan)
                plan_text = up.format_plan(plan, with_details=True)
                log(plan_text)
                if up.plan_changes(plan) == 0:
                    if plan_c['conflicts'] or plan_c['not_found']:
                        log(tr('There are no changes to apply; conflicts and records that were not '
                               'found are not applied.'))
                    else:
                        log(tr('The database needs no changes.'))
                else:
                    log('')
                    log(tr('Applying the changes to the database…'))
                    db_result = up.apply_plan(plan, move_old=move_old, backup_dir=backup_dir,
                                              old_dupes_dir=old_dupes_dir, log=log, ts=plan_ts)
                    log(up.format_apply_result(db_result))
        except (Exception, SystemExit) as ex:
            if isinstance(ex, (SystemExit, RuntimeError)):
                db_error = str(ex)
            else:
                db_error = traceback.format_exc()
            log(tr('Database update ERROR: ') + db_error)

    if session is not None:
        if db_error:  # the database stage can be repeated by resuming the run
            session.release()
        else:
            session.finish()

    return {
        'std': std,
        'do_db': do_db_effective,
        'db_result': db_result,
        'db_error': db_error,
        'plan_counts': plan_c,
        'plan_text': plan_text,
        'files_count': n_files,
    }


def format_payload_summary(payload):
    """Short text summary of a run_pipeline result (for the command line)."""
    std = payload.get('std') or {}
    lines = [
        tr('Standardization: processed {updated}, already standard {skipped}, need review {check}, '
           'errors {errors}.',
           updated=std.get('updated', 0), skipped=std.get('skipped', 0), check=std.get('check', 0),
           errors=std.get('errors', 0)),
    ]
    if payload.get('do_db'):
        db_error = payload.get('db_error') or ''
        res = payload.get('db_result') or {}
        pc = payload.get('plan_counts') or {}
        if db_error:
            first = db_error.strip().splitlines()[-1] if db_error.strip() else tr('unknown error')
            lines.append(tr('Mixxx database: not updated: {first}', first=first))
        else:
            changed = sum(res.get(k, 0) for k in ('applied', 'metadata_only', 'repaired', 'deleted', 'orphans'))
            if changed == 0:
                lines.append(tr('Mixxx database: no changes were needed.'))
            else:
                lines.append(
                    tr('Mixxx database: paths updated {applied}, metadata only {metadata_only}, '
                       'records deleted {deleted}.',
                       applied=res.get('applied', 0), metadata_only=res.get('metadata_only', 0),
                       deleted=res.get('deleted', 0)))
            if pc.get('conflicts') or pc.get('not_found'):
                lines.append(tr('Not applied: conflicts {conflicts}, not found {not_found}.',
                                conflicts=pc.get('conflicts', 0), not_found=pc.get('not_found', 0)))
            if res.get('backup'):
                lines.append(tr('Database backup: {backup}', backup=res['backup']))
            if res.get('report'):
                lines.append(tr('Database report: {report}', report=res['report']))
            if res.get('warnings'):
                lines.append(tr('Database warnings: {warnings_count}.', warnings_count=len(res['warnings'])))
    if std.get('later'):
        lines.append(tr('Left for later: {later}. Continue the run to process these files again.', later=std['later']))
    if std.get('report'):
        lines.append(tr('Report: {report}', report=std['report']))
    return '\n'.join(lines)


def payload_exit_code(payload):
    """CLI exit code: 0 - success, 1 - error, 3 - there are remarks."""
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
        if res.get('integrity') not in ('ok', up.NOT_REQUIRED, None, ''):
            return 3
    return 0
