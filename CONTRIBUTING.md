# Contributing

Code, comments, documentation and commit messages are in English. Interface text is English in the code and translated through language packs.

The rules for all programs of the family are in [STANDARD.md](STANDARD.md). Read it before you add a program or change the interface.

## Reporting a bug

Open an issue with the program name and version (`--version`), the Python version if you run from source, the Mixxx version, the steps to reproduce and the error text. Leave out personal paths and do not attach your music database.

## Proposing a change

1. Create a branch from `main`.
2. Test **only on copies** of the database and folders, never on your working library.
3. Run the checks:

   ```shell
   python -m unittest discover -s tests
   python tools/i18n_tool.py check
   ```

4. Open a pull request with a short description and the checks you ran.

## Architecture

- `mp3standardizer/core/`: the core, standard library only, no Tkinter.
  - Shared by both programs: `standardize`, `session` (journal for resuming), `instance` (one window, one writer), `fsutil`, `library`, `files`, `paths`, `settings`, `product`, `selfupdate`.
  - MP3 Standardizer only: `mixxx`, `updater`, `heal`, `audit`, `pipeline` (Mixxx DB Doctor uses all but `pipeline`).
- `mp3standardizer/cli_common.py`: command-line code shared by both programs; `cli.py` is `mp3std`.
- `mp3standardizer/renamer/`: entry points of MP3 Renamer. **It must not import the Mixxx modules, directly or indirectly.** `tests/test_renamer.py` checks this, and the build excludes them.
- `mp3standardizer/doctor/`: entry points of Mixxx DB Doctor; its window is `ui/doctor_app.py`. Its EXE files for the automatic update are still called `mp3doctor_*.exe` and its tags `doctor-v*`: version 1.3.0 looks for them.
- `mp3standardizer/quality/`: entry points of MP3 Quality Checker; the work is in `core/quality.py`, the window in `ui/quality_app.py`.
- `mp3standardizer/ui/`: Tkinter windows.
- `mp3standardizer/i18n.py`, `locales/`: languages.
- `packaging/`: EXE build.

**One repository, one branch, one version.** Do not keep a branch per program: every fix would have to be copied. Fix standardization in `core/standardize.py` and MP3 Renamer and MP3 Standardizer get it; fix healing in `core/heal.py` and Mixxx DB Doctor and MP3 Standardizer get it. The core learns about a DJ library only through the interface in `core/library.py`.

Before changing a file, `process_folder` writes an intent to the session journal. When you add a step that changes files, add it to the intent and to `settle_intent()`. `tests/test_resume.py` kills the process at every step and compares the result with an uninterrupted run.

Code that changes files, the log or the database runs inside `core.instance.work_lock()`. Every window starts through `ui/single_instance.py`, and questions are shown with `ui/dialogs.py`, not `tkinter.messagebox`: otherwise a minimized window waits for an answer nobody can see.

Do not add copies of user files. The database is changed only inside the transaction of `updater.apply_plan()`.

The scripts in the repository root (`standardize_names.py`, `mixxx_path_updater.py`, `mp3_pipeline.py`, `mixxx_lib.py`, `ui_theme.py`) are kept for compatibility.

## Translations

1. Create the pack:

   ```shell
   python tools/i18n_tool.py update de "Deutsch"
   ```

   Without the repository, copy [`locales/ru.json`](mp3standardizer/locales/ru.json), change `code` and `name`, and replace the values.
2. Translate the values in `mp3standardizer/locales/de.json`. Do not change the keys. Keep the placeholders in braces (`{count}`, `{path}`) exactly as they are; their order may change. Keep the line breaks and the spaces at the ends.
3. Add yourself to `authors`.
4. Try it: put the file in the `locales` folder of the data folder (`mp3std doctor` prints the path) or run from source with `--lang de`.
5. Run `python tools/i18n_tool.py check` and open a pull request, or distribute the file yourself: users only need to copy it.

In the code, wrap interface text in `tr('Found: {count}', count=n)` with a literal string, not an f-string. Mark module-level constants with `N_()` and call `tr()` when showing them. Then run `python tools/i18n_tool.py update ru` and translate the new messages.

## Website

The site is `docs/index.html`, without a build step; GitHub Pages serves the `docs` folder of `main`. The beginner's guide is only in `docs/guide.en.md` and `docs/guide.ru.md`: GitHub shows these files and the site reads the same ones, so edit them there and do not copy the text. The download links ask GitHub for the newest release by themselves. If GitHub does not answer, the links written in the page are used: after a release, put the new version into them.

## Releasing

Update the version in `pyproject.toml` and `mp3standardizer/__init__.py` and the changelog. **Merging a new version into `main` releases it**: if the version has no tag yet, the workflow builds and tests the four programs, creates the tags and publishes four releases: `vX.Y.Z` (MP3 Standardizer), `renamer-vX.Y.Z` (MP3 Renamer), `doctor-vX.Y.Z` (Mixxx DB Doctor) and `quality-vX.Y.Z` (MP3 Quality Checker). Other merges publish nothing. The release text is the section of the version in `CHANGELOG.md`. Pull requests that change `packaging/`, the version or the release workflow build and test the EXE files without publishing. Locally: `python packaging/build.py`.

## Code style

Python 3.8+, standard library where possible. Do not commit databases, logs, backups, `settings.json` or personal paths.

By submitting changes you agree to distribute them under the MIT License.
