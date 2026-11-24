@echo off
setlocal
title PeakCut Personal AI Workstation
cd /d "%~dp0"

powershell.exe -NoProfile -ExecutionPolicy Bypass -File "PeakCut-Launcher.ps1" %*

if %errorlevel% neq 0 (
    echo.
    echo ==============================================================
    echo [ERROR] PeakCut failed to start.
    echo Diagnostic logs saved in: data\logs\launcher.log
    echo ==============================================================
    echo.
    pause
    exit /b %errorlevel%
)
