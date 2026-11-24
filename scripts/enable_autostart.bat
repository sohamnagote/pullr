@echo off
setlocal
title Enable PeakCut Autostart
cd /d "%~dp0"

powershell.exe -NoProfile -ExecutionPolicy Bypass -File "autostart.ps1" -Action enable

echo.
pause
