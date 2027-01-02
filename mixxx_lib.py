# -*- coding: utf-8 -*-
"""Compatibility module: the code moved to mp3standardizer.core.mixxx and mp3standardizer.core.paths.

New code should import directly:
  from mp3standardizer.core import mixxx as mx
  from mp3standardizer.core import paths

The old names are kept here for old scripts.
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
