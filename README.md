# MP3 Standardizer, MP3 Renamer, Mixxx DB Doctor and MP3 Quality Checker

Tools that bring a music library to one standard (file names `Artist - Title.mp3`, clean ID3 tags, covers) and keep the Mixxx database in step with the files. Four programs are built from one core. Three of them work on the files and the database:

| | **MP3 Renamer** | **Mixxx DB Doctor** | **MP3 Standardizer** |
|---|---|---|---|
| For | anyone with MP3 files | Mixxx users | Mixxx users |
| Standardizes names and tags on disk | yes | no | yes |
| Checks and heals the Mixxx database | no | yes | yes |
| Both steps in one run | | | yes |
| Windows files | `mp3renamer_gui_X.Y.Z.exe`, `mp3renamer_cli_X.Y.Z.exe` | `mixxx_db_doctor_gui_X.Y.Z.exe`, `mixxx_db_doctor_cli_X.Y.Z.exe` | `mp3std_gui_X.Y.Z.exe`, `mp3std_cli_X.Y.Z.exe` |
| Command | `mp3rename` | `mixxxdoctor` | `mp3std` |
| Release tag | `renamer-vX.Y.Z` | `doctor-vX.Y.Z` | `vX.Y.Z` |
| Data folder (Windows) | `%LOCALAPPDATA%\MP3Renamer` | `%LOCALAPPDATA%\MP3Standardizer` | `%LOCALAPPDATA%\MP3Standardizer` |

The fourth, **MP3 Quality Checker**, lists tracks with a low bitrate and makes a web page with search links: `mp3quality_gui_X.Y.Z.exe`, `mp3quality_cli_X.Y.Z.exe`, the command `mp3quality`, the release tag `quality-vX.Y.Z`, the data folder `%LOCALAPPDATA%\MP3Quality`.

Releases also have the same files without a number in the name. They are for the automatic update.

Each program is installed and updated on its own; none needs the others. All have a window, a command line and the same language packs. A fix in the shared code reaches every program that uses it, because one commit builds all four releases.

Mixxx DB Doctor works with the log of MP3 Standardizer and also reads the log of MP3 Renamer, so **MP3 Renamer and then Mixxx DB Doctor** gives the same result as MP3 Standardizer.

