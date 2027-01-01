# -*- coding: utf-8 -*-
"""Совместимый модуль: код переехал в mp3standardizer.ui.theme.

Новый код должен импортировать:
  from mp3standardizer.ui import theme
"""
from mp3standardizer.ui.theme import *  # noqa: F401,F403
from mp3standardizer.ui.theme import (  # noqa: F401
    apply_theme,
    build_palette,
    current_palette,
    get_palette,
    set_titlebar_dark,
    style_text,
    style_window,
    system_settings,
)
