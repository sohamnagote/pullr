@echo off
setlocal
title Disable PeakCut Autostart
cd /d "%~dp0"

powershell.exe -NoProfile -ExecutionPolicy Bypass -File "autostart.ps1" -Action disable

echo.
pause
