# -*- coding: utf-8 -*-
"""MP3 Standardizer + Mixxx Path Updater.

Пакет разделён на слои:
  * mp3standardizer.core — ядро на стандартной библиотеке, без Tkinter и без привязки к ОС
    (standardize, updater, mixxx, pipeline, paths, settings);
  * mp3standardizer.cli — командная строка (mp3std / python -m mp3standardizer);
  * mp3standardizer.ui — интерфейс на Tkinter (сейчас Windows-ориентированный).

Подробности — в README.md и CONTRIBUTING.md.
"""

__version__ = '1.1.1'
