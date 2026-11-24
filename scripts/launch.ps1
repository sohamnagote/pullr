<#
.SYNOPSIS
    PeakCut Standalone Application Launcher
.DESCRIPTION
    Launches PeakCut backend service independently of any IDE or terminal, verifies health,
    manages background processes, prevents duplicate instances, and opens the application window.
#>
param(
    [switch]$NoBrowser,
    [string]$BrowserMode = "app", # "app" or "tab"
    [switch]$Silent
)

$ErrorActionPreference = "Continue"

# 1. Resolve Application Directory dynamically
$AppDir = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not (Test-Path (Join-Path $AppDir "studio"))) {
    $AppDir = Split-Path -Parent $AppDir
}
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

    $bravePath = $null
    $chromePath = $null
    $edgePath = $null

    # 1. Check Brave Browser
    $braveCandidates = @(
        "$env:LOCALAPPDATA\BraveSoftware\Brave-Browser\Application\brave.exe",
        "C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
        "C:\Program Files (x86)\BraveSoftware\Brave-Browser\Application\brave.exe"
    )
    foreach ($candidate in $braveCandidates) {
        if (Test-Path $candidate) {
            $bravePath = $candidate
            break
        }
    }

    # 2. Check Chrome
    try {
        $chromeKey = Get-ItemProperty "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe" -ErrorAction SilentlyContinue
        if ($chromeKey -and (Test-Path $chromeKey.'(Default)')) {
            $chromePath = $chromeKey.'(Default)'
        }
    } catch {}
    if (-not $chromePath) {
        $chromeCandidates = @(
            "C:\Program Files\Google\Chrome\Application\chrome.exe",
            "C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            "$env:LOCALAPPDATA\Google\Chrome\Application\chrome.exe"
        )
        foreach ($c in $chromeCandidates) {
            if (Test-Path $c) { $chromePath = $c; break }
        }
    }

    # 3. Check Edge
    try {
        $edgeKey = Get-ItemProperty "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe" -ErrorAction SilentlyContinue
        if ($edgeKey -and (Test-Path $edgeKey.'(Default)')) {
            $edgePath = $edgeKey.'(Default)'
        }
    } catch {}
    if (-not $edgePath) {
        $edgeCandidates = @(
            "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            "C:\Program Files\Microsoft\Edge\Application\msedge.exe"
        )
        foreach ($e in $edgeCandidates) {
            if (Test-Path $e) { $edgePath = $e; break }
        }
    }

    if ($mode -eq "app") {
        if ($bravePath) {
            Log-Message "Opening PeakCut in Brave App Mode..." "SUCCESS"
            Start-Process -FilePath $bravePath -ArgumentList "--app=$url"
            return
        } elseif ($chromePath) {
            Log-Message "Opening PeakCut in Google Chrome App Mode..." "SUCCESS"
            Start-Process -FilePath $chromePath -ArgumentList "--app=$url"
            return
        } elseif ($edgePath) {
            Log-Message "Opening PeakCut in Microsoft Edge App Mode..." "SUCCESS"
            Start-Process -FilePath $edgePath -ArgumentList "--app=$url"
            return
        }
    }

    # Fallback to standard browser launch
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

# Check if port 8765 is actively in LISTEN state by an UNRELATED process
$portOccupied = $false
$occupyingPid = $null
$occupyingProc = $null

try {
    $listenConns = Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue
    if ($listenConns) {
        $occupyingPid = ($listenConns | Select-Object -First 1).OwningProcess
        if ($occupyingPid -and $occupyingPid -ne 0) {
            $occupyingProc = (Get-Process -Id $occupyingPid -ErrorAction SilentlyContinue).ProcessName
            $portOccupied = $true
        }
    }
} catch {}

if ($portOccupied) {
    $err = "Port 8765 is already in use by an active listener ($occupyingProc, PID: $occupyingPid). PeakCut will not terminate other software. Please close the conflicting application or stop existing services."
    Log-Message $err "ERROR"
    if (-not $Silent) {
        [System.Windows.Forms.MessageBox]::Show($err, "PeakCut Launch Conflict", [System.Windows.Forms.MessageBoxButtons]::OK, [System.Windows.Forms.MessageBoxIcon]::Error) | Out-Null
    }
    exit 1
}

# 3. Locate Python Environment
Log-Message "Locating Python environment..."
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

