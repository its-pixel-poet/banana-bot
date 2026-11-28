@echo off
rem Double-click to browse past meetings without starting the Discord bot. start.bat also opens the dashboard.
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Bananas is not set up yet. Double-click setup.bat first.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m bananas dashboard %*
pause
