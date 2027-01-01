# -*- coding: utf-8 -*-
"""Пользовательские настройки (settings.json): последняя папка и т.п.

Файл лежит в папке данных приложения (см. mp3standardizer.core.paths.app_data_dir).
"""
import json
import os

from . import paths


def _settings_path():
    return paths.settings_path()


def load_settings():
    try:
        with open(_settings_path(), 'r', encoding='utf-8') as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_settings(data):
    try:
        p = _settings_path()
        os.makedirs(os.path.dirname(p), exist_ok=True)
        tmp = p + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, p)
        return True
    except Exception:
        return False
