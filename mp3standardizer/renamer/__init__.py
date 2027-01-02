# -*- coding: utf-8 -*-
"""MP3 Renamer: the standalone program that standardizes MP3 files on disk.

It is the standardization stage of MP3 Standardizer without the Mixxx part. All
the work is done by the shared core (core.standardize.process_folder), so a fix
there reaches both programs; only the entry points live here. This package must
not import core.mixxx, core.updater or core.pipeline: the build excludes them.
"""
