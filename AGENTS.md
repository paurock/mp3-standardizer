# Instructions for agents (installing and using the command line)

How agents and developers install and use the command line without a window. It works on Windows, Linux and macOS.

- `mp3std`: MP3 Standardizer, works with the Mixxx library.
- `mp3rename`: MP3 Renamer, standalone; never reads or changes the Mixxx database.

## Installation

```shell
python -m pip install -e .
mp3std --version
mp3rename --version
```

Without installation: `python -m mp3standardizer ...` and `python -m mp3standardizer.renamer ...`.

Use `--lang en` (or `MP3STANDARDIZER_LANG=en`) for stable English output.

## Commands

### `standardize PATH... [options]` (both programs)

Standardize MP3 names and tags (folders or files).

- `--recursive`: include subfolders.
- `--number`: number files `10.`, `20.`, … by the time they were added.
- `--no-online`: no Deezer/iTunes lookup.
- `--preview`: show the actions, change nothing.
- `--backup`: copy every original to the run folder before changing it (off by default).
- `--on-conflict keep-both|skip`: what to do on a name conflict (default `keep-both`).
- `--prefer-cued`: `mp3std` only; keep the file with user-set Mixxx cues if only one of the two has them.
- `--json`: JSON summary on stdout, the log goes to stderr.

### `resume [--list] [--discard] [--yes] [--json]` (both programs)

Continue the latest interrupted run from the same file with its original options. `--list` only lists the runs, `--discard` forgets them.

### `mp3std update-db [options]`

Preview or apply the Mixxx database update from the rename log.

- `--apply`: apply the changes (preview otherwise).
- `--yes`: do not ask for confirmation.
- `--db PATH`, `--log PATH`, `--backup-dir DIR`, `--old-dupes-dir DIR`: override the paths.
- `--move-old`: move old duplicate files after a successful update.
- `--no-scan`: do not search the whole library for a file.
- `--json`

### `mp3std run PATH... [options]`

Standardization and then the database update. Options of `standardize` and `update-db`, plus `--no-db`.

### `doctor [--json]`, `gui` (both programs)

Show the version and paths; open the window. `mp3std gui [pipeline|standardize|update-db]`.

## Exit codes

- `0`: success.
- `1`: error, or the run was interrupted (continue with `resume`).
- `2`: wrong arguments or a refused action (for example, no `--yes` without a terminal).
- `3`: done with remarks (tracks to review, conflicts, warnings).

## Environment variables

`MP3STANDARDIZER_DATA_DIR`, `MP3STANDARDIZER_LANG`, `MP3STANDARDIZER_LOG`, `MP3STANDARDIZER_UPDATE_CHECK`, `MIXXX_DB_PATH`, `MIXXX_BACKUP_DIR`, `MIXXX_OLD_DUPES_DIR`. See README.md.

Safe use on a copy of the database:

```powershell
$env:MP3STANDARDIZER_DATA_DIR = "C:\Temp\data"
$env:MIXXX_DB_PATH = "C:\Temp\mixxxdb_copy.sqlite"
$env:MIXXX_BACKUP_DIR = "C:\Temp\backup"
mp3std update-db --apply --yes
```

## Safety

- Close Mixxx before changing files or the database. `mp3std` checks this and refuses to work otherwise.
- Use copies of the database and music for tests.
- Originals are not copied unless `--backup` is given.

## Development

Tests: `python -m unittest discover -s tests`. Languages: `python tools/i18n_tool.py check`. Architecture and rules: [CONTRIBUTING.md](CONTRIBUTING.md). Options shared by both programs are defined in `mp3standardizer/cli_common.py`, those of `mp3std` in `mp3standardizer/cli.py`.
