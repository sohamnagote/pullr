@echo off
setlocal
title PeakCut Studio - Personal AI Clipping Workstation
echo ==============================================================================
echo                      PEAKCUT STUDIO: LAUNCHER
echo ==============================================================================
echo.
echo Launching PeakCut Workstation on http://127.0.0.1:8765 ...
echo.

if not exist ".venv\Scripts\python.exe" (
    echo [ERROR] Virtual environment not found. Please run setup_peakcut.bat first.
    pause
    exit /b 1
)

:: Start browser after 2 seconds
start "" cmd /c "timeout /t 2 /nobreak >nul && start http://127.0.0.1:8765/app"

:: Start server
.\.venv\Scripts\python.exe -m studio.server
pause
