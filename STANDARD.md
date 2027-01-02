# Standard for the DJ tools

How every program of this family is designed, written, tested and released. It is for people and AI agents who add a program or change one. The reference is this repository: when something is not described here, do it as the existing programs do. MP3 Quality Checker is the smallest complete example.

**Must** is a rule. **Should** allows an exception if the pull request explains it.

## 1. Principles

1. **The user's music and data come first.** No crash, power cut or wrong click may damage a file, a cue or a playlist.
2. **Look, show, ask, change.** A program first only reads and shows what it found. It changes something only after an explicit click or `--apply`.
3. **One program, one job.** The name says what it works on. Use "MP3" for files and "Mixxx DB" for the database.
4. **If in doubt, do nothing.** When two answers are possible, leave both, list them in the report and let the user decide.
5. **Repeating is safe.** A second run on a finished library changes nothing.
6. **For a DJ, not a programmer.** One window, one main button, plain words, no settings that can be guessed.
7. **Small and local.** No account, no telemetry, no background process. Anything sent to the internet is named in the interface and can be turned off.
8. **Reuse the core.** Fix or extend shared code instead of copying it.

## 2. Where a new program lives

A program that works with MP3 files or the Mixxx library **must** be in this repository and share the core, version and release. A separate repository is only for a tool with nothing in common; it follows the same standard.

| Part | Place |
|---|---|
| Work, without any interface | `mp3standardizer/core/<name>.py` |
| Command line | `mp3standardizer/<name>/cli.py`, `__init__.py`, `__main__.py` |
| Window | `mp3standardizer/ui/<name>_app.py` |
| EXE entry points | `packaging/entry_<name>_{cli,gui,updater}.py` |
| Tests | `tests/test_<name>.py` |

Dependencies go one way: `ui` and `cli` use `core`; `core` never imports them, prints, opens a window or asks a question. It takes callbacks (`progress`, `should_stop`, a resolver for questions) and returns plain dictionaries and lists.

## 3. Names

| What | Pattern | Example |
|---|---|---|
| Program | plain English, title case | MP3 Quality Checker |
| Command | one lower-case word | `mp3quality` |
| EXE for the automatic update | `<prefix>_{gui,cli,updater}.exe`, never changes | `mp3quality_gui.exe` |
| EXE for people | the same with the version | `mp3quality_gui_1.4.2.exe` |
| Release tag | `<key>-vX.Y.Z`; `vX.Y.Z` only for MP3 Standardizer | `quality-v1.4.2` |
| Data folder | its own, in `%LOCALAPPDATA%` | `MP3Quality` |

If a program is renamed, its asset names, tags and old command **must** keep working, or installed copies stop updating.

## 4. Code

- Python 3.8+, standard library. A new dependency needs a reason in the pull request. Windows, Linux and macOS for the core and the command line; the windows are designed for Windows.
- Code, comments, documentation and commits are in English. No Cyrillic in the source except in the files listed in `tests/test_i18n.py`.
- Lines up to 120 characters, 4 spaces, single quotes, `snake_case`, `_private` helpers, constants at the top with a comment that says why this value.
- Every module starts with a docstring: what it does, what it never does, its main functions. A function has one when its name is not enough.
- Comments explain **why**, not what. No commented-out code and no TODO without an issue.
- Short functions and simple data. No class without state, no abstraction for one use, no option nobody asked for.
- Catch an exception only where something useful can be done, and say what. An unreadable file is one line of the report and never stops the run. A full or disconnected disk stops it (`fsutil.is_fatal_disk_error`).
- Compare paths with `fsutil.norm_key`, keep their letter case, and convert them for the database with `to_db_path` and `from_db_path`.

## 5. Files and the Mixxx database

- Write through a temporary file and an atomic replace: `fsutil.write_file_atomic`.
- Sound is never changed. After rewriting tags the audio MD5 **must** be the same.
- Change files, the log and the database only inside `instance.work_lock()`.
- Before a file step write the intent to the session journal, so that an interrupted run can be continued.
- Open the database read-only (`mixxx.MixxxDB`). Write only with Mixxx closed, in the one transaction of `updater.apply_plan()`, with an integrity check before the commit.
- Keep cues, loops, BPM, rating, color, playlists, crates and history. Delete a record only after its user data has been moved to the one that stays.
- Make no backups by default; the guide tells the user how to copy `mixxxdb.sqlite`. Old backups are never touched.
- A file is deleted only by the user's choice, and the interface says that it is for good.

## 6. Window

