@echo off
setlocal
cd /d "%~dp0"
where pythonw >nul 2>nul
if %errorlevel%==0 (
  start "" pythonw -m mp3standardizer.doctor gui
) else (
  where pyw >nul 2>nul
  if %errorlevel%==0 (
    start "" pyw -m mp3standardizer.doctor gui
  ) else (
    start "" python -m mp3standardizer.doctor gui
  )
)
