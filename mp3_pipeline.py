#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Compatibility entry point of the pipeline.

The code moved into the package:
  * pipeline core: mp3standardizer.core.pipeline (run_pipeline);
  * window:        mp3standardizer.ui.pipeline_app;
  * CLI:           mp3standardizer.cli (mp3std run ...).

Usage, same as before:
  pythonw mp3_pipeline.py                 - step-by-step window;
  python mp3_pipeline.py --version

The same without a window (any OS):
  python -m mp3standardizer run "FOLDER" --no-db
  python -m mp3standardizer run "FOLDER" --yes
"""
import sys

from mp3standardizer import __version__
from mp3standardizer.i18n import tr
from mp3standardizer.core.pipeline import (  # noqa: F401  (import compatibility)
    collect_folder_mp3s,
    collect_selected_mp3s,
    common_folder,
    run_pipeline,
)


def run_gui():
    from mp3standardizer.ui.pipeline_app import run_gui as _run_gui
    return _run_gui()


def __getattr__(name):
    # PipelineApp is imported lazily: tkinter is only needed for the window.
    if name == 'PipelineApp':
        from mp3standardizer.ui.pipeline_app import PipelineApp
        return PipelineApp
    raise AttributeError(name)


def main(argv=None):
    import argparse

    argv = list(sys.argv[1:] if argv is None else argv)
    ap = argparse.ArgumentParser(
        description=tr('Pipeline: pick tracks → standardize MP3 names → update the Mixxx database '
                       '(compatibility wrapper; see mp3std run)'))
    ap.add_argument('--version', action='version', version=f'%(prog)s {__version__}')
    ap.parse_args(argv)
    run_gui()
    return 0


if __name__ == '__main__':
    sys.exit(main())
