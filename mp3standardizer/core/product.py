# -*- coding: utf-8 -*-
"""Which program is running: MP3 Renamer, MP3 Doctor or MP3 Standardizer (both together).

All are built from the same core, so a fix in the core reaches every program that
uses it. They are released and installed separately: each has its own EXE names and
release tags. MP3 Doctor works with the data folder (log) of MP3 Standardizer but
has its own window and settings; MP3 Renamer shares nothing.
"""
import re


class Product:
    def __init__(self, key, name, command, data_dir_name, tag_pattern, asset_prefix,
                 instance_name='instance', settings_name='settings.json'):
        self.key = key
        self.name = name
        self.command = command
        self.data_dir_name = data_dir_name
        self.tag_re = re.compile(tag_pattern)
        self.instance_name = instance_name
        self.settings_name = settings_name
        self.gui_asset = asset_prefix + '_gui.exe'
        self.cli_asset = asset_prefix + '_cli.exe'
        self.updater_asset = asset_prefix + '_updater.exe'

    def version_from_tag(self, tag):
        """Version from a release tag, or '' if the release is not for this program."""
        match = self.tag_re.match(str(tag or '').strip())
        return match.group(1) if match else ''


STANDARDIZER = Product('standardizer', 'MP3 Standardizer', 'mp3std', 'MP3Standardizer',
                       r'^[vV]?(\d.*)$', 'mp3std')
RENAMER = Product('renamer', 'MP3 Renamer', 'mp3rename', 'MP3Renamer',
                  r'^renamer-[vV]?(\d.*)$', 'mp3renamer')
DOCTOR = Product('doctor', 'MP3 Doctor', 'mp3doctor', 'MP3Standardizer',
                 r'^doctor-[vV]?(\d.*)$', 'mp3doctor', 'doctor', 'doctor_settings.json')
ALL = (STANDARDIZER, RENAMER, DOCTOR)

_current = STANDARDIZER


def current():
    return _current


def activate(product):
    """Select the running program. Entry points call this before anything else."""
    global _current
    _current = product
    return product
