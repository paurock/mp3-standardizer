@echo off
chcp 65001 >nul
setlocal
if "%~1"=="" (
  echo Перетащите папку с MP3 на этот файл.
  echo.
  pause
  exit /b
)
python "%~dp0standardize_names.py" --cli %*
echo.
pause
