<#
.SYNOPSIS
    PeakCut Standalone Workstation Self-Diagnostics and Environment Verification
.DESCRIPTION
    Validates complete local runtime health, dependencies, database, models, and network ports.
#>
param(
    [switch]$Repair
)

$ErrorActionPreference = "Continue"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$AppDir = Split-Path -Parent $ScriptDir
Set-Location $AppDir

$DataDir = Join-Path $AppDir "data"
$DbFile = Join-Path $DataDir "peakcut.db"
$IcoFile = Join-Path $AppDir "peakcut.ico"
$VenvPy = Join-Path $AppDir ".venv\Scripts\python.exe"
$VenvPyw = Join-Path $AppDir ".venv\Scripts\pythonw.exe"

Write-Host "==================================================" -ForegroundColor Cyan
Write-Host "  PEAKCUT STANDALONE SYSTEM SELF-DIAGNOSTICS" -ForegroundColor Cyan
Write-Host "==================================================" -ForegroundColor Cyan
Write-Host "Application Directory: $AppDir"

$allPassed = $true

# 1. Check Python and Virtual Environment
Write-Host "`n1. Python Environment:"
if (Test-Path $VenvPy) {
    $ver = & $VenvPy --version 2>&1
    Write-Host "   [PASS] Virtual environment Python: $ver" -ForegroundColor Green
} else {
    Write-Host "   [FAIL] .venv\Scripts\python.exe not found!" -ForegroundColor Red
    $allPassed = $false
}

if (Test-Path $VenvPyw) {
    Write-Host "   [PASS] Silent background runner (pythonw.exe) is present." -ForegroundColor Green
} else {
    Write-Host "   [WARN] pythonw.exe not found in .venv." -ForegroundColor Yellow
}

# 2. Check Core Python Packages
Write-Host "`n2. Core AI & Web Packages:"
$packages = @("fastapi", "uvicorn", "ctranslate2", "faster_whisper", "PIL", "soundfile", "httpx", "sqlalchemy")
foreach ($pkg in $packages) {
    $out = & $VenvPy -c "import $pkg; print('OK')" 2>&1
    if ($out -eq "OK") {
        Write-Host "   [PASS] Package '$pkg' is verified." -ForegroundColor Green
    } else {
        Write-Host "   [FAIL] Package '$pkg' failed import: $out" -ForegroundColor Red
        $allPassed = $false
    }
}

# 3. Check FFmpeg
Write-Host "`n3. Media & FFmpeg Encoding:"
$ffmpeg = Get-Command "ffmpeg.exe" -ErrorAction SilentlyContinue
if ($ffmpeg) {
    $ffver = (& ffmpeg -version 2>&1 | Select-Object -First 1)
    Write-Host "   [PASS] FFmpeg available in PATH: $ffver" -ForegroundColor Green
} else {
    Write-Host "   [WARN] ffmpeg.exe not found in system PATH." -ForegroundColor Yellow
}

# 4. Check Database
Write-Host "`n4. Database Accessibility:"
if (Test-Path $DbFile) {
    $dbSize = (Get-Item $DbFile).Length / 1KB
    Write-Host "   [PASS] Database exists: peakcut.db ($([math]::Round($dbSize, 1)) KB)" -ForegroundColor Green
} else {
    Write-Host "   [INFO] Database will be initialized automatically on first startup." -ForegroundColor Cyan
}

# 5. Check Speech Models
Write-Host "`n5. Speech Models & Cache:"
$hfCache = Join-Path ([Environment]::GetFolderPath("UserProfile")) ".cache\huggingface\hub"
$modelsDir = Join-Path $DataDir "models"
$foundModels = @()

if (Test-Path $hfCache) {
    $whisperHub = Get-ChildItem -Path $hfCache -Filter "*faster-whisper*" -ErrorAction SilentlyContinue
    foreach ($m in $whisperHub) {
        $foundModels += $m.Name
    }
}
if (Test-Path $modelsDir) {
    $localModels = Get-ChildItem -Path $modelsDir -Directory -ErrorAction SilentlyContinue
    foreach ($m in $localModels) {
        $foundModels += $m.Name
    }
}

if ($foundModels.Count -gt 0) {
    Write-Host "   [PASS] Detected $($foundModels.Count) speech model store(s):" -ForegroundColor Green
    foreach ($m in $foundModels) {
        Write-Host "      * $m" -ForegroundColor Gray
    }
} else {
    Write-Host "   [WARN] No pre-downloaded speech models detected. Models will download on demand." -ForegroundColor Yellow
}

# 6. Check Port 8765 Availability
Write-Host "`n6. Network & Port 8765 Status:"
$tcp = Get-NetTCPConnection -LocalPort 8765 -ErrorAction SilentlyContinue
if ($tcp) {
    $pidOcc = ($tcp | Select-Object -First 1).OwningProcess
    $procOcc = (Get-Process -Id $pidOcc -ErrorAction SilentlyContinue).ProcessName
    try {
        $res = Invoke-RestMethod -Uri "http://127.0.0.1:8765/healthz" -Method Get -TimeoutSec 1 -ErrorAction Stop
        if ($res.ok -eq $true) {
            Write-Host "   [PASS] Port 8765 is actively serving PeakCut (PID: $pidOcc)." -ForegroundColor Green
        } else {
            Write-Host "   [WARN] Port 8765 occupied by $procOcc (PID: $pidOcc), unverified health." -ForegroundColor Yellow
        }
    } catch {
        Write-Host "   [WARN] Port 8765 occupied by $procOcc (PID: $pidOcc) - non-PeakCut service." -ForegroundColor Yellow
    }
} else {
    Write-Host "   [PASS] Port 8765 is completely free and ready for PeakCut binding." -ForegroundColor Green
}

# 7. Check Application Icon & Desktop Shortcut
Write-Host "`n7. Desktop Shortcuts & Branding:"
if (Test-Path $IcoFile) {
    Write-Host "   [PASS] Application icon verified: $IcoFile" -ForegroundColor Green
} else {
    Write-Host "   [WARN] Application icon missing: $IcoFile" -ForegroundColor Yellow
}

$desktopLnk = Join-Path ([Environment]::GetFolderPath("Desktop")) "PeakCut.lnk"
if (Test-Path $desktopLnk) {
    Write-Host "   [PASS] Windows Desktop Shortcut is active: $desktopLnk" -ForegroundColor Green
} else {
    Write-Host "   [INFO] Desktop shortcut not created yet. Run create_shortcuts.ps1 or Launch PeakCut." -ForegroundColor Cyan
}

Write-Host "`n==================================================" -ForegroundColor Cyan
if ($allPassed) {
    Write-Host "   ALL CRITICAL RUNTIME REQUIREMENTS VERIFIED! (100%)" -ForegroundColor Green
} else {
    Write-Host "   SOME DIAGNOSTIC WARNINGS FOUND (See details above)" -ForegroundColor Yellow
}
Write-Host "==================================================" -ForegroundColor Cyan
