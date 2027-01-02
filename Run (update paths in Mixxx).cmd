@echo off
setlocal
where pythonw >nul 2>nul
if %errorlevel%==0 (
  start "" pythonw "%~dp0mixxx_path_updater.py"
) else (
  where pyw >nul 2>nul
  if %errorlevel%==0 (
    start "" pyw "%~dp0mixxx_path_updater.py"
  ) else (
    start "" python "%~dp0mixxx_path_updater.py"
  )
)
