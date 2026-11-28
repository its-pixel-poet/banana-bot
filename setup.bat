@echo off
rem Double-click to install Bananas. Safe to run again.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup.ps1" %*
