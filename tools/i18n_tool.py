#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Language pack helper for translators and CI.

  python tools/i18n_tool.py check                 - check every shipped pack
  python tools/i18n_tool.py update de "Deutsch"   - create or refresh locales/de.json

`update` keeps existing translations, adds new messages with an empty value
(they are shown in English until translated) and drops the unused ones.
"""
import ast
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from mp3standardizer import i18n  # noqa: E402

LOCALES = os.path.join(ROOT, 'mp3standardizer', 'locales')


def source_files():
    yield from (os.path.join(ROOT, n) for n in sorted(os.listdir(ROOT)) if n.endswith('.py'))
    for folder, _, names in sorted(os.walk(os.path.join(ROOT, 'mp3standardizer'))):
        yield from (os.path.join(folder, n) for n in sorted(names) if n.endswith('.py'))


def source_messages():
    """Every literal passed to tr() or N_(), in source order. Other arguments are an error."""
    messages = {}
    for path in source_files():
        with open(path, encoding='utf-8') as f:
            tree = ast.parse(f.read())
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                    and node.func.id in ('tr', 'N_') and node.args):
                arg = node.args[0]
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    messages.setdefault(arg.value, os.path.relpath(path, ROOT))
    return messages


def check():
    """Return a list of problems in the shipped packs."""
    problems = []
    messages = source_messages()
    for name in sorted(os.listdir(LOCALES)):
        if not name.endswith('.json'):
            continue
        with open(os.path.join(LOCALES, name), encoding='utf-8') as f:
            pack = json.load(f)['messages']
        problems += [f'{name}: not translated: {m!r}' for m in messages if not pack.get(m)]
        problems += [f'{name}: not used: {m!r}' for m in pack if m not in messages]
        for source, text in pack.items():
            if text and '{' in source and i18n.placeholders(source) != i18n.placeholders(text):
                problems.append(f'{name}: placeholders differ: {source!r}')
    return problems


def update(code, language_name=''):
    path = os.path.join(LOCALES, code + '.json')
    data = {'language': {'code': code, 'name': language_name or code, 'authors': []}, 'messages': {}}
    if os.path.isfile(path):
        with open(path, encoding='utf-8') as f:
            data = json.load(f)
    data['messages'] = {m: data['messages'].get(m, '') for m in source_messages()}
    with open(path, 'w', encoding='utf-8', newline='\n') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write('\n')
    return path


def main(argv):
    if argv[:1] == ['check']:
        problems = check()
        print('\n'.join(problems) or 'All language packs are complete.')
        return 1 if problems else 0
    if argv[:1] == ['update'] and len(argv) in (2, 3):
        print(update(*argv[1:]))
        return 0
    print(__doc__)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
