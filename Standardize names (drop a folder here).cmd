@echo off
chcp 65001 >nul
setlocal
if "%~1"=="" (
  echo Drop a folder with MP3 files onto this file.
  echo.
  pause
  exit /b
)
python "%~dp0standardize_names.py" --cli %*
echo.
pause
