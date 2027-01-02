@echo off
setlocal
where pythonw >nul 2>nul
if %errorlevel%==0 (
  start "" pythonw "%~dp0standardize_names.py"
) else (
  where pyw >nul 2>nul
  if %errorlevel%==0 (
    start "" pyw "%~dp0standardize_names.py"
  ) else (
    start "" python "%~dp0standardize_names.py"
  )
)
