@echo off
setlocal
where pythonw >nul 2>nul
if %errorlevel%==0 (
  start "" pythonw "%~dp0mp3_pipeline.py"
) else (
  where pyw >nul 2>nul
  if %errorlevel%==0 (
    start "" pyw "%~dp0mp3_pipeline.py"
  ) else (
    start "" python "%~dp0mp3_pipeline.py"
  )
)
