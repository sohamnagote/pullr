<#
.SYNOPSIS
    PeakCut Windows Autostart Manager
.DESCRIPTION
    Configures PeakCut to optionally start automatically when Windows logs in.
    Kept DISABLED by default.
#>
param(
    [ValidateSet("enable", "disable", "status")]
    [string]$Action = "status"
)

$ErrorActionPreference = "Continue"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$AppDir = Split-Path -Parent $ScriptDir
$SilentLauncher = Join-Path $ScriptDir "launch_silent.vbs"

$RegPath = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run"
$KeyName = "PeakCut"

if ($Action -eq "status") {
    $existing = (Get-ItemProperty -Path $RegPath -Name $KeyName -ErrorAction SilentlyContinue).$KeyName
    if ($existing) {
        Write-Host "[PeakCut] Autostart is currently: ENABLED" -ForegroundColor Green
        Write-Host "Command: $existing" -ForegroundColor Cyan
    } else {
        Write-Host "[PeakCut] Autostart is currently: DISABLED (Default)" -ForegroundColor Yellow
    }
} elseif ($Action -eq "enable") {
    $cmd = "wscript.exe `"$SilentLauncher`""
    Set-ItemProperty -Path $RegPath -Name $KeyName -Value $cmd
    Write-Host "[SUCCESS] PeakCut will now start automatically when you log into Windows." -ForegroundColor Green
    Write-Host "You can disable this at any time by running scripts\disable_autostart.bat" -ForegroundColor Cyan
} elseif ($Action -eq "disable") {
    Remove-ItemProperty -Path $RegPath -Name $KeyName -ErrorAction SilentlyContinue
    Write-Host "[SUCCESS] PeakCut Windows autostart has been disabled." -ForegroundColor Green
}
