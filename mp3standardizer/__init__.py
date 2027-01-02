# -*- coding: utf-8 -*-
"""MP3 Standardizer + Mixxx Path Updater.

The package is split into layers:
  * mp3standardizer.core - standard-library core without Tkinter or OS dependencies
    (standardize, session, library, updater, mixxx, pipeline, paths, settings);
  * mp3standardizer.i18n and mp3standardizer.locales - interface languages;
  * mp3standardizer.cli - command line (mp3std / python -m mp3standardizer);
  * mp3standardizer.ui - Tkinter interface (currently Windows-oriented);
  * mp3standardizer.renamer - MP3 Renamer, the standalone program without Mixxx.

See README.md and CONTRIBUTING.md for details.
"""

__version__ = '1.4.1'
