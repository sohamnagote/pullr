<#
.SYNOPSIS
    PULLR Graceful Shutdown Utility
.DESCRIPTION
    Stops only processes owned by PULLR (never unrelated Python or browser processes),
    requesting graceful HTTP shutdown first and cleaning up stale PID/lock files.
#>
param(
    [string]$DataRoot = "$env:LOCALAPPDATA\PULLR",
    [switch]$Force,
    [switch]$Silent
)

$ErrorActionPreference = "Continue"
$PidFile = Join-Path $DataRoot "pullr.pid"
$LockFile = Join-Path $DataRoot "pullr.lock.json"
$StopFlagFile = Join-Path $DataRoot "pullr.stopping"
Set-Content -Path $StopFlagFile -Value "stopping" -Encoding Ascii -ErrorAction SilentlyContinue

function Log-Stop([string]$msg) {
    if (-not $Silent) { Write-Host "[PULLR Stop] $msg" -ForegroundColor Cyan }
}

$targetPid = $null
$targetCmdPid = $null
$targetPort = 8765
$controlToken = ""

if (Test-Path $LockFile) {
    try {
        $lock = Get-Content $LockFile -Raw | ConvertFrom-Json
        if ($lock.pid) { $targetPid = [int]$lock.pid }
        if ($lock.cmd_pid) { $targetCmdPid = [int]$lock.cmd_pid }
        if ($lock.port) { $targetPort = [int]$lock.port }
        if ($lock.token) { $controlToken = [string]$lock.token }
    } catch {}
}

if (-not $targetPid -and (Test-Path $PidFile)) {
    $raw = (Get-Content $PidFile -Raw -ErrorAction SilentlyContinue).Trim()
    if ($raw -match '^\d+$') { $targetPid = [int]$raw }
}

if ($targetPort) {
    try {
        $headers = @{}
        if ($controlToken) { $headers["X-PULLR-Token"] = $controlToken }
        $health = Invoke-RestMethod -Uri "http://127.0.0.1:$targetPort/healthz" -Method Get -TimeoutSec 2 -ErrorAction SilentlyContinue
        if ($health -and $health.ok -eq $true -and $health.app -eq "pullr") {
            if (-not $targetPid -and $health.pid) { $targetPid = [int]$health.pid }
            Log-Stop "Requesting graceful shutdown on 127.0.0.1:$targetPort..."
            Invoke-RestMethod -Uri "http://127.0.0.1:$targetPort/api/app/shutdown" -Method Post -Headers $headers -TimeoutSec 3 -ErrorAction SilentlyContinue | Out-Null
        }
    } catch {}
}

if ($targetPid) {
    for ($i = 0; $i -lt 24; $i++) {
        $proc = Get-Process -Id $targetPid -ErrorAction SilentlyContinue
        if (-not $proc) { break }
        Start-Sleep -Milliseconds 250
    }
    $still = Get-Process -Id $targetPid -ErrorAction SilentlyContinue
    if ($still) {
        $pname = $still.ProcessName.ToLowerInvariant()
        if ($pname -like "*python*" -or $pname -eq "pullr") {
            Log-Stop "Terminating remaining PULLR-owned process PID $targetPid..."
            Stop-Process -Id $targetPid -Force -ErrorAction SilentlyContinue
        }
    }
}

if ($targetCmdPid) {
    $cmdStill = Get-Process -Id $targetCmdPid -ErrorAction SilentlyContinue
    if ($cmdStill -and $cmdStill.ProcessName.ToLowerInvariant() -eq "cmd") {
        Log-Stop "Closing PULLR-owned CMD wrapper PID $targetCmdPid..."
        Stop-Process -Id $targetCmdPid -Force -ErrorAction SilentlyContinue
    }
}

# Stop any running PULLR.exe launcher owned by our install directory
Get-Process -Name "PULLR" -ErrorAction SilentlyContinue | ForEach-Object {
    try {
        $pPath = $_.Path
        if ($pPath -and ($pPath -like "*\Programs\PULLR\PULLR.exe" -or $pPath -like "*\dist\PULLR\PULLR.exe")) {
            Stop-Process -Id $_.Id -Force -ErrorAction SilentlyContinue
        }
    } catch {}
}

Remove-Item $PidFile -Force -ErrorAction SilentlyContinue
Remove-Item $LockFile -Force -ErrorAction SilentlyContinue
Log-Stop "PULLR stopped cleanly."
exit 0
