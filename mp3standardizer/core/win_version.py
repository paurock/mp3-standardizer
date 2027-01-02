# -*- coding: utf-8 -*-
"""Генерация Windows VERSIONINFO для PyInstaller из версии пакета."""
import os
import re

from .. import __version__


def _version_parts(version):
    parts = [int(value) for value in re.findall(r'\d+', str(version))[:4]]
    return tuple((parts + [0, 0, 0, 0])[:4])


def version_info_text(file_description, internal_name, original_filename):
    """Вернуть содержимое PyInstaller --version-file с актуальной версией пакета."""
    version = str(__version__)
    parts = _version_parts(version)
    values = {
        'CompanyName': 'Paurock',
        'FileDescription': str(file_description),
        'FileVersion': version,
        'InternalName': str(internal_name),
        'OriginalFilename': str(original_filename),
        'ProductName': 'MP3 Standardizer',
        'ProductVersion': version,
        'LegalCopyright': 'Copyright © 2027 Paurock',
    }
    strings = ',\n'.join(
        "            StringStruct(%r, %r)" % (key, value)
        for key, value in values.items()
    )
    return (
        'VSVersionInfo(\n'
        '  ffi=FixedFileInfo(\n'
        '    filevers=%r, prodvers=%r, mask=0x3f, flags=0x0,\n'
        '    OS=0x4, fileType=0x1, subtype=0x0, date=(0, 0)),\n'
        '  kids=[\n'
        '    StringFileInfo([\n'
        "      StringTable('040904B0', [\n"
        '%s\n'
        '      ])\n'
        '    ]),\n'
        '    VarFileInfo([VarStruct(\'Translation\', [1033, 1200])])\n'
        '  ])\n'
    ) % (parts, parts, strings)


def write_version_file(path, file_description, internal_name, original_filename):
    """Записать VERSIONINFO для PyInstaller; возвращает абсолютный путь."""
    target = os.path.abspath(path)
    with open(target, 'w', encoding='utf-8') as stream:
        stream.write(version_info_text(file_description, internal_name, original_filename))
    return target
