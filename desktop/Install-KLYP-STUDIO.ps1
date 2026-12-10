<#
.SYNOPSIS
    KLYP STUDIO Windows Desktop Application Installer
.DESCRIPTION
    Installs KLYP STUDIO into %LOCALAPPDATA%\Programs\KLYP STUDIO, preserves or safely migrates
    existing user data into %LOCALAPPDATA%\KLYP STUDIO, creates Desktop and Start Menu
    shortcuts, and registers the uninstaller.
#>
param(
    [string]$InstallDir = "$env:LOCALAPPDATA\Programs\KLYP STUDIO",
    [string]$DataRoot = "$env:LOCALAPPDATA\KLYP STUDIO",
    [string]$LegacyDataDir = "",
    [switch]$Silent
)

$ErrorActionPreference = "Stop"
$SourceDir = Split-Path -Parent $MyInvocation.MyCommand.Path

function Write-Info([string]$msg) {
    if (-not $Silent) { Write-Host "[KLYP STUDIO Setup] $msg" -ForegroundColor Cyan }
}
function Write-Ok([string]$msg) {
    if (-not $Silent) { Write-Host "[OK] $msg" -ForegroundColor Green }
}
function Write-Warn([string]$msg) {
    if (-not $Silent) { Write-Host "[WARN] $msg" -ForegroundColor Yellow }
}

# 1. Windows compatibility check
$osVer = [System.Environment]::OSVersion.Version
if ($osVer.Major -lt 10) {
    throw "KLYP STUDIO requires Windows 10 or Windows 11 (detected OS $($osVer.ToString()))."
}
if (-not [Environment]::Is64BitOperatingSystem) {
    throw "KLYP STUDIO requires 64-bit Windows."
}
Write-Ok "Windows $($osVer.Major).$($osVer.Minor) x64 verified."

# 2. Verify required distribution files
$required = @(
    (Join-Path $SourceDir "KLYP-STUDIO.exe"),
    (Join-Path $SourceDir "klyp-studio.ico"),
    (Join-Path $SourceDir "application\studio\server.py"),
    (Join-Path $SourceDir "application\web\index.html"),
    (Join-Path $SourceDir "runtime\python\python.exe"),
    (Join-Path $SourceDir "runtime\python\pythonw.exe"),
    (Join-Path $SourceDir "runtime\ffmpeg\ffmpeg.exe"),
    (Join-Path $SourceDir "runtime\ffmpeg\ffprobe.exe")
)
foreach ($req in $required) {
    if (-not (Test-Path $req)) {
        throw "Missing required distribution file: $req"
    }
}
Write-Ok "Production application files and bundled runtimes verified."

# 3. Gracefully stop any running KLYP STUDIO / legacy PULLR instance before updating binaries
$stopScript = Join-Path $SourceDir "Stop-KLYP-STUDIO.ps1"
if (Test-Path $stopScript) {
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $stopScript -Silent -Force | Out-Null
}

# 4. Install application files into %LOCALAPPDATA%\Programs\KLYP STUDIO
Write-Info "Installing application files to $InstallDir ..."
New-Item -ItemType Directory -Path $InstallDir -Force | Out-Null

$copyFiles = @("KLYP-STUDIO.exe", "klyp-studio.ico", "KLYP-STUDIO-Setup.exe", "Install-KLYP-STUDIO.ps1", "Uninstall-KLYP-STUDIO.ps1", "Stop-KLYP-STUDIO.ps1", "README.txt")
foreach ($f in $copyFiles) {
    $src = Join-Path $SourceDir $f
    if (Test-Path $src) {
        Copy-Item -Path $src -Destination (Join-Path $InstallDir $f) -Force
    }
}

foreach ($dirName in @("application", "runtime", "assets")) {
    $srcDir = Join-Path $SourceDir $dirName
    $dstDir = Join-Path $InstallDir $dirName
    if (Test-Path $srcDir) {
        & robocopy $srcDir $dstDir /MIR /R:2 /W:1 /NFL /NDL /NJH /NJS /NC /NS /NP | Out-Null
        if ($LASTEXITCODE -ge 8) {
            throw "Failed copying $dirName to $dstDir (robocopy exit code $LASTEXITCODE)."
        }
    }
}
Write-Ok "Application binaries and runtime installed."

# 5. Prepare %LOCALAPPDATA%\KLYP STUDIO and preserve/migrate existing data
$DataDir = Join-Path $DataRoot "data"
$LogDir = Join-Path $DataRoot "logs"
$BackupDir = Join-Path $DataRoot "backups"
New-Item -ItemType Directory -Path $DataDir -Force | Out-Null
New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
New-Item -ItemType Directory -Path $BackupDir -Force | Out-Null

$targetDb = Join-Path $DataDir "peakcut.db"

if ([string]::IsNullOrWhiteSpace($LegacyDataDir)) {
    $legacyPullrData = Join-Path "$env:LOCALAPPDATA\PULLR" "data"
    $repoDataCandidate = Join-Path (Split-Path -Parent (Split-Path -Parent $SourceDir)) "data"
    if (Test-Path (Join-Path $legacyPullrData "peakcut.db")) {
        $LegacyDataDir = $legacyPullrData
    } elseif (Test-Path (Join-Path $repoDataCandidate "peakcut.db")) {
        $LegacyDataDir = $repoDataCandidate
    }
}

