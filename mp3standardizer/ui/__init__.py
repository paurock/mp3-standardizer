# -*- coding: utf-8 -*-
"""Интерфейс на Tkinter.

Сейчас здесь Windows-ориентированные окна (тема Windows, нативный выбор файлов),
но весь код интерфейса вызывает только публичные функции mp3standardizer.core.
Чтобы добавить другую ОС или другой тулкит, создайте рядом новый модуль
(например, ui/gtk_app.py или ui/native_macos.py) и точку входа в cli.py —
ядро при этом менять не нужно.

Состав:
  * theme           — палитра и ttk-стили (Windows: реестр + DWM; иначе светлая тема);
  * file_picker     — выбор файлов или папки одной кнопкой (Windows GetOpenFileNameW + Tk-fallback);
  * conflict_dialog — диалог конфликта имён;
  * standardizer_app, updater_app, pipeline_app — окна трёх инструментов.
"""
