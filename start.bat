@echo off
rem Double-click to start Bananas. Close this window (or press Ctrl+C) to stop it.
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Bananas is not set up yet. Double-click setup.bat first.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m bananas %*
pause
