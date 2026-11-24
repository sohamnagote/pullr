<#
.SYNOPSIS
    PeakCut Desktop and Start Menu Shortcut Creator
.DESCRIPTION
    Creates or updates Windows Desktop and Start Menu shortcuts pointing to the standalone launcher
    with the official multi-resolution PeakCut application icon.
#>
param(
    [switch]$Silent
)

$ErrorActionPreference = "Continue"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$AppDir = Split-Path -Parent $ScriptDir
$IcoPath = Join-Path $AppDir "peakcut.ico"
$SilentLauncher = Join-Path $ScriptDir "launch_silent.vbs"
$BatchLauncher = Join-Path $AppDir "Launch PeakCut.bat"

# Ensure icon exists
if (-not (Test-Path $IcoPath)) {
    try {
        $brandLogo = Join-Path $AppDir "web\brand\logo-email.png"
        $py = Join-Path $AppDir ".venv\Scripts\python.exe"
        if ((Test-Path $brandLogo) -and (Test-Path $py)) {
            & $py -c "from PIL import Image; img=Image.open('$($brandLogo.Replace('\','/'))'); icon=img.crop((0,0,220,220)); icon.save('$($IcoPath.Replace('\','/'))', format='ICO', sizes=[(16,16),(24,24),(32,32),(48,48),(64,64),(128,128),(256,256)])" 2>$null
        }
    } catch {}
}

$WshShell = New-Object -ComObject WScript.Shell

# 1. Desktop Shortcut
$DesktopDir = [Environment]::GetFolderPath("Desktop")
$DesktopLnk = Join-Path $DesktopDir "PeakCut.lnk"

try {
    $Shortcut = $WshShell.CreateShortcut($DesktopLnk)
    $Shortcut.TargetPath = "wscript.exe"
    $Shortcut.Arguments = "`"$SilentLauncher`""
    $Shortcut.WorkingDirectory = $AppDir
    $Shortcut.WindowStyle = 1
    $Shortcut.Description = "Launch PeakCut Personal AI Clipping Workstation"
    if (Test-Path $IcoPath) {
        $Shortcut.IconLocation = "$IcoPath,0"
    }
    $Shortcut.Save()
    if (-not $Silent) {
        Write-Host "[SUCCESS] Created Desktop Shortcut: $DesktopLnk" -ForegroundColor Green
    }
} catch {
    if (-not $Silent) {
        Write-Host "[ERROR] Failed to create Desktop shortcut: $_" -ForegroundColor Red
    }
}

# 2. Start Menu Shortcut
$StartMenuDir = [Environment]::GetFolderPath("Programs")
$StartMenuLnk = Join-Path $StartMenuDir "PeakCut.lnk"

try {
    $ShortcutSM = $WshShell.CreateShortcut($StartMenuLnk)
    $ShortcutSM.TargetPath = "wscript.exe"
    $ShortcutSM.Arguments = "`"$SilentLauncher`""
    $ShortcutSM.WorkingDirectory = $AppDir
    $ShortcutSM.WindowStyle = 1
    $ShortcutSM.Description = "Launch PeakCut Personal AI Clipping Workstation"
    if (Test-Path $IcoPath) {
        $ShortcutSM.IconLocation = "$IcoPath,0"
    }
    $ShortcutSM.Save()
    if (-not $Silent) {
        Write-Host "[SUCCESS] Created Start Menu Shortcut: $StartMenuLnk" -ForegroundColor Green
    }
} catch {
    if (-not $Silent) {
        Write-Host "[WARN] Start Menu shortcut creation skipped: $_" -ForegroundColor Yellow
    }
}
