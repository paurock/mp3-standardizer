# -*- coding: utf-8 -*-
"""Core: MP3 name/tag standardization, Mixxx database update, pipeline.

Core modules do not import Tkinter and need no graphical environment, so the
command line, tests and third-party programs can use them.

  * product     - which program is running (full or standalone) and its file names;
  * paths       - default paths per OS, "is Mixxx running" check, file added time;
  * settings    - settings.json (last folder, language, etc.);
  * fsutil      - path normalization, JSONL log, disk-space checks;
  * library     - music library interface; NullLibrary means "no DJ library";
  * session     - crash-safe run journal used to resume an interrupted run;
  * instance    - one window per data folder, one writer at a time, events.log;
  * cyrillic    - broken encodings and transliteration of Russian names;
  * eta         - remaining time of a run;
  * standardize - process_folder(...) and the ID3 parser/writer;
  * selfupdate  - self-update from GitHub Releases (check, download, install).

Only the full program uses these:
  * mixxx       - reading the Mixxx database, MixxxLibrary;
  * updater     - build_plan(...) / apply_plan(...) for the Mixxx database;
  * audit       - comparing the whole library with the disk;
  * heal        - diagnose() / heal(): repair after interruptions and Mixxx rescans;
  * pipeline    - run_pipeline(...) and collecting the MP3 list for the pipeline.
"""
