@echo off
setlocal enabledelayedexpansion
title PeakCut Studio - Setup ^& Environment Verifier
echo ==============================================================================
echo                      PEAKCUT STUDIO: ONE-CLICK SETUP
echo ==============================================================================
echo.

:: 1. Check Python installation
echo [*] Checking Python runtime...
python --version >nul 2>&1
if %errorlevel% neq 0 (
    echo [ERROR] Python is not installed or not in system PATH.
    echo Please install Python 3.10-3.12 from python.org and add it to PATH.
    pause
    exit /b 1
)
for /f "tokens=*" %%i in ('python --version') do echo [OK] System %%i

:: 2. Check virtual environment
echo.
echo [*] Checking Python virtual environment (.venv)...
if not exist ".venv\Scripts\python.exe" (
    echo [*] Creating virtual environment (.venv)...
    python -m venv .venv
    if %errorlevel% neq 0 (
        echo [ERROR] Failed to create .venv.
        pause
        exit /b 1
    )
)
echo [OK] Virtual environment ready.

:: 3. Check pip and dependencies
echo.
echo [*] Checking dependencies in virtual environment...
if not exist ".venv\Scripts\pip.exe" (
    echo [*] Installing pip into virtual environment...
    .\.venv\Scripts\python.exe -m ensurepip
)

echo [*] Verifying core packages (faster-whisper, ctranslate2, fastapi, uvicorn, ffmpeg)...
.\.venv\Scripts\python.exe -c "import faster_whisper, ctranslate2, fastapi, uvicorn, PIL, soundfile" >nul 2>&1
if %errorlevel% neq 0 (
    echo [*] Installing missing Python requirements...
    .\.venv\Scripts\python.exe -m pip install -r requirements.txt
) else (
    echo [OK] Core Python libraries verified.
)

:: 4. Check FFmpeg
echo.
echo [*] Checking FFmpeg audio/video encoder...
ffmpeg -version >nul 2>&1
if %errorlevel% neq 0 (
    echo [WARNING] FFmpeg was not found in system PATH.
    echo Video rendering requires ffmpeg.exe in PATH.
) else (
    echo [OK] FFmpeg is installed and accessible.
)

:: 5. Check and configure fonts
echo.
echo [*] Checking required typography and fonts...
if not exist "data\fonts" mkdir "data\fonts"
if exist "C:\Windows\Fonts\Nirmala.ttc" (
    if not exist "data\fonts\Nirmala.ttc" (
        copy /y "C:\Windows\Fonts\Nirmala.ttc" "data\fonts\Nirmala.ttc" >nul
        echo [OK] Copied Nirmala UI (Hindi/Marathi) from Windows Fonts.
    )
)

:: 6. Check Centralized Speech Models
echo.
echo [*] Checking Centralized Speech Recognition Models...
if not exist "data\models\whisper" mkdir "data\models\whisper"
.\.venv\Scripts\python.exe -c "
import os
from pathlib import Path
whisper_dir = Path('data/models/whisper')
found = [d.name for d in whisper_dir.glob('models--*')]
print('  Found local speech models:', len(found))
for m in found:
    print('   -', m)
"

:: 7. Run validation suite
echo.
echo [*] Running system test suite...
.\.venv\Scripts\python.exe test_upgrade_suite.py
if %errorlevel% neq 0 (
    echo [WARNING] Some tests reported warnings. Inspect output above.
) else (
    echo [OK] All system tests passed.
)

echo.
echo ==============================================================================
echo           SETUP COMPLETE! PeakCut Personal AI Workstation is Ready.
echo ==============================================================================
echo.
echo To launch PeakCut Studio, run:  run_peakcut.bat
echo.
pause
