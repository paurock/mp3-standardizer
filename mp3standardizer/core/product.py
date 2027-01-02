# -*- coding: utf-8 -*-
"""Which program is running: MP3 Renamer, Mixxx DB Doctor, MP3 Standardizer (both together) or MP3 Quality Checker.

All are built from the same core, so a fix in the core reaches every program that
uses it. They are released and installed separately: each has its own EXE names and
release tags. Mixxx DB Doctor works with the data folder (log) of MP3 Standardizer but
has its own window and settings; MP3 Renamer and MP3 Quality Checker share nothing.
"""
import re


class Product:
    def __init__(self, key, name, command, data_dir_name, tag_pattern, asset_prefix,
                 instance_name='instance', settings_name='settings.json', download_prefix=''):
        self.key = key
        self.name = name
        self.command = command
        self.data_dir_name = data_dir_name
        self.tag_re = re.compile(tag_pattern)
        self.instance_name = instance_name
        self.settings_name = settings_name
        # The assets have constant names, because the automatic update looks for them; people
        # download copies named "<download_prefix>_gui_<version>.exe".
        self.download_prefix = download_prefix or asset_prefix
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
DOCTOR = Product('doctor', 'Mixxx DB Doctor', 'mixxxdoctor', 'MP3Standardizer',
                 r'^doctor-[vV]?(\d.*)$', 'mp3doctor', 'doctor', 'doctor_settings.json',
                 'mixxx_db_doctor')    # called MP3 Doctor before 1.4.0
QUALITY = Product('quality', 'MP3 Quality Checker', 'mp3quality', 'MP3Quality',
                  r'^quality-[vV]?(\d.*)$', 'mp3quality')
ALL = (STANDARDIZER, RENAMER, DOCTOR, QUALITY)

_current = STANDARDIZER


def current():
    return _current


def activate(product):
    """Select the running program. Entry points call this before anything else."""
    global _current
    _current = product
    return product
