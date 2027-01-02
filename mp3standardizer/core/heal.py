# -*- coding: utf-8 -*-
"""Check and heal: repair the traces of an interrupted run and of a Mixxx rescan.

  * diagnose(...) - only looks: unfinished runs, steps without an ending in the
    log, leftover temporary files and everything the Mixxx database lags behind;
  * heal(diagnosis) - fixes exactly that. A second check then finds nothing.

Files of the user are never deleted here. The log is completed by adding lines,
existing lines stay as they are. The database part is core.updater: one
transaction that is cancelled as a whole on any problem.
"""
import os
import time

from ..i18n import tr
from . import fsutil as fs
from . import mixxx as mx
from . import updater as up
from .audit import audit
from .instance import old_version_running, old_version_text, work_lock
from .session import is_run_active, unfinished_sessions


def _key(entry):
    return entry.get('action'), entry.get('old_path'), entry.get('audio_md5')


def open_steps(log_path, sessions=()):
    """Steps written as 'pending' that never got an ending.

    The step an unfinished run stopped at is left out: continuing the run settles it.
    """
    pending = {}
    for entry in fs.load_logs(log_path):
        if not entry.get('old_path') or entry.get('action') not in ('rename', 'merged_away'):
            continue
        if entry.get('status') == 'pending':
            pending[_key(entry)] = entry
        else:
            pending.pop(_key(entry), None)
    for session in sessions:
        if session.intent:
            pending.pop(_key(session.intent['entry']), None)
    return list(pending.values())


def _audio(path):
    try:
        return mx.audio_md5_file(path)[0]
    except Exception:
        return None


def judge_step(entry, find_moved):
    """What really happened to a file, by what is on the disk.

    Returns (verdict, path): 'done' (the change was made; path - where the file is),
    'not_done' (nothing was changed) or 'unclear'.
    """
    old = mx.from_db_path(entry['old_path'])
    if entry['action'] == 'merged_away':
        if not os.path.exists(old):
            return 'done', ''
        # the path may already belong to the winner of the merge
        return ('not_done' if _audio(old) == entry.get('audio_md5') else 'done'), ''
    if not entry.get('new_path'):
        return 'unclear', ''
    new, md5 = mx.from_db_path(entry['new_path']), entry.get('audio_md5')
    if fs.norm_key(old) == fs.norm_key(new):
        if os.path.isfile(old) and _audio(old) == md5:
            size_matches = os.path.getsize(old) == entry.get('new_size')
            return ('done', old) if size_matches else ('not_done', old)
    else:
        if os.path.isfile(new) and _audio(new) == md5 and not os.path.exists(old):
            return 'done', new
        if os.path.isfile(old) and _audio(old) == md5:
            return 'not_done', old
        if os.path.isfile(new) and _audio(new) == md5:
            return 'done', new  # the old path is taken by another file
    found = find_moved(entry)
    return ('done', found[0]) if len(found) == 1 else ('unclear', '')


def _endings(steps):
    """Log entries that complete the open steps."""
    endings = []
    for step in steps:
        entry = step['entry']
        if step['verdict'] == 'unclear':
            continue
        final = dict(entry, ts=time.strftime('%Y-%m-%d %H:%M:%S'), recovered=True)
        if step['verdict'] == 'not_done':
            final['status'] = 'cancelled'
        elif entry['action'] == 'merged_away':
            final['status'] = 'merged'
        else:
            final.update(status='updated', new_path=mx.to_db_path(step['path']),
                         new_basename=os.path.basename(step['path']), new_size=os.path.getsize(step['path']))
        endings.append(final)
    return endings


def _leftover_files(log_path, sessions):
    """Temporary files in the folders the log and the sessions know about."""
    folders = {os.path.dirname(mx.from_db_path(e[field])) for e in fs.load_logs(log_path)
               for field in ('old_path', 'new_path') if e.get(field)}
    for session in sessions:
        folders.update(os.path.dirname(path) for path in session.files)
    found = []
    for folder in sorted(folders):
        try:
            names = os.listdir(folder)
        except OSError:
            continue
        lower = {name.lower() for name in names}
        for name in names:
            # "<name>.mp3.tmp" was used before 1.2.0; without the MP3 itself it is not touched
            if name.startswith(fs.TMP_PREFIX) or (
                    name.lower().endswith('.mp3.tmp') and name.lower()[:-4] in lower):
                found.append(os.path.join(folder, name))
    return found


