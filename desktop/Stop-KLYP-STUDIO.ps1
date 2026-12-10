<#
.SYNOPSIS
    KLYP STUDIO Graceful Shutdown Utility
.DESCRIPTION
    Stops only processes owned by KLYP STUDIO (never unrelated Python or browser processes),
    requesting graceful HTTP shutdown first and cleaning up stale PID/lock files.
#>
param(
    [string]$DataRoot = "$env:LOCALAPPDATA\KLYP STUDIO",
    [switch]$Force,
    [switch]$Silent
)

$ErrorActionPreference = "Continue"

function Log-Stop([string]$msg) {
    if (-not $Silent) { Write-Host "[KLYP STUDIO Stop] $msg" -ForegroundColor Cyan }
}

foreach ($root in @($DataRoot, "$env:LOCALAPPDATA\PULLR") | Select-Object -Unique) {
    if (-not (Test-Path $root)) { continue }
    foreach ($pair in @(
        @("klyp-studio.pid", "klyp-studio.lock.json", "klyp-studio.stopping"),
        @("pullr.pid", "pullr.lock.json", "pullr.stopping")
    )) {
        $PidFile = Join-Path $root $pair[0]
        $LockFile = Join-Path $root $pair[1]
        $StopFlagFile = Join-Path $root $pair[2]
        if ((Test-Path $PidFile) -or (Test-Path $LockFile)) {
            Set-Content -Path $StopFlagFile -Value "stopping" -Encoding Ascii -ErrorAction SilentlyContinue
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
                if ($health -and $health.ok -eq $true -and ($health.app -eq "klyp-studio" -or $health.app -eq "pullr")) {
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
                if ($pname -like "*python*" -or $pname -eq "klyp-studio" -or $pname -eq "pullr") {
                    Log-Stop "Terminating remaining KLYP STUDIO process PID $targetPid..."
                    Stop-Process -Id $targetPid -Force -ErrorAction SilentlyContinue
                }
            }
        }

        if ($targetCmdPid) {
            $cmdStill = Get-Process -Id $targetCmdPid -ErrorAction SilentlyContinue
            if ($cmdStill -and $cmdStill.ProcessName.ToLowerInvariant() -eq "cmd") {
                Log-Stop "Closing KLYP STUDIO CMD wrapper PID $targetCmdPid..."
                Stop-Process -Id $targetCmdPid -Force -ErrorAction SilentlyContinue
            }
        }

        Remove-Item $PidFile -Force -ErrorAction SilentlyContinue
        Remove-Item $LockFile -Force -ErrorAction SilentlyContinue
    }
}

foreach ($exeName in @("KLYP-STUDIO", "PULLR")) {
    Get-Process -Name $exeName -ErrorAction SilentlyContinue | ForEach-Object {
        try {
            $pPath = $_.Path
            if ($pPath -and ($pPath -like "*\Programs\KLYP STUDIO\*" -or $pPath -like "*\dist\KLYP-STUDIO\*" -or $pPath -like "*\Programs\PULLR\*" -or $pPath -like "*\dist\PULLR\*")) {
                Stop-Process -Id $_.Id -Force -ErrorAction SilentlyContinue
            }
        } catch {}
    }
}

Log-Stop "KLYP STUDIO stopped cleanly."
exit 0
