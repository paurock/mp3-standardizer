# -*- coding: utf-8 -*-
"""Interface languages.

English text in the source code is the message key. A language is one JSON file:

    {"language": {"code": "ru", "name": "Русский", "authors": ["..."]},
     "messages": {"English text {placeholder}": "translated text {placeholder}"}}

Language packs are loaded from two folders:
  * mp3standardizer/locales/      - packs shipped with the program;
  * <application data>/locales/   - packs added by the user; they win over the
    shipped ones and need no reinstallation.

A pack holds data only and never runs code. A message that is missing, or whose
placeholders differ from the English text, is shown in English.

Language choice: set_language() > MP3STANDARDIZER_LANG > "language" in
settings.json > system language > English.
"""
import json
import locale
import os
import re
import string
import sys

DEFAULT_LANGUAGE = 'en'
ENV_LANGUAGE = 'MP3STANDARDIZER_LANG'
_CODE_RE = re.compile(r'^[A-Za-z]{2,3}(?:[-_][A-Za-z0-9]{2,8})*$')
MAX_PACK_BYTES = 4 * 1024 * 1024

_language = None
_messages = {}


def N_(message):
    """Mark a module-level constant for translation; call tr() when showing it."""
    return message


def placeholders(text):
    """Sorted placeholder list of a format string, for example ['count', 'path']."""
    return sorted(field for _, field, _, _ in string.Formatter().parse(text) if field is not None)


def _compatible(source, translated):
    """A translation may reorder placeholders but must not add, drop or change them."""
    try:
        return placeholders(source) == placeholders(translated)
    except ValueError:
        # Plain text with literal braces: it is never passed through format().
        return True


def tr(message, /, **values):
    """Translate an English message and fill in its placeholders."""
    if _language is None:
        init_language()
    text = _messages.get(message, message)
    if not values:
        return text
    try:
        return text.format(**values)
    except (KeyError, IndexError, ValueError, AttributeError, TypeError):
        return message.format(**values)


def shipped_locales_dir():
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), 'locales')


def user_locales_dir():
    from .core import paths
    return os.path.join(paths.app_data_dir(), 'locales')


def load_pack(path):
    """Read one language pack. Returns {'code', 'name', 'authors', 'messages', 'path'} or None."""
    try:
        if os.path.getsize(path) > MAX_PACK_BYTES:
            return None
        with open(path, 'r', encoding='utf-8-sig') as f:
            data = json.load(f)
        info = data['language']
        code = str(info['code']).strip().replace('_', '-').lower()
        if not _CODE_RE.match(code) or not isinstance(data['messages'], dict):
            return None
        messages = {k: v for k, v in data['messages'].items()
                    if isinstance(v, str) and v and _compatible(k, v)}
        return {'code': code, 'name': str(info.get('name') or code),
                'authors': [str(a) for a in info.get('authors') or []],
                'messages': messages, 'path': path}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def _packs():
    """All packs by language code; user packs are applied on top of the shipped ones."""
    packs = {}
    for folder in (shipped_locales_dir(), user_locales_dir()):
        try:
            names = sorted(os.listdir(folder))
        except OSError:
            continue
        for name in names:
            if not name.lower().endswith('.json'):
                continue
            pack = load_pack(os.path.join(folder, name))
            if pack is None:
                continue
            base = packs.get(pack['code'])
            if base:
                pack['messages'] = dict(base['messages'], **pack['messages'])
            packs[pack['code']] = pack
    return packs


def available_languages():
    """[(code, name)] of every usable language, English first."""
    packs = _packs()
    packs.pop(DEFAULT_LANGUAGE, None)
    return [(DEFAULT_LANGUAGE, 'English')] + sorted(
        ((code, pack['name']) for code, pack in packs.items()), key=lambda item: item[1].lower())


def _match(code, known):
    """'ru_RU.UTF-8' -> 'ru' when such a pack exists, otherwise ''."""
    value = str(code or '').split('.')[0].replace('_', '-').lower()
    if value in known:
        return value
    return value.split('-')[0] if value.split('-')[0] in known else ''


def system_language():
    """Language of the user's system interface, for example 'ru_RU' ('' if unknown)."""
    if sys.platform == 'win32':
        try:
            import ctypes
            return locale.windows_locale.get(ctypes.windll.kernel32.GetUserDefaultUILanguage(), '')
        except Exception:
            return ''
    for name in ('LC_ALL', 'LC_MESSAGES', 'LANG'):
        value = os.environ.get(name)
        if value:
            return value
    return ''


def set_language(code):
    """Switch the language. An unknown code means English. Returns the active code."""
    global _language, _messages
    packs = _packs()
    found = _match(code, set(packs) | {DEFAULT_LANGUAGE})
    _language = found or DEFAULT_LANGUAGE
    _messages = packs[_language]['messages'] if _language in packs else {}
    return _language


def init_language(code=''):
    """Choose the language at startup (see the module description for the order)."""
    if not code:
        code = (os.environ.get(ENV_LANGUAGE) or '').strip()
    if not code:
        from .core.settings import load_settings
        code = str(load_settings().get('language') or '')
    return set_language(code or system_language())


def current_language():
    if _language is None:
        init_language()
    return _language


def save_language(code):
    """Switch the language and remember the choice."""
    from .core.settings import load_settings, save_settings
    active = set_language(code)
    settings = load_settings()
    settings['language'] = active
    save_settings(settings)
    return active
