#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build the EXE files of all programs from the same source.

  python packaging/build.py [standardizer] [renamer] [doctor] [quality]

Results go to dist/<program>, each with its SHA256SUMS.txt. The GUI and CLI files are also saved with
the version in the name: people download these, and the automatic update needs the constant names.
"""
import hashlib
import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from mp3standardizer import __version__  # noqa: E402
from mp3standardizer.core import product  # noqa: E402
from mp3standardizer.core.win_version import write_version_file  # noqa: E402

# The renamer is built without the Mixxx part. A build that still needs one of
# these modules fails its smoke test, and tests/test_renamer.py catches it earlier.
MIXXX_MODULES = ('mp3standardizer.cli', 'mp3standardizer.core.mixxx', 'mp3standardizer.core.updater',
                 'mp3standardizer.core.pipeline', 'mp3standardizer.core.heal', 'mp3standardizer.core.audit',
                 'mp3standardizer.ui.pipeline_app', 'mp3standardizer.ui.heal_dialog',
                 'mp3standardizer.ui.updater_app', 'sqlite3')

# product -> (asset, entry script, description, windowed)
TARGETS = {
    product.STANDARDIZER: (
        (product.STANDARDIZER.cli_asset, 'packaging/entry_cli.py', 'command line', False),
        (product.STANDARDIZER.gui_asset, 'packaging/entry_gui.py', 'graphical interface', True),
        (product.STANDARDIZER.updater_asset, 'entry_updater.py', 'updater', False)),
    product.RENAMER: (
        (product.RENAMER.cli_asset, 'packaging/entry_renamer_cli.py', 'command line', False),
        (product.RENAMER.gui_asset, 'packaging/entry_renamer_gui.py', 'graphical interface', True),
        (product.RENAMER.updater_asset, 'packaging/entry_renamer_updater.py', 'updater', False)),
    product.DOCTOR: (
        (product.DOCTOR.cli_asset, 'packaging/entry_doctor_cli.py', 'command line', False),
        (product.DOCTOR.gui_asset, 'packaging/entry_doctor_gui.py', 'graphical interface', True),
        (product.DOCTOR.updater_asset, 'packaging/entry_doctor_updater.py', 'updater', False)),
    product.QUALITY: (
        (product.QUALITY.cli_asset, 'packaging/entry_quality_cli.py', 'command line', False),
        (product.QUALITY.gui_asset, 'packaging/entry_quality_gui.py', 'graphical interface', True),
        (product.QUALITY.updater_asset, 'packaging/entry_quality_updater.py', 'updater', False)),
}


def download_name(program, name):
    return program.download_prefix + name[name.rindex('_'):]


def build(program):
    dist = os.path.join(ROOT, 'dist', program.key)
    work = os.path.join(ROOT, 'build', program.key)
    os.makedirs(work, exist_ok=True)
    sums = []
    for asset, entry, description, windowed in TARGETS[program]:
        name = asset[:-len('.exe')]
        version_file = write_version_file(os.path.join(work, name + '_version.txt'),
                                          f'{program.name} {description}', name, asset, program.name)
        command = [sys.executable, '-m', 'PyInstaller', '--noconfirm', '--clean', '--onefile',
                   '--name', name, '--paths', ROOT, '--distpath', dist, '--workpath', work,
                   '--specpath', work, '--version-file', version_file,
                   '--add-data', os.path.join(ROOT, 'mp3standardizer', 'locales') + os.pathsep
                   + 'mp3standardizer/locales']
        if windowed:
            command.append('--windowed')
        if program is product.RENAMER:
            for module in MIXXX_MODULES:
                command += ['--exclude-module', module]
        subprocess.run(command + [os.path.join(ROOT, entry)], check=True, cwd=ROOT)
        built = os.path.join(dist, asset if os.name == 'nt' else name)
        files = [built]
        if asset != program.updater_asset:
            files.append(os.path.join(dist, f'{download_name(program, name)}_{__version__}{os.path.splitext(built)[1] if os.name == "nt" else ""}'))
            shutil.copy2(built, files[1])
        with open(built, 'rb') as f:
            digest = hashlib.sha256(f.read()).hexdigest()
        sums += [f'{digest}  {os.path.basename(path)}' for path in files]
    with open(os.path.join(dist, 'SHA256SUMS.txt'), 'w', encoding='ascii', newline='\n') as f:
        f.write('\n'.join(sums) + '\n')


if __name__ == '__main__':
    wanted = sys.argv[1:] or [p.key for p in TARGETS]
    for item in TARGETS:
        if item.key in wanted:
            build(item)
