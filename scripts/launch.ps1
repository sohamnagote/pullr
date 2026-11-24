<#
.SYNOPSIS
    PeakCut Standalone Application Launcher
.DESCRIPTION
    Launches PeakCut backend service independently, verifies health, prevents duplicate instances,
    and opens PeakCut in an application-style desktop window.
#>
param(
    [switch]$NoBrowser,
    [string]$BrowserMode = "app", # "app" or "tab"
    [switch]$Silent
)

$ErrorActionPreference = "Continue"

# 1. Resolve Application Directory dynamically
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$AppDir = Split-Path -Parent $ScriptDir
Set-Location $AppDir

$DataDir = Join-Path $AppDir "data"
$LogDir = Join-Path $DataDir "logs"
$PidFile = Join-Path $DataDir "peakcut.pid"
$StdoutLog = Join-Path $LogDir "peakcut.log"
$StderrLog = Join-Path $LogDir "peakcut_error.log"
$LauncherLog = Join-Path $LogDir "launcher.log"
$AppUrl = "http://127.0.0.1:8765/app/videos"
$HealthUrl = "http://127.0.0.1:8765/healthz"
$StatusUrl = "http://127.0.0.1:8765/api/status"

if (-not (Test-Path $LogDir)) {
    New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
}

function Log-Message([string]$msg, [string]$level = "INFO") {
    $timestamp = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss")
    $line = "[$timestamp] [$level] $msg"
    Add-Content -Path $LauncherLog -Value $line -Encoding UTF8 -ErrorAction SilentlyContinue
    if (-not $Silent) {
        if ($level -eq "ERROR") {
            Write-Host $line -ForegroundColor Red
        } elseif ($level -eq "WARN") {
            Write-Host $line -ForegroundColor Yellow
        } elseif ($level -eq "SUCCESS") {
            Write-Host $line -ForegroundColor Green
        } else {
            Write-Host $line -ForegroundColor Cyan
        }
    }
}

Log-Message "=================================================="
Log-Message " PeakCut Standalone Application Launcher starting"
Log-Message " App Directory: $AppDir"

# Function to launch browser/app window
function Open-PeakCutWindow([string]$url, [string]$mode) {
    if ($NoBrowser) {
        Log-Message "Browser launch skipped (-NoBrowser specified)."
        return
    }

    $edgePath = $null
    $chromePath = $null

    try {
        $edgeKey = Get-ItemProperty "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe" -ErrorAction SilentlyContinue
        if ($edgeKey -and (Test-Path $edgeKey.'(Default)')) {
            $edgePath = $edgeKey.'(Default)'
        }
    } catch {}

    try {
        $chromeKey = Get-ItemProperty "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe" -ErrorAction SilentlyContinue
        if ($chromeKey -and (Test-Path $chromeKey.'(Default)')) {
            $chromePath = $chromeKey.'(Default)'
        }
    } catch {}

    if ($mode -eq "app") {
        if ($edgePath) {
            Log-Message "Opening PeakCut in Microsoft Edge App Mode..." "SUCCESS"
            Start-Process -FilePath $edgePath -ArgumentList "--app=$url"
            return
        } elseif ($chromePath) {
            Log-Message "Opening PeakCut in Google Chrome App Mode..." "SUCCESS"
            Start-Process -FilePath $chromePath -ArgumentList "--app=$url"
            return
        }
    }

    # Fallback to standard browser tab
    Log-Message "Opening PeakCut in default web browser..." "SUCCESS"
    Start-Process $url
}

# 2. Check if PeakCut is ALREADY RUNNING (Duplicate Instance Prevention)
Log-Message "Checking if PeakCut is already running on port 8765..."
$isAlreadyRunning = $false
try {
    $res = Invoke-RestMethod -Uri $HealthUrl -Method Get -TimeoutSec 2 -ErrorAction Stop
    if ($res -and $res.ok -eq $true) {
        $isAlreadyRunning = $true
    }
} catch {
    $isAlreadyRunning = $false
}

if ($isAlreadyRunning) {
    Log-Message "PeakCut is already running and healthy on http://127.0.0.1:8765." "SUCCESS"
    Log-Message "Bringing existing session to the foreground (duplicate launch prevented)."
    Open-PeakCutWindow $AppUrl $BrowserMode
    exit 0
}

# Check if port 8765 is listening by an UNRELATED process
$portOccupied = $false
try {
    $tcp = Get-NetTCPConnection -LocalPort 8765 -ErrorAction SilentlyContinue
    if ($tcp) {
        $portOccupied = $true
        $occupyingPid = ($tcp | Select-Object -First 1).OwningProcess
        $occupyingProc = (Get-Process -Id $occupyingPid -ErrorAction SilentlyContinue).ProcessName
    }
} catch {}

if ($portOccupied) {
    $err = "Port 8765 is already in use by an unrelated application ($occupyingProc, PID: $occupyingPid). PeakCut will not terminate other software. Please close the conflicting application and restart PeakCut."
    Log-Message $err "ERROR"
    if (-not $Silent) {
        [System.Windows.Forms.MessageBox]::Show($err, "PeakCut Launch Conflict", [System.Windows.Forms.MessageBoxButtons]::OK, [System.Windows.Forms.MessageBoxIcon]::Error) | Out-Null
    }
    exit 1
}

# 3. Locate Python Environment
Log-Message "Verifying Python environment..."
$PythonExe = $null
$PythonwExe = $null

$VenvPythonw = Join-Path $AppDir ".venv\Scripts\pythonw.exe"
$VenvPython = Join-Path $AppDir ".venv\Scripts\python.exe"

