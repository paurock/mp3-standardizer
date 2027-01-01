# Changelog

Все заметные изменения проекта. Формат основан на [Keep a Changelog](https://keepachangelog.com/ru/1.1.0/), версии — по [Semantic Versioning](https://semver.org/lang/ru/).

## [1.2.0] — 2027-01-01

### Добавлено

- Автообновление из GitHub Releases: проверка последней стабильной версии, загрузка `mp3std_gui.exe`, `mp3std_cli.exe` или `mp3std_updater.exe`, SHA-256 проверка, отдельный updater-EXE с бэкапом, откат при ошибке, оффлайн-режим.
- CLI флаги: `--check-updates` (проверка и выход) и `--no-update-check` (отключение автопроверки).
- Переменная окружения `MP3STANDARDIZER_UPDATE_CHECK` для управления автопроверкой.
- Обновление `pyproject.toml` и `mp3standardizer/__init__.py` до версии `1.2.0`.
- Обновление `README.md`: раздел «Автообновление», описание CLI флагов, переменной окружения, процесс обновления.
- Обновление `CHANGELOG.md` с записью о версии 1.2.0.
- Добавление `mp3standardizer/core/selfupdate.py` — модуль автообновления.
- Обновление `entry_updater.py` — точка входа для updater-EXE.
- Обновление `.github/workflows/release.yml`: сборка и публикация `mp3std_updater.exe`, включение в SHA256SUMS.
- Обновление `mp3standardizer/ui/pipeline_app.py`: диалог обновления с прогрессом, кнопками «Обновить»/«Позже», проверкой SHA-256.
- Обновление `mp3standardizer/cli.py`: добавление глобальных флагов `--check-updates`/`--no-update-check` и вызова `_maybe_check_updates()` в `main()`.
- Обновление `mp3standardizer/core/settings.py`: добавление `update_check` в `settings.json`.
- Обновление `mp3standardizer/core/paths.py`: добавление `selfupdate` в путь.
- Обновление `mp3standardizer/core/__init__.py`: добавление `selfupdate` в модуль.
- Обновление `tests/test_selfupdate.py`: 37 новых тестов с полной замкнутой сетью (мок-объекты для http, urllib, zipfile).

### Исправлено

- Исправление `process_alive` в Windows: теперь правильно определяет запущен ли Mixxx (GetLastError == 5).
- Исправление `_normalize_release`: версия теперь извлекается из `tag_name` без префикса `v`.
- Исправление `auto_check_enabled`: теперь учитывает `MP3STANDARDIZER_UPDATE_CHECK=0` как отключение.
- Исправление `process_alive` в Windows: теперь `GetLastError == 5` (access denied) — это значит, что процесс запущен, а не "не найден".

### Исправлено

- Исправление `process_alive`: теперь `GetLastError == 5` (access denied) — это значит, что процесс запущен, а не "не найден".
- Исправление `process_alive` в Windows: теперь `GetLastError == 5` — это означает, что процесс запущен, а не "не найден".

### Исправлено

- Исправление `process_alive` в Windows: теперь `GetLastError == 5` — это означает, что процесс запущен, а не "не найден".