- Tkinter with `ui/theme.py`, no colors or fonts in the window code. One accented button per step: the next thing to do.
- The title is `<Program> · vX.Y.Z`. At the top: one or two sentences on what the program does and whether it changes files. The language selector is at the top right, works at any step and keeps the result.
- Start through `ui/single_instance.py`: a second launch shows the open window. Show messages through `ui/dialogs.py`.
- Long work runs in a thread and talks to the window only through a queue. Tk objects are used only in the thread that made them.
- Show what is being done, how many of how many, and a **Stop** button. Show the remaining time if it takes minutes. Reading can be dropped at any moment; a window that is writing the database does not close and says so once.
- Every result can be saved with a button whose name says the format: **Save the report…**, **Save as a web page…**, **Save as JSON…**. The dialog opens on the desktop with a ready file name.

## 7. Words and languages

- Wrap interface text in `tr('Found: {count}', count=n)` with a literal string. English and Russian **must** be complete: `python tools/i18n_tool.py update ru`, translate, `python tools/i18n_tool.py check`.
- Plain verbs, sentence case. A button says what happens: "Heal", not "OK". The same action has the same name everywhere.
- Say a thing once. No message if nothing has to be done.
- An error says what happened, what is safe and what to do next. No tracebacks for expected problems.

## 8. Command line

- Everything the window does can be done in the terminal, without a display. Shared options are in `cli_common.py`: `--version`, `--lang`, `--json`, `--check-updates`, `--no-update-check`; the commands `info` with the alias `doctor` (version, paths, state of the window) and `gui` always exist; the two oldest programs have only `doctor`.
- With `--json`, stdout has JSON only and the log goes to stderr. Keys are English `snake_case`; do not rename or remove them.
- Changes need `--apply` or a command that says so, and `--yes` without a terminal.
- Exit codes: `0` success, `1` error or interrupted, `2` wrong arguments or refused, `3` done with remarks.

## 9. Files the programs save

- UTF-8. Text reports have a byte order mark and Windows line ends, for Notepad.
- JSON: a list of objects, two-space indent, letters as they are (`ensure_ascii=False`).
- A web page is one HTML file that works offline, without libraries. Text from tags is inserted as text, never as HTML.
- Colors of web pages and the site: night blue `#050b28` and `#02051a`, raspberry accent `#d1135a`, white background, text `#0b1130`.

## 10. Tests

- Every new behavior and every fixed bug has a test. For a bug, first see the test fail without the fix.
- Use generated files and a generated database from `tests/helpers.py`. Never real music, a real library or the network.
- Test the result for the user: names on the disk, rows in the database, text of the report. Check that a second run changes nothing and that user data is kept.
- A program needs tests of its core, of the command line with `--json`, and of the window from start to saving (skipped without a display).
- Check an important format with a file made by a real program, for example LAME, and not only with your own generator.
- Say plainly what was not tested. Never report a check that was not run.

## 11. Branches, versions, releases

- Work on a branch and open a pull request. Nobody pushes to `main`. Changes for the next release collect in `next`; changes of the site and documentation go to `main` in their own pull requests.
- All programs have one version, by [Semantic Versioning](https://semver.org/). Every change a user can notice gets a line in `CHANGELOG.md`, written for the user.
- **A new version merged into `main` is published at once.** Merge it only after the owner has said yes to this release, and only if no check has failed. Combine small changes into one release.
- After the release check that all releases have their files, and put the new version into the links of `docs/index.html`.

## 12. Checklist for a new program

1. `core/<name>.py` with tests, then the command line, then the window.
2. Add it to `core/product.py` (`ALL`), `pyproject.toml` (`project.scripts`) and `packaging/build.py` (`TARGETS`).
3. `.github/workflows/tests.yml`: `<command> --version`. `.github/workflows/release.yml`: the window test, its own smoke test, the number of EXE files, the upload, the checksums and the release step before MP3 Standardizer.
4. Russian translation; `python tools/i18n_tool.py check`.
5. `README.md`, `AGENTS.md`, `CHANGELOG.md`, both guides in `docs/`, and a card with a download button in `docs/index.html`.
6. All tests, with a display too: `python -m unittest discover -s tests`.
7. Look at the window and every saved page with your own eyes, in both languages.
8. Pull request: what it does, what was checked, what was not.

## 13. Not accepted

- Passwords, keys and personal paths in the code, tests or reports.
- Ads, paid features hidden in the interface, collecting data.
- Links to sites that share music without the permission of its authors.
- Weakening a safety check to make a test pass.
