<#
.SYNOPSIS
    KLYP STUDIO Windows Desktop Application Uninstaller
.DESCRIPTION
    Removes KLYP STUDIO binaries, shortcuts, and Windows registration.
    By default, preserves all user data in %LOCALAPPDATA%\KLYP STUDIO (databases, API keys,
    projects, downloaded videos, clips, and settings) unless -RemoveUserData is passed.
#>
param(
    [string]$InstallDir = "$env:LOCALAPPDATA\Programs\KLYP STUDIO",
    [string]$DataRoot = "$env:LOCALAPPDATA\KLYP STUDIO",
    [switch]$RemoveUserData,
    [switch]$Silent
)

$ErrorActionPreference = "Continue"

function Write-Info([string]$msg) {
    if (-not $Silent) { Write-Host "[KLYP STUDIO Uninstall] $msg" -ForegroundColor Cyan }
}

$stopScript = Join-Path $InstallDir "Stop-KLYP-STUDIO.ps1"
if (-not (Test-Path $stopScript)) {
    $stopScript = Join-Path (Split-Path -Parent $MyInvocation.MyCommand.Path) "Stop-KLYP-STUDIO.ps1"
}
if (Test-Path $stopScript) {
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $stopScript -Silent -Force | Out-Null
}

foreach ($lnk in @(
    (Join-Path ([Environment]::GetFolderPath("Desktop")) "KLYP STUDIO.lnk"),
    (Join-Path ([Environment]::GetFolderPath("Programs")) "KLYP STUDIO.lnk")
)) {
    if (Test-Path $lnk) {
        Remove-Item $lnk -Force -ErrorAction SilentlyContinue
        Write-Info "Removed shortcut: $lnk"
    }
}

Remove-ItemProperty -Path "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run" -Name "KLYP STUDIO" -ErrorAction SilentlyContinue
Remove-ItemProperty -Path "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run" -Name "PULLR" -ErrorAction SilentlyContinue
Remove-Item -Path "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\KLYP STUDIO" -Recurse -Force -ErrorAction SilentlyContinue
Remove-Item -Path "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\PULLR" -Recurse -Force -ErrorAction SilentlyContinue

if (Test-Path $InstallDir) {
    Remove-Item -Path $InstallDir -Recurse -Force -ErrorAction SilentlyContinue
    Write-Info "Removed application directory: $InstallDir"
}

if ($RemoveUserData) {
    if (Test-Path $DataRoot) {
        Remove-Item -Path $DataRoot -Recurse -Force -ErrorAction SilentlyContinue
        Write-Info "Removed user data directory: $DataRoot"
    }
} else {
    Write-Info "User data preserved at: $DataRoot"
}
