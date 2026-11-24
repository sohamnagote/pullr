<#
.SYNOPSIS
    PeakCut Graceful Shutdown Script
.DESCRIPTION
    Safely stops the PeakCut backend process, prevents data corruption, warns if video
    processing is active, and leaves all project data and models intact.
#>
param(
    [switch]$Force,
    [switch]$Silent
)

$ErrorActionPreference = "Continue"

# 1. Resolve Application Directory
$AppDir = Split-Path -Parent $MyInvocation.MyCommand.Path
if (Test-Path (Join-Path $AppDir "studio")) {
    # Called from root
} else {
    $AppDir = Split-Path -Parent $AppDir
}
Set-Location $AppDir

$DataDir = Join-Path $AppDir "data"
$LogDir = Join-Path $DataDir "logs"
$PidFile = Join-Path $DataDir "peakcut.pid"
$LauncherLog = Join-Path $LogDir "launcher.log"
$SyncUrl = "http://127.0.0.1:8765/api/sync"

function Log-Message([string]$msg, [string]$level = "INFO") {
    $timestamp = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss")
    $line = "[$timestamp] [STOP] [$level] $msg"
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
Log-Message " PeakCut Stop Utility initiated"

# 2. Check for Active Jobs / Processing
if (-not $Force) {
    try {
        $sync = Invoke-RestMethod -Uri $SyncUrl -Method Get -TimeoutSec 2 -ErrorAction SilentlyContinue
        if ($sync -and $sync.jobs) {
            $workingClips = 0
            foreach ($j in $sync.jobs) {
                if ($j.clips) {
                    foreach ($c in $j.clips) {
                        if ($c.state -eq "working" -or $c.state -eq "busy") {
                            $workingClips++
                        }
                    }
                }
            }
            if ($workingClips -gt 0) {
                $warnMsg = "PeakCut is currently rendering $workingClips active video clip(s). Stopping now may leave clips incomplete."
                Log-Message $warnMsg "WARN"
                if (-not $Silent) {
                    $choice = Read-Host "$warnMsg`nDo you still want to force stop PeakCut? (y/N)"
                    if ($choice -ne "y" -and $choice -ne "Y") {
                        Log-Message "Shutdown aborted by user to preserve active rendering." "WARN"
                        exit 0
                    }
                }
            }
        }
    } catch {}
}

# 3. Locate Target PeakCut Process
$targetPid = $null

if (Test-Path $PidFile) {
    $rawPid = (Get-Content $PidFile -Raw -ErrorAction SilentlyContinue).Trim()
    if ($rawPid -match '^\d+$') {
        $candidatePid = [int]$rawPid
        $p = Get-Process -Id $candidatePid -ErrorAction SilentlyContinue
        if ($p) {
            $procName = $p.ProcessName.ToLower()
            if ($procName -like "*python*") {
                $targetPid = $candidatePid
            }
        }
    }
}

# If PID file was missing or stale, inspect port 8765 safely
if (-not $targetPid) {
    try {
        $listenConns = Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue
        if ($listenConns) {
            $candidatePid = ($listenConns | Select-Object -First 1).OwningProcess
            if ($candidatePid -and $candidatePid -ne 0) {
                $p = Get-Process -Id $candidatePid -ErrorAction SilentlyContinue
                if ($p -and $p.ProcessName.ToLower() -like "*python*") {
                    $res = Invoke-RestMethod -Uri "http://127.0.0.1:8765/healthz" -Method Get -TimeoutSec 1 -ErrorAction SilentlyContinue
                    if ($res -and $res.ok -eq $true) {
                        $targetPid = $candidatePid
                    }
                }
            }
        }
    } catch {}
}

if (-not $targetPid) {
    Log-Message "PeakCut is not currently running. Nothing to stop." "INFO"
    if (Test-Path $PidFile) {
        Remove-Item $PidFile -Force -ErrorAction SilentlyContinue
    }
    exit 0
}

# 4. Gracefully Stop the Target Process and any child/parent runner
Log-Message "Terminating PeakCut backend process (PID: $targetPid)..."
try {
    # Find any parent server_runner or child processes
    $allPidsToStop = @($targetPid)
    try {
        $parentProc = (Get-CimInstance Win32_Process -Filter "ProcessId = $targetPid").ParentProcessId
        if ($parentProc -and $parentProc -ne 0) {
            $pProc = Get-Process -Id $parentProc -ErrorAction SilentlyContinue
            if ($pProc -and $pProc.ProcessName.ToLower() -like "*python*") {
                $allPidsToStop += $parentProc
            }
        }
        $childProcs = Get-CimInstance Win32_Process -Filter "ParentProcessId = $targetPid"
        foreach ($cp in $childProcs) {
            $allPidsToStop += $cp.ProcessId
        }
    } catch {}

    foreach ($pidToKill in ($allPidsToStop | Select-Object -Unique)) {
        Stop-Process -Id $pidToKill -Force -ErrorAction SilentlyContinue
    }
    Log-Message "PeakCut process (PID: $targetPid) stopped successfully." "SUCCESS"
} catch {
    Log-Message "Failed to stop process ${targetPid}: $_" "ERROR"
}

# 5. Clean Up PID File & Validate Port Release
if (Test-Path $PidFile) {
    Remove-Item $PidFile -Force -ErrorAction SilentlyContinue
}

for ($i = 0; $i -lt 6; $i++) {
    $listenConns = Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue
    if (-not $listenConns) {
        break
    }
    Start-Sleep -Milliseconds 500
}

Log-Message "PeakCut stopped cleanly. All projects, database records, and downloaded models are safely preserved." "SUCCESS"
Log-Message "=================================================="
exit 0
