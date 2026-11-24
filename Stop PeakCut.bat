@echo off
setlocal
title Stop PeakCut Service
cd /d "%~dp0"

powershell.exe -NoProfile -ExecutionPolicy Bypass -File "scripts\stop.ps1" %*

if %errorlevel% neq 0 (
    echo.
    echo ==============================================================
    echo [ERROR] Could not complete PeakCut shutdown.
    echo ==============================================================
    echo.
    pause
    exit /b %errorlevel%
)
