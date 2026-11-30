<#
.SYNOPSIS
    PULLR Windows Desktop Application Uninstaller
.DESCRIPTION
    Removes PULLR binaries, shortcuts, and Windows registration.
    By default, preserves all user data in %LOCALAPPDATA%\PULLR (databases, API keys,
    projects, downloaded videos, clips, and settings) unless -RemoveUserData is passed.
#>
param(
    [string]$InstallDir = "$env:LOCALAPPDATA\Programs\PULLR",
    [string]$DataRoot = "$env:LOCALAPPDATA\PULLR",
    [switch]$RemoveUserData,
    [switch]$Silent
)

$ErrorActionPreference = "Continue"

function Write-Info([string]$msg) {
    if (-not $Silent) { Write-Host "[PULLR Uninstall] $msg" -ForegroundColor Cyan }
}

# 1. Stop any running PULLR instance
$stopScript = Join-Path $InstallDir "Stop-PULLR.ps1"
if (-not (Test-Path $stopScript)) {
    $stopScript = Join-Path (Split-Path -Parent $MyInvocation.MyCommand.Path) "Stop-PULLR.ps1"
}
if (Test-Path $stopScript) {
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $stopScript -Silent -Force | Out-Null
}

# 2. Remove Desktop & Start Menu shortcuts
foreach ($lnk in @(
    (Join-Path ([Environment]::GetFolderPath("Desktop")) "PULLR.lnk"),
    (Join-Path ([Environment]::GetFolderPath("Programs")) "PULLR.lnk")
)) {
    if (Test-Path $lnk) {
        Remove-Item $lnk -Force -ErrorAction SilentlyContinue
        Write-Info "Removed shortcut: $lnk"
    }
}

# 3. Remove Windows Startup entry if present & Uninstall registry key
Remove-ItemProperty -Path "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run" -Name "PULLR" -ErrorAction SilentlyContinue
Remove-Item -Path "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\PULLR" -Recurse -Force -ErrorAction SilentlyContinue

# 4. Remove application binaries
if (Test-Path $InstallDir) {
    Remove-Item -Path $InstallDir -Recurse -Force -ErrorAction SilentlyContinue
    Write-Info "Removed application directory: $InstallDir"
}

# 5. Preserve user data by default
if ($RemoveUserData) {
    if (Test-Path $DataRoot) {
        Remove-Item -Path $DataRoot -Recurse -Force -ErrorAction SilentlyContinue
        Write-Info "Removed user data directory: $DataRoot"
    }
} else {
    Write-Info "User data preserved at: $DataRoot"
}

exit 0
