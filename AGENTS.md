# Instructions for agents (installing and using the command line)

How agents and developers install and use the command line without a window. It works on Windows, Linux and macOS.

- `mp3std`: MP3 Standardizer, works with the Mixxx library.
- `mixxxdoctor` (formerly `mp3doctor`, which still works): Mixxx DB Doctor, only checks and heals the Mixxx database; never renames files.
- `mp3rename`: MP3 Renamer, standalone; never reads or changes the Mixxx database.
- `mp3quality`: MP3 Quality Checker, lists tracks with a low bitrate; changes nothing.

## Installation

On Windows without Python, download `mp3std_cli_X.Y.Z.exe`, `mp3renamer_cli_X.Y.Z.exe` (the `mp3rename` command), `mixxx_db_doctor_cli_X.Y.Z.exe` (`mixxxdoctor`) or `mp3quality_cli_X.Y.Z.exe` from [Releases](https://github.com/paurock/mp3-standardizer/releases).

With Python 3.8+: `python -m pip install "git+https://github.com/paurock/mp3-standardizer"`, or from a copy of the repository:

```shell
python -m pip install -e .
mp3std --version
mp3rename --version
mixxxdoctor --version
```

Without installation: `python -m mp3standardizer ...`, `python -m mp3standardizer.doctor ...` and `python -m mp3standardizer.renamer ...`.

Use `--lang en` (or `MP3STANDARDIZER_LANG=en`) for stable English output.

## Working for a user

1. Ask the user to close Mixxx and to copy `mixxxdb.sqlite`. The programs make no copies.
2. Show the changes first and wait for consent: `mp3std standardize PATH --preview --json`, `mixxxdoctor check --json`.
3. Then apply them: `mp3std run PATH --yes --json` (names and the Mixxx database) or `mp3rename standardize PATH --json` (names only).
4. Do not add `--prefer-*` options by yourself: with them one of two files with the same name is deleted for good.
5. Check the exit code and show the user what needs review.

## Commands

### `standardize PATH... [options]` (both programs)

Standardize MP3 names and tags (folders or files).

- `--recursive`: include subfolders.
- `--number`: number files `10.`, `20.`, … by the time they were added.
- `--no-online`: no Deezer/iTunes lookup.
- `--preview`: show the actions, change nothing.
- `--reprocess`: also process files that the rename log lists as done (skipped by default).
- `--on-conflict keep-both|skip`: what to do on a name conflict (default `keep-both`).
- `--fix-translit`: both renaming programs; write Russian names that are in Latin letters in Cyrillic if the online catalogs confirm the spelling.
- `--prefer-bitrate`: both renaming programs; with the same number of cues keep the file with the higher bitrate (any of two equal files) and delete the other one. Together with `--prefer-cued`, a file with more cues but a lower bitrate is not chosen automatically. Files that differ in length by more than 3 s are never merged automatically.
- `--prefer-cued`: `mp3std` only; keep the file with more user-set Mixxx cues and delete the other one; equal numbers follow `--on-conflict`.
- `--json`: JSON summary on stdout, the log goes to stderr.

### `resume [--list] [--discard] [--yes] [--json]` (both programs)

Continue the latest interrupted run from the same file with its original options. `--list` only lists the runs, `--discard` forgets them.

### `mixxxdoctor check`, `mixxxdoctor heal [--apply] [--yes]`, `mp3std heal [--apply] [--yes]`

Check the log, the disk and the Mixxx database after an interruption, moved folders or a Mixxx rescan. Changes nothing without `--apply`. Options: `--deep` (read every MP3 file), `--no-scan`, `--db PATH`, `--log PATH`, `--json`. `mp3std heal` has the alias `check-and-heal`; `mixxxdoctor info` shows the version and paths.

### `mp3quality scan [PATH...] [--below 320] [--html FILE] [--json]`

List the MP3 files below a bitrate, the worst first: of the folders, or of the Mixxx library if no path is given. `--html` saves a page with a search link for each track. Mixxx may stay open.

### `mp3std update-db [options]`

Preview or apply all changes of the rename log that are missing in the Mixxx database. Can be repeated.

- `--apply`: apply the changes (preview otherwise).
- `--yes`: do not ask for confirmation.
- `--db PATH`, `--log PATH`, `--backup-dir DIR`, `--old-dupes-dir DIR`: override the paths. The database is copied only if `--backup-dir` or `MIXXX_BACKUP_DIR` is set.
- `--move-old`: move old duplicate files after a successful update.
- `--no-scan`: do not search the whole library for a file.
- `--json`

### `mp3std run PATH... [options]`

Standardization and then the database update. Options of `standardize` and `update-db`, plus `--no-db`.

### `doctor [--json]`, `gui` (both programs)

Show the version, the paths and the open window (`instance` in JSON); open the window or show the one that is already open. `mp3std gui [pipeline|standardize|update-db]`.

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
mp3std update-db --apply --yes
```

## Safety

- Close Mixxx before changing files or the database. `mp3std` checks this and refuses to work otherwise.
- Use copies of the database and music for tests.
- No copies of music files are made. A merge deletes a file for good; the command line never merges unless `--prefer-cued` or `--prefer-bitrate` is given.
- Only one process at a time changes files of a data folder; another one exits with code `1`.

## Development

**Before you write or change code, read [STANDARD.md](STANDARD.md)**: principles, code style, safety, interface, tests, releases and a checklist for a new program.

Tests: `python -m unittest discover -s tests`. Languages: `python tools/i18n_tool.py check`. Architecture and rules: [CONTRIBUTING.md](CONTRIBUTING.md). Options shared by both programs are defined in `mp3standardizer/cli_common.py`, those of `mp3std` in `mp3standardizer/cli.py`.