# 4. Check & Inject FFmpeg into PATH for background process if needed
$ffmpegCmd = Get-Command "ffmpeg.exe" -ErrorAction SilentlyContinue
if (-not $ffmpegCmd) {
    $wingetFfmpeg = "$env:LOCALAPPDATA\Microsoft\WinGet\Packages\Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe\ffmpeg-9.0.2-full_build\bin"
    $toolsFfmpeg = Join-Path $AppDir "tools"
    $binFfmpeg = Join-Path $AppDir "ffmpeg\bin"
    $ffmpegLocations = @($wingetFfmpeg, $toolsFfmpeg, $binFfmpeg, "C:\ffmpeg\bin")
    foreach ($loc in $ffmpegLocations) {
        if (Test-Path (Join-Path $loc "ffmpeg.exe")) {
            $env:PATH = "$loc;$env:PATH"
            Log-Message "Added FFmpeg to execution PATH: $loc"
            break
        }
    }
} else {
    Log-Message "FFmpeg found in system PATH: $($ffmpegCmd.Source)"
}

# 5. Clean up stale PID file if process no longer exists
if (Test-Path $PidFile) {
    $stalePid = (Get-Content $PidFile -Raw -ErrorAction SilentlyContinue).Trim()
    if ($stalePid -match '^\d+$') {
        $procExists = Get-Process -Id ([int]$stalePid) -ErrorAction SilentlyContinue
        if (-not $procExists) {
            Remove-Item $PidFile -Force -ErrorAction SilentlyContinue
        }
    }
}

# 6. Launch Backend Process (Completely Detached and Independent of Calling Shell/IDE)
Log-Message "Starting PeakCut backend server..."

$runnerScript = Join-Path $AppDir "scripts\server_runner.py"
$taskName = "PeakCut_App_Service"
$spawnedViaTask = $false

try {
    $taskAction = New-ScheduledTaskAction -Execute $PythonwExe -Argument "`"$runnerScript`"" -WorkingDirectory $AppDir
    $taskSettings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Days 365)
    Register-ScheduledTask -TaskName $taskName -Action $taskAction -Settings $taskSettings -Force -ErrorAction SilentlyContinue | Out-Null
    Start-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
    $spawnedViaTask = $true
    Log-Message "Backend launched via Windows Task Engine for true independence."
} catch {
    $spawnedViaTask = $false
}

if (-not $spawnedViaTask) {
    # Fallback to WMI process creation if Task Scheduler is not available
    $launchCmd = "`"$PythonwExe`" `"$runnerScript`""
    $wmiProcess = [wmiclass]"Win32_Process"
    $wmiResult = $wmiProcess.Create($launchCmd, $AppDir, $null)
    if ($wmiResult.ReturnValue -ne 0) {
        Start-Process -FilePath "cmd.exe" -ArgumentList "/c start `"`" /b $launchCmd" -WorkingDirectory $AppDir -WindowStyle Hidden
    }
    Log-Message "Backend launched via fallback process subsystem."
}

# 7. Wait for Backend Readiness (Polling Local Health Endpoint)
Log-Message "Waiting for PeakCut service readiness..."
$ready = $false
$maxRetries = 40 # 20 seconds total (40 x 500ms)

for ($i = 0; $i -lt $maxRetries; $i++) {
    Start-Sleep -Milliseconds 500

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
    if (Test-Path $StderrLog) {
        $logContent = Get-Content $StderrLog -Tail 20 -Raw
        Log-Message "Recent error logs:`n$logContent" "ERROR"
    }
    if (-not $Silent) {
        [System.Windows.Forms.MessageBox]::Show("$err`nCheck data\logs\peakcut_error.log for details.", "PeakCut Startup Failed", [System.Windows.Forms.MessageBoxButtons]::OK, [System.Windows.Forms.MessageBoxIcon]::Error) | Out-Null
    }
    exit 1
}

# Verify actual active PID from pidfile or port listener
$activePid = $null
if (Test-Path $PidFile) {
    $activePid = (Get-Content $PidFile -Raw -ErrorAction SilentlyContinue).Trim()
}
if (-not $activePid) {
    $listenConns = Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue
    if ($listenConns) {
        $activePid = ($listenConns | Select-Object -First 1).OwningProcess
        $activePid | Out-File -FilePath $PidFile -Encoding UTF8 -Force
    }
}

Log-Message "PeakCut backend is genuinely ready! (PID: $activePid, Health check passed)" "SUCCESS"

# 8. Ensure Desktop and Start Menu Shortcuts Exist
$desktopLnk = Join-Path ([Environment]::GetFolderPath("Desktop")) "PeakCut.lnk"
if (-not (Test-Path $desktopLnk)) {
    try {
        $shortcutScript = Join-Path $AppDir "scripts\create_shortcuts.ps1"
        if (Test-Path $shortcutScript) {
            & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $shortcutScript -Silent
        }
    } catch {}
}

# 9. Open Application Window
Open-PeakCutWindow $AppUrl $BrowserMode

Log-Message "Launch sequence completed successfully." "SUCCESS"
Log-Message "=================================================="
exit 0