def diagnose(db_path=None, log_path=None, scan_library=True, deep=False, progress=None, should_stop=None):
    """Find what is broken. Changes nothing. `deep` also reads every MP3 file (see core.audit)."""
    log_path = os.path.abspath(log_path or mx.default_rename_log())
    db_path = os.path.abspath(db_path or mx.default_mixxx_db())
    sessions = unfinished_sessions()
    result = {'log_path': log_path, 'db_path': db_path, 'scan_library': scan_library,
              'sessions': sessions, 'steps': [], 'leftovers': [], 'plan': None, 'db_error': '', 'library': None,
              'old_version': old_version_running(), 'mixxx_running': mx.is_mixxx_running()}
    result['active'] = result['old_version'] or is_run_active()
    if result['active']:
        return result
    steps = open_steps(log_path, sessions)
    searcher = None
    if steps and os.path.isfile(db_path):
        library = mx.MixxxDB(db_path)
        try:
            searcher = up._Planner(library.con, library.roots(), [], [], scan_library) if library.con else None
        finally:
            roots = library._roots or []
            library.close()
        if searcher:
            searcher.roots = roots

    def find_moved(entry):
        if searcher is None or not scan_library or not entry.get('audio_md5'):
            return []
        sizes = {entry.get('new_size'), entry.get('old_size')} - {None}
        return [p for size in sizes for p in searcher.library_files(size) if searcher.has_audio(p, entry)]

    for entry in steps:
        verdict, path = judge_step(entry, find_moved)
        result['steps'].append({'entry': entry, 'verdict': verdict, 'path': path})
    result['leftovers'] = _leftover_files(log_path, sessions)
    try:
        endings = _endings(result['steps'])
        result['plan'] = up.build_plan(db_path, log_path, scan_library, endings)
        items = result['plan']['items']
        result['library'] = audit(db_path, {item['loc_id'] for item in items}, scan_library, deep, progress,
                                  should_stop, {item['loc_id'] for item in items if item['status'] == 'not_found'})
        if result['library']['moved']:
            result['plan'] = up.build_plan(db_path, log_path, scan_library, endings + result['library']['moved'])
    except Exception as ex:
        result['db_error'] = str(ex)
    return result


def counts(diagnosis):
    """Numbers for the summary: what will be fixed, what is left to the user."""
    steps = diagnosis['steps']
    plan = diagnosis['plan']
    numbers = up.plan_counts(plan or {})
    library = diagnosis['library'] or {}
    return {
        'unfinished_runs': len(diagnosis['sessions']),
        'open_steps': sum(1 for s in steps if s['verdict'] != 'unclear'),
        'unclear_steps': sum(1 for s in steps if s['verdict'] == 'unclear'),
        'leftovers': len(diagnosis['leftovers']),
        'database_changes': up.plan_changes(plan) if plan else 0,
        'database': numbers,
        'moved': len(library.get('moved', ())) - library.get('by_identity', 0),
        'renamed': library.get('by_identity', 0),
        'missing': len(library.get('missing', ())),
        'offline': len(library.get('offline', ())),
        'damaged': len(library.get('damaged', ())),
        'not_in_database': len(library.get('not_in_database', ())),
        'manual': numbers['conflicts'] + numbers['not_found']
        + sum(1 for s in steps if s['verdict'] == 'unclear'),
    }


def can_heal(diagnosis):
    c = counts(diagnosis)
    return bool(c['open_steps'] or c['leftovers'] or c['database_changes'])


def is_healthy(diagnosis):
    c = counts(diagnosis)
    return not (can_heal(diagnosis) or c['unfinished_runs'] or c['manual'] or diagnosis['db_error']
                or diagnosis['active'] or c['missing'] or c['offline'] or c['damaged']
                or (diagnosis['library'] or {}).get('integrity', 'ok') != 'ok')


def format_diagnosis(diagnosis, with_details=True):
    """Report for the window and the command line."""
    if diagnosis['old_version']:
        return old_version_text()
    if diagnosis['active']:
        return tr('Files are being processed in another window. Wait until it finishes or stop it first.')
    c, lines = counts(diagnosis), []
    if is_healthy(diagnosis):
        lines.append(tr('Everything is in order, there is nothing to fix.'))
    elif can_heal(diagnosis):
        lines.append(tr('Problems were found that can be fixed automatically.'))
    else:
        lines.append(tr('There is nothing to fix automatically.'))
    lines.append('')
    for session in diagnosis['sessions']:
        lines.append(tr('Unfinished run: {run}', run=session.describe()))
        later = len(session.left_for_later)
        if later:
            lines.append('  ' + tr('left for later (errors and postponed conflicts): {later}', later=later))
    rows = (
        (tr('Steps without an ending in the log, to be completed: {n}'), c['open_steps']),
        (tr('Steps that could not be figured out: {n}'), c['unclear_steps']),
        (tr('Temporary files to remove: {n}'), c['leftovers']),
        (tr('Database: paths to update: {n}'), c['database']['update']),
        (tr('Database: metadata to update: {n}'), c['database']['metadata']),
        (tr('Database: files marked as missing by mistake: {n}'), c['database']['repair']),
        (tr('Database: duplicates created by a Mixxx rescan: {n}'), c['database']['delete_auto_duplicate']),
        (tr('Database: records of merged files to delete: {n}'), c['database']['delete_merged']),
        (tr('Database: rows that refer to missing tracks: {n}'), c['database']['orphans']),
        (tr('Files found in another folder by name and size: {n}'), c['moved']),
        (tr('Files found under another name by artist, title and length: {n}'), c['renamed']),
        (tr('Needs your decision, will not be changed: {n}'), c['manual']),
        (tr('Tracks whose files were not found anywhere: {n}'), c['missing']),
        (tr('Tracks on a drive or in a folder that is not available now: {n}'), c['offline']),
        (tr('MP3 files that cannot be read: {n}'), c['damaged']),
        (tr('MP3 files that Mixxx does not know yet (it adds them when it rescans the library): {n}'),
         c['not_in_database']),
    )
    lines += [text.replace('{n}', str(number)) for text, number in rows if number]
    library = diagnosis['library'] or {}
    if library:
        lines.insert(1, tr('Tracks checked: {n}', n=library['tracks']))
    if library.get('integrity', 'ok') != 'ok':
        lines.append(tr('The Mixxx database is damaged: {error}', error=library['integrity']))
    if diagnosis['db_error']:
        lines.append(tr('The Mixxx database was not checked: {error}', error=diagnosis['db_error']))
    if c['database_changes'] and diagnosis['mixxx_running'] is not False:
        lines.append(tr('Mixxx is running (or its state is unknown). Close it before healing.'))
    if with_details:
        for step in diagnosis['steps']:
            label = {'done': tr('the change was made'), 'not_done': tr('nothing was changed'),
                     'unclear': tr('could not be figured out')}[step['verdict']]
            lines += ['', f"{step['entry']['old_path']} -> {step['entry'].get('new_path') or '—'}", f'  {label}']
        lines += [''] * bool(diagnosis['leftovers']) + diagnosis['leftovers']
        if diagnosis['plan'] and (c['database_changes'] or c['database']['conflicts'] or c['database']['not_found']):
            lines += ['', up.format_plan(diagnosis['plan'])]
        for title, key in ((tr('Files not found:'), 'missing'), (tr('Not available now:'), 'offline'),
                           (tr('Cannot be read:'), 'damaged'), (tr('Not in the database:'), 'not_in_database')):
            if library.get(key):
                lines += ['', title]
                for path in library[key]:
                    lines.append('  ' + path)
                    if key == 'missing':
                        lines += ['    ' + tr('the same song, check it yourself: {path}', path=similar)
                                  for similar in library['similar'].get(path, ())]
    return '\n'.join(lines).rstrip()


