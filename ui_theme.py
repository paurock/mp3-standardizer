# -*- coding: utf-8 -*-
"""Compatibility module: the code moved to mp3standardizer.ui.theme.

New code should import:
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
