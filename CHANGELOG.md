# Changelog

All notable changes. The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow [Semantic Versioning](https://semver.org/).

## [1.4.2] - 2027-01-02

### Added

- MP3 Quality Checker saves the list as JSON too: artist, title, length, file name and path. The button is next to **Save as a web page…**.

### Fixed

- MP3 Quality Checker rounds the length of a track to the nearest second instead of dropping the fraction.

## [1.4.1] - 2027-01-02

### Changed

- MP3 Quality is now called **MP3 Quality Checker**. The file names and the `mp3quality` command are the same.
- On its web page the search query is only the artist and the title, separated by a space. The fields for extra words and for one site are removed.
- A variable bitrate is compared by quality: an average of about 245 kbit/s counts as 320, 225 as 256 and 190 as 192. Files made with LAME -V0 always count as 320.

## [1.4.0] - 2027-01-02

### Added

- **MP3 Quality**, a new program: finds tracks with a low bitrate in the whole Mixxx library or in a folder, shows the bitrate of each and saves the list as a web page. On the page every track is a search link; you choose the search engine or a music store, can limit the search to one site and mark what you have replaced. Commands: `mp3quality scan`, `--below`, `--html`. Files and the database are not changed.
- Mixxx DB Doctor finds lost tracks under another file name and with another size: by artist, title and length. Rating, cues, playlists and history stay. If the length differs or there are several such files, nothing is changed and the report lists them.
- Files for downloading have the version in the name, for example `mp3std_gui_1.4.0.exe`. The automatic update puts the new number into the name. The files without a number are the same programs; earlier versions need them to update.

### Changed

- **MP3 Doctor is now called Mixxx DB Doctor**, because it heals the Mixxx database, not MP3 files. The new command is `mixxxdoctor`; `mp3doctor` still works, and an installed MP3 Doctor updates as before.

### Fixed

- A track stayed missing if the log knew its new name but the file had been replaced or renamed again since then.
- If the same track was in two folders, the database update could move the record of one copy to the other one, although both files were in place, and combine the two records.
- On Windows and macOS a track stayed missing in Mixxx if only the letter case of its file name had changed.

## [1.3.0] - 2027-01-02

### Added

- On a name conflict the file with the higher bitrate can be kept automatically if the number of cues is the same: a checkbox and `--prefer-bitrate`. If the bitrate is the same too, one of the two equal files is kept. Also in MP3 Renamer.
- Russian names in Latin letters can be written in Cyrillic: a checkbox and `--fix-translit`. “Kino - Gruppa Krovi” becomes “Кино - Группа Крови” if a music catalog has the same artist, title and length. If the spelling is not found, the name stays and the report suggests one.
- Reports can be saved as text files: **Save the renaming report…** as soon as the files are finished, and **Save the database report…** after the database update. MP3 Renamer, MP3 Doctor, the healing window and the separate windows have **Save the report…**.
- The conflict window shows the bitrate.
- Website with downloads and a guide: https://paurock.github.io/mp3-standardizer/

### Changed

- The first step shows a message only if something has to be done first: an unfinished run or a file step that was interrupted. If the Mixxx database only lags behind the files, nothing is shown, because the next run updates it.
- The program always asks if two files with the same name differ in length by more than 3 seconds: these are probably different versions of a track. It also asks if both options are on and the file with more cues has the lower bitrate.
- During the database update the window says not to close it and cannot be closed. Before, it still said that it could. It also says what to do after a power cut, a crash or a hang, and the next launch says that only the database is left.
- The language selector is labeled in English too, so it can be found in any language.

### Fixed

- **Russian names turned into “Êèíî”** if the tags of a file were in Windows-1251, and into Chinese characters if they were in UTF-16 with a wrong byte order. Such tags are read correctly now. Files that an earlier version has renamed this way are repaired by the next run on the same folder; they are not skipped.
- The remaining time was far too short if many files were already processed, and was shown as “0:02” without units. Now only files that need work are counted, by the speed of the last ones, without the time of waiting for your answers. The window shows the time passed, left and in total.
- The language could be changed only on the first step; on the other steps and during a run a click on the selector did nothing. Now it works at any moment and keeps the step, the progress and the result.

## [1.2.0] - 2027-01-02

### Added

- **MP3 Renamer**, a standalone program that standardizes MP3 files without Mixxx: `mp3renamer_gui.exe`, `mp3renamer_cli.exe`, the `mp3rename` command. It has its own releases (`renamer-vX.Y.Z`), updates and data folder and is built from the same core as MP3 Standardizer.
- **MP3 Doctor**, a separate program that only checks and heals the Mixxx database: `mp3doctor_gui.exe`, `mp3doctor_cli.exe`, the `mp3doctor` command. It also reads the log of MP3 Renamer.
- The check compares the whole library with the disk, not only the log: finds files moved by hand, lists missing tracks, unavailable drives and unknown files, and with `--deep` files without MP3 audio.
- **Check and heal an interrupted process** (button and `mp3std heal`): finds unfinished steps, renames missing in the Mixxx database, moved folders, and the duplicates and missing tracks left by a Mixxx rescan. Shows what it found first and changes nothing until confirmed.
- **Interrupted runs can be continued** from the same file after a crash, a closed window, a power cut, a disconnected drive or a full disk, without selecting files again: a button in the window, `resume` on the command line. Files with errors are tried again.
- **Stop after the current file** button; closing the window does the same. Progress shows counters, speed and remaining time.
- **Only one window per data folder.** Launching the program again shows the open window, restored from the taskbar as it was, instead of starting a second copy. Files and the database are changed by one process at a time.
- A minimized window shows itself when it has a question. Before, a name conflict in a minimized window looked like a hang.
- "Decide later" in the name conflict window: the run goes on and asks at the end.
- Files that are already processed according to the log are skipped (`--reprocess` turns this off).
- `events.log`, and the state of the open window in `doctor`.
- **Interface languages**: English and Russian, switched in the window, with `--lang` or with `MP3STANDARDIZER_LANG`. Language packs are JSON files; third-party packs are picked up from the `locales` folder in the data folder.
- The option to keep the file with more Mixxx cues is also in the separate standardization window.

### Changed

- **No more backups.** Files are replaced in one step through a temporary file next to them, and nothing is copied to `backup`, including files deleted by a merge: that deletion is permanent and needs a confirmation. Reports are in `reports`. The existing `backup` folder is not touched and can be deleted.
- **The Mixxx database update catches up with the whole log** in one transaction that is rolled back on any error, and can be repeated. The database is copied only if `MIXXX_BACKUP_DIR` or `--backup-dir` is set.
- Duplicates added by a Mixxx rescan are merged into the original record, which keeps its ID, cues, playlists, rating and history.
- Logs (`rename_log.jsonl`) of older versions are read without conversion. A run that an older version did not finish is taken over: choose the same folder, finished files are skipped and the database catches up.
- Free space is checked before the run and before each file; the online lookup has short timeouts and pauses when there is no connection.
- **On a conflict the option keeps the file with more cues** (before: only if the other one had none). Only cues set by the user count: Mixxx adds the main cue, intro and outro by itself, and because of them the option almost never worked. Playlists, crates and the play count of the deleted file go to the kept track. With equal numbers, or a different rating, color or comment on both sides, the program asks.
- One locked or damaged file no longer stops the whole run.
- Code, comments, documentation and `.cmd` file names are in English. The default interface language follows the system.
- New file and folder names: `report.txt`, `MP3Standardizer_old_files` (an existing folder with the old name is still used).

### Fixed

- Cues of a file renamed by an earlier run were not found on a name conflict until the database was updated, so the file looked as if it had none.
- A file renamed right before a crash was missing from the log, so its path could not be updated in Mixxx.
- A log line cut off by a crash damaged the next one.
- A full disk (`WinError 112`) stopped the program with an error and lost the progress.
- Two copies of the program could change the same files, log and database at once.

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