if (Test-Path $VenvPythonw) {
    $PythonwExe = $VenvPythonw
    $PythonExe = $VenvPython
    Log-Message "Using isolated virtual environment: $VenvPythonw"
} elseif (Test-Path $VenvPython) {
    $PythonExe = $VenvPython
    $PythonwExe = $VenvPython
    Log-Message "Using isolated virtual environment: $VenvPython"
} else {
    # Check system Python
    $SysPython = (Get-Command "python.exe" -ErrorAction SilentlyContinue).Source
    if ($SysPython) {
        $PythonExe = $SysPython
        $PythonwExe = $SysPython
        Log-Message "Virtual environment (.venv) not found. Falling back to system Python: $SysPython" "WARN"
    } else {
        $err = "Python runtime was not found. Please install Python 3.10-3.12 or run setup_peakcut.bat first."
        Log-Message $err "ERROR"
        if (-not $Silent) {
            [System.Windows.Forms.MessageBox]::Show($err, "PeakCut Runtime Error", [System.Windows.Forms.MessageBoxButtons]::OK, [System.Windows.Forms.MessageBoxIcon]::Error) | Out-Null
        }
        exit 1
    }
}

# 4. Pre-Flight Diagnostics
Log-Message "Running pre-flight diagnostics..."

# Check FFmpeg
$ffmpegFound = $false
if (Get-Command "ffmpeg.exe" -ErrorAction SilentlyContinue) {
    $ffmpegFound = $true
} elseif (Test-Path (Join-Path $AppDir "tools\ffmpeg.exe")) {
    $ffmpegFound = $true
} elseif (Test-Path (Join-Path $AppDir "ffmpeg.exe")) {
    $ffmpegFound = $true
}

if (-not $ffmpegFound) {
    Log-Message "FFmpeg executable not detected in PATH. Video encoding may run in limited mode." "WARN"
} else {
    Log-Message "FFmpeg video processing engine verified."
}

# Verify Core Packages
try {
    & $PythonExe -c "import fastapi, uvicorn, ctranslate2, PIL; print('OK')" 2>$null | Out-Null
    Log-Message "Core Python modules verified."
} catch {
    Log-Message "Some core Python dependencies may be missing. Running with installed environment..." "WARN"
}

# 5. Launch Backend Process Silently in Background
Log-Message "Starting PeakCut backend server via runner..."

$runnerScript = Join-Path $ScriptDir "server_runner.py"
$proc = Start-Process `
    -FilePath $PythonwExe `
    -ArgumentList "`"$runnerScript`"" `
    -WorkingDirectory $AppDir `
    -WindowStyle Hidden `
    -PassThru

if (-not $proc -or $proc.HasExited) {
    $err = "PeakCut backend process failed to start immediately."
    Log-Message $err "ERROR"
    if (Test-Path $StderrLog) {
        $logContent = Get-Content $StderrLog -Tail 15 -Raw
        Log-Message "Recent stderr: $logContent" "ERROR"
    }
    exit 1
}

# Store process ID
$proc.Id | Out-File -FilePath $PidFile -Encoding UTF8 -Force
Log-Message "Backend started with Process ID: $($proc.Id)"

# 6. Wait for Backend Readiness (Polling Local Health Endpoint)
Log-Message "Waiting for PeakCut service readiness..."
$ready = $false
$maxRetries = 40 # 20 seconds total (40 x 500ms)

for ($i = 0; $i -lt $maxRetries; $i++) {
    Start-Sleep -Milliseconds 500

    if ($proc.HasExited) {
        $err = "PeakCut backend terminated unexpectedly during startup (ExitCode: $($proc.ExitCode))."
        Log-Message $err "ERROR"
        if (Test-Path $StderrLog) {
            $logContent = Get-Content $StderrLog -Tail 20 -Raw
            Log-Message "Recent error logs:`n$logContent" "ERROR"
            $startupErrFile = Join-Path $LogDir "startup_error.log"
            $logContent | Out-File -FilePath $startupErrFile -Encoding UTF8 -Force
        }
        if (-not $Silent) {
            [System.Windows.Forms.MessageBox]::Show("$err`nCheck data\logs\peakcut_error.log for details.", "PeakCut Startup Failed", [System.Windows.Forms.MessageBoxButtons]::OK, [System.Windows.Forms.MessageBoxIcon]::Error) | Out-Null
        }
        exit 1
    }

    try {
        $res = Invoke-RestMethod -Uri $HealthUrl -Method Get -TimeoutSec 1 -ErrorAction SilentlyContinue
        if ($res -and $res.ok -eq $true) {
            $ready = $true
            break
        }
    } catch {}
}

if (-not $ready) {
    $err = "PeakCut service timed out waiting for health check on $HealthUrl."
    Log-Message $err "ERROR"
    exit 1
}

Log-Message "PeakCut backend is genuinely ready! (Health check passed)" "SUCCESS"

# 7. Ensure Desktop Shortcut Exists
$desktopLnk = Join-Path ([Environment]::GetFolderPath("Desktop")) "PeakCut.lnk"
if (-not (Test-Path $desktopLnk)) {
    try {
        $shortcutScript = Join-Path $ScriptDir "create_shortcuts.ps1"
        if (Test-Path $shortcutScript) {
            & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $shortcutScript -Silent
        }
    } catch {}
}

# 8. Open Application Window
Open-PeakCutWindow $AppUrl $BrowserMode

Log-Message "Launch sequence completed successfully." "SUCCESS"
Log-Message "=================================================="
exit 0
