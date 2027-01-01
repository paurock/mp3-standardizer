# -*- coding: utf-8 -*-
"""Совместимый модуль: код переехал в mp3standardizer.core.mixxx и mp3standardizer.core.paths.

Новый код должен импортировать напрямую:
  from mp3standardizer.core import mixxx as mx
  from mp3standardizer.core import paths

Здесь оставлены прежние имена для старых скриптов.
"""
from mp3standardizer.core.mixxx import *  # noqa: F401,F403
from mp3standardizer.core.mixxx import (  # noqa: F401
    MixxxDB,
    append_jsonl,
    audio_md5_file,
    audio_md5_info,
    delete_track_rows,
    extra_text,
    from_db_path,
    is_mixxx_running,
    is_under_any_root,
    is_under_root,
    load_jsonl,
    move_file_to_folder,
    norm_key,
    path_basename,
    path_dirname,
    read_mp3_info,
    sqlite_backup,
    to_db_path,
    unique_dest_path,
)
from mp3standardizer.core.paths import (  # noqa: F401
    default_db_backup_dir,
    default_mixxx_db,
    default_old_dupes_dir,
    default_rename_log,
)
