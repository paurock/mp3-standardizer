#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Совместимая точка входа пайплайна.

Код переехал в пакет:
  * ядро пайплайна: mp3standardizer.core.pipeline (run_pipeline);
  * окно:           mp3standardizer.ui.pipeline_app;
  * CLI:            mp3standardizer.cli (mp3std run ...).

Запуск как раньше:
  pythonw mp3_pipeline.py                 — окно с шагами;
  python mp3_pipeline.py --version

То же без окна (любая ОС):
  python -m mp3standardizer run "ПАПКА" --no-db
  python -m mp3standardizer run "ПАПКА" --yes
"""
import sys

from mp3standardizer import __version__
from mp3standardizer.core.pipeline import (  # noqa: F401  (совместимость импорта)
    collect_folder_mp3s,
    collect_selected_mp3s,
    common_folder,
    run_pipeline,
)


def run_gui():
    from mp3standardizer.ui.pipeline_app import run_gui as _run_gui
    return _run_gui()


def __getattr__(name):
    # PipelineApp импортируется лениво: tkinter нужен только для окна.
    if name == 'PipelineApp':
        from mp3standardizer.ui.pipeline_app import PipelineApp
        return PipelineApp
    raise AttributeError(name)


def main(argv=None):
    import argparse

    argv = list(sys.argv[1:] if argv is None else argv)
    ap = argparse.ArgumentParser(
        description='Пайплайн: выбор треков → стандартизация имён MP3 → обновление базы Mixxx '
                    '(совместимая обёртка; см. mp3std run)')
    ap.add_argument('--version', action='version', version=f'%(prog)s {__version__}')
    ap.parse_args(argv)
    run_gui()
    return 0


if __name__ == '__main__':
    sys.exit(main())