Current version: **1.4.1**. Interface languages: English and Russian; [more can be added](#languages) without changing the code.

---

## Installation

**Windows:** download the programs from **[paurock.github.io/mp3-standardizer](https://paurock.github.io/mp3-standardizer/)**. The step-by-step guide is there and here: **[English](docs/guide.en.md)**, **[Русский](docs/guide.ru.md)**. Python is not required. All versions are in [Releases](https://github.com/paurock/mp3-standardizer/releases).

**From source (Windows, Linux, macOS).** Python 3.8+ is required; Tkinter only for the windows.

```shell
python -m pip install .
mp3rename gui      # standalone renamer
mixxxdoctor gui      # checks and heals the Mixxx database
mp3quality gui     # finds tracks with a low bitrate
mp3std gui         # names and the database in one program
```

Installing from source adds all commands. The windows are designed for Windows; on other systems the command line is the main way to work.

---

## MP3 Renamer

1. Choose a folder with MP3 files.
2. Tick **Preview only** to see the result first, if you like.
3. Click **Standardize**.

```shell
mp3rename standardize "D:\Music\New" --preview
mp3rename standardize "D:\Music\New"
```

## Mixxx DB Doctor

1. Close Mixxx and wait until other programs finish with your files.
2. Start the program. It checks the library at once and shows what it found.
3. Click **Heal**.

```shell
mixxxdoctor check
mixxxdoctor heal --apply
```

What it repairs is described in [Healing](#healing).

---

## MP3 Quality Checker

1. Choose the whole Mixxx library or a folder, and the bitrate: 320 kbit/s by default.
2. Click **Find**. The list shows every track below it, the worst first. `~245 VBR` is the average of a variable bitrate. It is compared by quality: about 245 counts as 320, 225 as 256, 190 as 192.
3. Click **Save as a web page…** and open the page. Choose where to search at the top and click a track. **Save as JSON…** saves the same list for other programs: artist, title, length, file name and path.

```shell
mp3quality scan
mp3quality scan "D:\Music" --below 256 --html list.html
```

It reads the bitrate of the file and cannot hear whether a 320 kbit/s file was made from a worse one.

---

## MP3 Standardizer

After files are renamed by hand or by another program, Mixxx loses them: the database keeps the old paths, and cues and BPM stay with the old records. This program renames the files and then moves the existing records to the new paths.

1. **Close Mixxx** and keep it closed until the database update is finished.
2. **Step 1.** Click **Choose files or folder…** and select MP3 files, or select nothing and click **Select** to take the open folder. Set the options.
3. **Step 2.** Uncheck the tracks you do not want to process.
4. **Step 3.** Keep the database update ticked or turn it off, then start.
5. **Step 4.** Read the summary; **Show details** contains the full log.

The stages are also available separately: `mp3std gui standardize` and `mp3std gui update-db`, or the `.cmd` files in the repository root.

If something went wrong (the run was interrupted, folders were moved, Mixxx was opened too early), click **Check and heal an interrupted process**. See [Healing](#healing).

---

## What standardization does

- File name: `Artist - Title.mp3`; removes `_`, numeric tails, site ads and characters that Windows forbids.
- Tags: ID3v2.3 (UTF-16) `TIT2`, `TPE1`, `TRCK`, `TALB`, `TPOS`, `TDRC`, `TCON`; outdated `TYER`/`TDAT` and ID3v1 are removed. Useful extra frames are kept: `TBPM`, `TLEN`, `TPE2`, `TCOM`, `TIT1`, `TPUB`, `TSRC`, `TKEY`, `TXXX`, `GEOB`, `POPM`, `PCNT`.
- Russian text in a wrong encoding (“Êèíî”, “Ðšð¸ð½ð¾”, Chinese characters instead of letters) is repaired in tags and names.
- Titles are converted to Title Case; short artist names and dotted initials keep their case.
- Optionally looks up a missing album, year, genre and cover in Deezer and iTunes.
- Optionally numbers files `10.`, `20.`, … in the order they were added and writes `TRCK`.
- The audio is never changed; this is verified by MD5.
- Files that already follow the standard are skipped, so repeated runs are safe.

A file is marked **need review** when the year or album could not be determined, the name looks like a transliteration, or the online lookup failed. If the artist or title is missing, the file is left unchanged.

### Options

| Window | Command line | |
|---|---|---|
| Include subfolders | `--recursive` | |
| Number files | `--number` | by the time the files were added |
| Look up album / year / genre / cover | `--no-online` turns it off | |
| Preview only | `--preview` | changes nothing |
| Skip files that are already processed | `--reprocess` turns it off | by the rename log; on by default |
| Write Russian names in Cyrillic | `--fix-translit` | “Gruppa Krovi” → “Группа Крови” if a catalog confirms the artist, the title and the length; off by default |
| On a conflict, keep the file with more Mixxx cues | `--prefer-cued` | MP3 Standardizer only, off by default; the other file is deleted for good |
| On a conflict, keep the file with the higher bitrate | `--prefer-bitrate` | if the number of cues is the same; off by default; the other file is deleted for good |

### No backups

**The program does not make copies of your files.** Each new file is written completely to a temporary file in the same folder, its audio is checked, and only then it replaces the old one in a single step. A failure leaves either the old file or the finished new one.

A **merge deletes a file for good**; the window says so and asks for confirmation. If you want copies, make them yourself before the run.

Each run writes `reports/<date_time>_<folder>/` with `report.txt` and the log lines of that run to the data folder. The `backup` folder of older versions is no longer used. The program does not touch it; delete it when you do not need it.

### Name conflicts

If two files in one folder would get the same name, a comparison window opens:

- **Keep both files** (default): the second one gets the year or a `(2)` suffix;
- **Merge: keep A** or **keep B**: the other file is deleted without a copy, after a confirmation;
- **Skip**: the file is not changed;
- **Decide later**: the run goes on and the question is asked again at the end.

The command line keeps both files, or skips the file with `--on-conflict skip`.

**Choosing automatically.** Two options answer for you; the other file is deleted without a copy. What happens with both on:

| The two files | Result |
|---|---|
| Lengths differ by more than 3 seconds | the window opens: probably different versions of the track |
| One has more cues, its bitrate is the same or higher | that file is kept |
| One has more cues, but the other has a higher bitrate | the window opens |
| The same number of cues, different bitrate | the file with the higher bitrate is kept |
| The same number of cues and the same bitrate | either is kept, the files are equal |

With only **more cues** on, the bitrate is not looked at, and the window opens if the numbers are equal. With only **higher bitrate** on, the window opens if the numbers of cues differ.

- Only cues you set count: hotcues, saved loops and jumps. Mixxx adds the main cue, intro and outro to analyzed tracks by itself, so those are ignored.
- The bitrate is the average of the file; differences below 5 % do not count. The program cannot tell a real 320 kbit/s file from one converted from a worse source.
- The cues of the deleted file are dropped. Its playlists, crates and play count go to the kept track, and so do the rating, color and comment if the kept one has none.
- The window also opens if something would be lost: both files have a different rating, color, comment or locked beatgrid; the better file is not in Mixxx, but the other one has playlists or a rating; the cues of a file are not known, for example after it was moved by hand.
- If you add cues to the record of the deleted file before the database is updated, the record stays and is reported as a conflict.

---

## Interrupted runs

Every step is written to a journal before it is made. If the program is closed, the computer loses power, the drive is disconnected or the disk becomes full, the run can be continued **from the same file**, with the same options and numbering:

- **window:** click **Continue from where it stopped** on the summary step or in the banner at the next launch. Nothing has to be selected again;
- **command line:** `mp3std resume` or `mp3rename resume` (`--list` shows the interrupted runs, `--discard` forgets them).

**Stop after the current file** stops a run safely; closing the window does the same. Free space is checked before each file. A locked or damaged file does not stop the run: it stays in the queue and is tried again when the run is continued. Files that are already done are not processed again.

**A run started by a version before 1.2.0** has no **Continue** button, because those versions did not save the state of the run. Choose the same folder and options again: files that are done are skipped by the log, and the database gets the changes of both runs.

### One window

Only one window can work with a data folder. Launching the program again shows the window that is already open, even if it is minimized, together with a question that waits for an answer. A minimized window also shows itself when it has a question. If the open window does not respond, you can wait or, after a confirmation, close it by force; a second one never starts beside it. The window and the command line cannot change files at the same time either.

The data folder has `events.log` with launches and window events; `mp3std doctor` shows the process and the state of the window.

---

## Healing

**Mixxx DB Doctor** (`mixxxdoctor check`, `mixxxdoctor heal --apply`), or **Check and heal an interrupted process** in MP3 Standardizer (`mp3std heal`), finds and repairs:

- steps interrupted by a crash, and temporary files left by it;
- renames and merges that are in the log but not in the Mixxx database, from any number of earlier runs, including after you restore an older database;
- files moved to another folder after processing: they are found by size and `audio_md5`;
- the results of opening Mixxx too early: tracks marked as missing and duplicates added by its rescan. The original record with your cues, playlists, rating and history stays with its ID and gets the right path. If a duplicate has data of yours, the data is moved to the original record; if it is not clear what to keep, both stay and a conflict is reported.

- files you moved by hand: they are found by the same name and size if there is exactly one match. Their metadata in Mixxx is not changed;
- lost tracks whose file has another name and size: they are found by artist, title and length (up to 2 seconds of difference) if there is exactly one such file. Otherwise similar files are only listed;
- wrong "missing" marks, second records of one file, rows that refer to missing tracks.

It also lists what only you can decide: tracks whose files are nowhere to be found, tracks on a drive that is not connected, and files Mixxx does not know yet. **Read every MP3 file** (`--deep`) finds files without MP3 audio inside; it takes long on a large library.

Wait for an older MP3 Standardizer (before 1.2.0) to finish and close it first: it does not know about the locks. On Windows the programs refuse to work beside it.

The check changes nothing and shows what was found. Changes are made only after you click **Heal** (`--apply`), with Mixxx closed. Healing can be repeated: with nothing to repair it changes nothing. Then the interrupted run can be continued.

---

## Languages

Choose the language in the window, with `--lang ru`, or with the `MP3STANDARDIZER_LANG` variable. By default the system language is used if there is a pack for it, and English otherwise.

A language pack is one JSON file. To use a third-party pack, put it in the `locales` folder inside the data folder and restart the program; nothing needs to be reinstalled. Packs contain only text and cannot run code; missing messages are shown in English. See [CONTRIBUTING.md](CONTRIBUTING.md#translations) for how to make one.

---

## How the Mixxx database is updated

- The preview comes first; the changes are applied only after confirmation, with Mixxx closed.
- **All changes are made in one transaction.** `PRAGMA integrity_check` and the references are checked before it is completed; on any error, or if Mixxx is started meanwhile, everything is rolled back. The database is not copied unless you set `MIXXX_BACKUP_DIR` or `--backup-dir`.
- The whole rename log is applied, not only the last run. Changes that are already in the database are skipped, so the update can be repeated. Logs of older versions are read as they are.
- The new file for a record is found by the exact path from the log, then by the folder from the database plus the new name and `audio_md5`, then by `audio_md5` across the library (`--no-scan` turns the last one off). A changed library root, for example `F:` → `G:`, is handled too.
- **Updated:** `location`, `filename`, `directory`, `filesize`, `fs_deleted`, `needs_verification` in `track_locations`; non-empty `artist`, `title`, `album`, `year`, `genre`, `tracknumber`, `album_artist`, `composer`, `grouping` in `library`.
- **Never changed:** cues and hotcues, BPM, beatgrid, key, rating, color, comment, playlists, crates, history, ReplayGain, cover, analysis. IDs stay the same. Duplicates added by a Mixxx rescan are merged into the original record, see [Healing](#healing).
- Conflicts (path taken by another track, different audio, several candidates, two tracks for one path) are not applied and go to the report.
- `--move-old` moves old duplicate files to `Desktop\MP3Standardizer_old_files` after a successful update, if the database no longer refers to them and the audio is identical.

---

## Command line

```shell
mp3std standardize PATH...     # names and tags only
mp3std update-db [--apply]     # database by the log; a preview without --apply
mp3std run PATH... [--yes]     # both stages
mp3std resume                  # continue an interrupted run
mp3std heal [--apply]          # check and repair; only a check without --apply
mp3std doctor                  # version and detected paths
```

`mixxxdoctor` has `check`, `heal`, `info` and `gui`. `mp3rename` has `standardize`, `resume`, `doctor` and `gui`. Add `--help` for all options and `--json` for machine-readable output. Exit codes: `0` success, `1` error, `2` wrong arguments or refusal, `3` done with remarks. More in [AGENTS.md](AGENTS.md).

| Variable | Purpose |
|---|---|
| `MP3STANDARDIZER_DATA_DIR` | data folder (settings, log, journals, reports) |
| `MP3STANDARDIZER_LANG` | interface language |
| `MP3STANDARDIZER_LOG` | rename log |
| `MP3STANDARDIZER_UPDATE_CHECK` | update check: `1` on, `0` off |
| `MIXXX_DB_PATH` | Mixxx database |
| `MIXXX_BACKUP_DIR` | copy the database here before updates; no copy if not set |
| `MIXXX_OLD_DUPES_DIR` | old duplicate files |

## Self-update

The built EXE files check GitHub Releases at most once a day and offer to install a new version. Each program sees only its own releases. The download is installed only if its SHA-256 matches `SHA256SUMS.txt` from the release; the old version is kept in `.update_backup`. Without the internet the check is skipped. To turn it off: `--no-update-check`, `MP3STANDARDIZER_UPDATE_CHECK=0` or `"update_check": false` in `settings.json`.

## Limitations

- MP3 only.
- Without a tag the genre is guessed, and the album and year found online are sometimes those of a reissue.
- Cues of two records are not combined during a merge.
- The cover in the Mixxx database is not updated.
- The online lookup sends the artist and title to Deezer, iTunes and MusicBrainz. Turn it off if you do not want that.

Do not publish `mixxxdb.sqlite`, `rename_log.jsonl`, `settings.json` or the `reports` and `sessions` folders: they contain paths and data of your library.

## License

[MIT](LICENSE) © 2027 MP3 Standardizer contributors. Provided as is, without warranty. Keep your own backups.