def heal(diagnosis, log=None):
    """Fix what diagnose() found. Returns a result dictionary; safe to run again at any time."""
    log = log or (lambda _message: None)
    if is_run_active():
        raise RuntimeError(tr('Files are being processed in another window. Wait until it finishes or stop it first.'))
    with work_lock():
        return _heal(diagnosis, log)


def _heal(diagnosis, log):
    result = {'steps': 0, 'leftovers': 0, 'db_result': None, 'db_error': '', 'warnings': []}
    log_path = diagnosis['log_path']
    for final in _endings(diagnosis['steps']):
        fs.append_jsonl(log_path, final)
        result['steps'] += 1
        log(tr('[LOG COMPLETED] {path}: {status}', path=final['old_path'], status=final['status']))
    for entry in (diagnosis['library'] or {}).get('moved', ()):
        fs.append_jsonl(log_path, entry)
    for path in diagnosis['leftovers']:
        fs.remove_quietly(path)
        if os.path.exists(path):
            result['warnings'].append(tr('could not remove the temporary file: {path}', path=path))
        else:
            result['leftovers'] += 1
            log(tr('[REMOVED] {path}', path=path))
    if diagnosis['db_error']:
        return result
    try:
        plan = up.build_plan(diagnosis['db_path'], log_path, diagnosis['scan_library'])
        if up.plan_changes(plan):
            result['db_result'] = up.apply_plan(plan, log=log)
            result['warnings'] += result['db_result']['warnings']
    except Exception as ex:
        result['db_error'] = str(ex)
    return result


def format_result(result):
    lines = [tr('Log steps completed: {steps}', steps=result['steps']),
             tr('Temporary files removed: {leftovers}', leftovers=result['leftovers'])]
    if result['db_result']:
        lines += ['', up.format_apply_result(result['db_result'])]
    elif not result['db_error']:
        lines.append(tr('The database needs no changes.'))
    if result['db_error']:
        lines += ['', tr('The Mixxx database was not changed: {error}', error=result['db_error'])]
    extra = [w for w in result['warnings'] if not result['db_result'] or w not in result['db_result']['warnings']]
    return '\n'.join(lines + extra)


def quick_check(db_path=None, log_path=None):
    """Fast check for the start of the program (reads no MP3 files).

    Returns 'steps' (a file step was interrupted: heal first), 'database' (the next run or
    healing will bring the database up to date) or '' (nothing was noticed).
    """
    log_path = log_path or mx.default_rename_log()
    if not os.path.isfile(log_path) or is_run_active():
        return ''
    if open_steps(log_path, unfinished_sessions()):
        return 'steps'
    library = mx.MixxxDB(db_path)
    try:
        if library.error:
            return ''
        locations = library.load_locations()
        renames, _ = up.load_log_entries(log_path)
        for entry in renames:
            old_key, new_key = fs.norm_key(entry['old_path']), fs.norm_key(entry['new_path'])
            if old_key != new_key and old_key in locations \
                    and os.path.isfile(mx.from_db_path(entry['new_path'])) \
                    and not os.path.exists(mx.from_db_path(entry['old_path'])):
                return 'database'
        return ''
    finally:
        library.close()
