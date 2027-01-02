# Changelog

All notable changes. The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow [Semantic Versioning](https://semver.org/).

## [1.2.0] - 2027-01-02

### Added

- **MP3 Renamer**, a standalone program that standardizes MP3 files without Mixxx: `mp3renamer_gui.exe`, `mp3renamer_cli.exe`, the `mp3rename` command. It has its own releases (`renamer-vX.Y.Z`), updates and data folder and is built from the same core as MP3 Standardizer.
- **Interrupted runs can be continued** from the same file after a crash, a closed window, a power cut, a disconnected drive or a full disk: a question at the next launch, `resume` on the command line. Free space is checked before each file is written.
- The window can be closed during the work: the program stops after the current file.
- **Interface languages**: English and Russian, switched in the window, with `--lang` or with `MP3STANDARDIZER_LANG`. Language packs are JSON files; third-party packs are picked up from the `locales` folder in the data folder.
- The option to keep the file with Mixxx cues is also in the separate standardization window.

### Changed

- **Originals are no longer copied to `backup` on every run.** The copy can be turned on with a checkbox or `--backup`. A file deleted by a merge is still always copied.
- Keeping the file with cues automatically counts only cues set by the user. Mixxx adds the main cue, intro and outro to analyzed tracks by itself, and because of them the option almost never worked. If the other file has playlists, crates, rating, history, a comment or a color, the program asks.
- After such a merge the record of the deleted file is removed from the Mixxx database even if Mixxx has analyzed it, so the record with the cues gets the new path.
- One locked or damaged file no longer stops the whole run.
- Code, comments, documentation and `.cmd` file names are in English. The default interface language follows the system.
- New file and folder names: `report.txt`, `merged_files`, `MP3Standardizer_old_files` (an existing folder with the old name is still used).

### Fixed

- A file renamed right before a crash was missing from the log, so its path could not be updated in Mixxx.
- A log line cut off by a crash damaged the next one.

## [1.1.4] - 2027-01-02

### Added

- Automatic choice of the file with Mixxx cues on a name conflict: `--prefer-cued` and a checkbox in the pipeline, saved in `settings.json`.
- Windows VERSIONINFO for the CLI, GUI and updater generated from the package version and checked by the release workflow.
- `mp3std_updater.exe --version`.

### Changed

- The updater is built as a console executable, so `--version` and `--help` print in a terminal.

## [1.1.3] - 2027-01-02

### Changed

- The release includes `mp3std_updater.exe` and its checksum.
- `target_asset_name` handles Windows and POSIX paths.

### Fixed

- `mp3std_updater.exe --help` with redirected output failed with `UnicodeEncodeError` and hung.
- The updater smoke test in the release workflow has a 30 s timeout.

## [1.1.2] - 2027-01-01

### Added

- Self-update from GitHub Releases: at most one check a day, SHA-256 verification, a separate updater with backup and rollback, `--check-updates`, `--no-update-check`, `MP3STANDARDIZER_UPDATE_CHECK`.

## [1.0.0] - 2027-01-01

First public release.

### Added

- Step-by-step pipeline: choosing files or a folder, track list, standardization, optional Mixxx database update, summary.
- Standardization of MP3 names and ID3v2.3 tags, ad cleanup, album/year/genre/cover lookup in Deezer and iTunes, numbering, preview, reports.
- Name conflict comparison window.
- Permanent rename log `rename_log.jsonl`.
- Mixxx database update with preview, mandatory backup, conflict report and integrity check; cues, BPM, playlists and other user data are kept.
- Recognition of empty duplicates imported by Mixxx between the two stages.
- Command line `mp3std`, windows that follow the Windows theme, tests and CI on Windows, Linux and macOS.