if (Test-Path $targetDb) {
    Write-Ok "Existing KLYP STUDIO database detected at $targetDb — preserved untouched."
} elseif ($LegacyDataDir -and (Test-Path $LegacyDataDir)) {
    Write-Info "Migrating existing data from $LegacyDataDir to $DataDir (preserving original)..."
    $stamp = (Get-Date).ToString("yyyyMMdd_HHmmss")
    $preBackup = Join-Path $BackupDir "pre_install_$stamp"
    New-Item -ItemType Directory -Path $preBackup -Force | Out-Null
    foreach ($meta in @("peakcut.db", "gemini_vault.bin", "gemini_keys.json", "ai.json", "transcription_settings.json")) {
        $mp = Join-Path $LegacyDataDir $meta
        if (Test-Path $mp) { Copy-Item $mp (Join-Path $preBackup $meta) -Force }
    }
    Write-Ok "Pre-migration backup created at $preBackup"

    & robocopy $LegacyDataDir $DataDir /E /R:2 /W:1 /XD "logs" "tmp" "broll_cache" "sfx_cache" /XF "*.pid" "peakcut.db-wal" "peakcut.db-shm" /NFL /NDL /NJH /NJS /NC /NS /NP | Out-Null
    if ($LASTEXITCODE -ge 8) {
        throw "Data migration failed (robocopy exit code $LASTEXITCODE)."
    }

    $legacyParent = Split-Path -Parent $LegacyDataDir
    $legacyEnv = Join-Path $legacyParent ".env"
    $targetEnv = Join-Path $DataRoot ".env"
    if ((Test-Path $legacyEnv) -and -not (Test-Path $targetEnv)) {
        Copy-Item $legacyEnv $targetEnv -Force
    }
    Write-Ok "Existing database, Gemini keys, models, and projects migrated safely."
} else {
    Write-Info "Fresh data directory ready at $DataDir"
}

# 6. Create Desktop and Start Menu shortcuts (and remove any legacy PULLR shortcuts)
foreach ($oldLnk in @(
    (Join-Path ([Environment]::GetFolderPath("Desktop")) "PULLR.lnk"),
    (Join-Path ([Environment]::GetFolderPath("Programs")) "PULLR.lnk"),
    (Join-Path ([Environment]::GetFolderPath("Desktop")) "PeakCut.lnk"),
    (Join-Path ([Environment]::GetFolderPath("Programs")) "PeakCut.lnk")
)) {
    if (Test-Path $oldLnk) { Remove-Item $oldLnk -Force -ErrorAction SilentlyContinue }
}

$WshShell = New-Object -ComObject WScript.Shell
$ExePath = Join-Path $InstallDir "KLYP-STUDIO.exe"
$IcoPath = Join-Path $InstallDir "klyp-studio.ico"

$DesktopLnk = Join-Path ([Environment]::GetFolderPath("Desktop")) "KLYP STUDIO.lnk"
$sc = $WshShell.CreateShortcut($DesktopLnk)
$sc.TargetPath = $ExePath
$sc.WorkingDirectory = $InstallDir
$sc.Description = "KLYP STUDIO - AI Video Clipping Studio"
$sc.IconLocation = "$IcoPath,0"
$sc.Save()
Write-Ok "Desktop shortcut created: $DesktopLnk"

$StartMenuLnk = Join-Path ([Environment]::GetFolderPath("Programs")) "KLYP STUDIO.lnk"
$sm = $WshShell.CreateShortcut($StartMenuLnk)
$sm.TargetPath = $ExePath
$sm.WorkingDirectory = $InstallDir
$sm.Description = "KLYP STUDIO - AI Video Clipping Studio"
$sm.IconLocation = "$IcoPath,0"
$sm.Save()
Write-Ok "Start Menu shortcut created: $StartMenuLnk"

# 7. Register application in Windows Uninstall registry (HKCU) and remove legacy PULLR program registration/binaries
Remove-Item -Path "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\PULLR" -Recurse -Force -ErrorAction SilentlyContinue
$oldProgramsDir = "$env:LOCALAPPDATA\Programs\PULLR"
if (Test-Path $oldProgramsDir) {
    Remove-Item -Path $oldProgramsDir -Recurse -Force -ErrorAction SilentlyContinue
}

$RegPath = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\KLYP STUDIO"
New-Item -Path $RegPath -Force | Out-Null
Set-ItemProperty -Path $RegPath -Name "DisplayName" -Value "KLYP STUDIO"
Set-ItemProperty -Path $RegPath -Name "DisplayVersion" -Value "1.1.0"
Set-ItemProperty -Path $RegPath -Name "Publisher" -Value "KLYP STUDIO"
Set-ItemProperty -Path $RegPath -Name "InstallLocation" -Value $InstallDir
Set-ItemProperty -Path $RegPath -Name "DisplayIcon" -Value "$IcoPath,0"
$UninstallCmd = "powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$InstallDir\Uninstall-KLYP-STUDIO.ps1`""
Set-ItemProperty -Path $RegPath -Name "UninstallString" -Value $UninstallCmd
Set-ItemProperty -Path $RegPath -Name "NoModify" -Value 1 -Type DWord
Set-ItemProperty -Path $RegPath -Name "NoRepair" -Value 1 -Type DWord
Write-Ok "Registered KLYP STUDIO in Windows Apps & Features."

# 8. Verify installed launcher
if (-not (Test-Path $ExePath) -or -not (Test-Path $DesktopLnk)) {
    throw "Installation verification failed."
}
Write-Ok "KLYP STUDIO installation verified at $InstallDir"
exit 0
