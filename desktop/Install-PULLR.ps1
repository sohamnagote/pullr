<#
.SYNOPSIS
    PULLR Windows Desktop Application Installer
.DESCRIPTION
    Installs PULLR into %LOCALAPPDATA%\Programs\PULLR, preserves or safely migrates
    existing user data into %LOCALAPPDATA%\PULLR, creates Desktop and Start Menu
    shortcuts, and registers the uninstaller.
#>
param(
    [string]$InstallDir = "$env:LOCALAPPDATA\Programs\PULLR",
    [string]$DataRoot = "$env:LOCALAPPDATA\PULLR",
    [string]$LegacyDataDir = "",
    [switch]$Silent
)

$ErrorActionPreference = "Stop"
$SourceDir = Split-Path -Parent $MyInvocation.MyCommand.Path

function Write-Info([string]$msg) {
    if (-not $Silent) { Write-Host "[PULLR Setup] $msg" -ForegroundColor Cyan }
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
    throw "PULLR requires Windows 10 or Windows 11 (detected OS $($osVer.ToString()))."
}
if (-not [Environment]::Is64BitOperatingSystem) {
    throw "PULLR requires 64-bit Windows."
}
Write-Ok "Windows $($osVer.Major).$($osVer.Minor) x64 verified."

# 2. Verify required distribution files
$required = @(
    (Join-Path $SourceDir "PULLR.exe"),
    (Join-Path $SourceDir "PULLR.ico"),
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

# 3. Gracefully stop any running PULLR instance before updating binaries
$stopScript = Join-Path $SourceDir "Stop-PULLR.ps1"
if (Test-Path $stopScript) {
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $stopScript -Silent -Force | Out-Null
}

# 4. Install application files into %LOCALAPPDATA%\Programs\PULLR
Write-Info "Installing application files to $InstallDir ..."
New-Item -ItemType Directory -Path $InstallDir -Force | Out-Null

$copyFiles = @("PULLR.exe", "PULLR.ico", "PULLR-Setup.exe", "Install-PULLR.ps1", "Uninstall-PULLR.ps1", "Stop-PULLR.ps1", "README.txt")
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

# 5. Prepare %LOCALAPPDATA%\PULLR and preserve/migrate existing data
$DataDir = Join-Path $DataRoot "data"
$LogDir = Join-Path $DataRoot "logs"
$BackupDir = Join-Path $DataRoot "backups"
New-Item -ItemType Directory -Path $DataDir -Force | Out-Null
New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
New-Item -ItemType Directory -Path $BackupDir -Force | Out-Null

$targetDb = Join-Path $DataDir "peakcut.db"
$targetVault = Join-Path $DataDir "gemini_vault.bin"

if ([string]::IsNullOrWhiteSpace($LegacyDataDir)) {
    # Check if running inside or alongside source repo (e.g., dist\PULLR -> ..\..\data)
    $repoDataCandidate = Join-Path (Split-Path -Parent (Split-Path -Parent $SourceDir)) "data"
    if (Test-Path (Join-Path $repoDataCandidate "peakcut.db")) {
        $LegacyDataDir = $repoDataCandidate
    }
}

if (Test-Path $targetDb) {
    Write-Ok "Existing PULLR database detected at $targetDb — preserved untouched."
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

    # Copy legacy .env / storage.json if present and not already set in DataRoot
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

# 6. Create Desktop and Start Menu shortcuts
$WshShell = New-Object -ComObject WScript.Shell
$ExePath = Join-Path $InstallDir "PULLR.exe"
$IcoPath = Join-Path $InstallDir "PULLR.ico"

$DesktopLnk = Join-Path ([Environment]::GetFolderPath("Desktop")) "PULLR.lnk"
$sc = $WshShell.CreateShortcut($DesktopLnk)
$sc.TargetPath = $ExePath
$sc.WorkingDirectory = $InstallDir
$sc.Description = "PULLR AI Video Clipping Studio"
$sc.IconLocation = "$IcoPath,0"
$sc.Save()
Write-Ok "Desktop shortcut created: $DesktopLnk"

$StartMenuLnk = Join-Path ([Environment]::GetFolderPath("Programs")) "PULLR.lnk"
$sm = $WshShell.CreateShortcut($StartMenuLnk)
$sm.TargetPath = $ExePath
$sm.WorkingDirectory = $InstallDir
$sm.Description = "PULLR AI Video Clipping Studio"
$sm.IconLocation = "$IcoPath,0"
$sm.Save()
Write-Ok "Start Menu shortcut created: $StartMenuLnk"

# 7. Register application in Windows Uninstall registry (HKCU)
$RegPath = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\PULLR"
New-Item -Path $RegPath -Force | Out-Null
Set-ItemProperty -Path $RegPath -Name "DisplayName" -Value "PULLR"
Set-ItemProperty -Path $RegPath -Name "DisplayVersion" -Value "2026.11.30"
Set-ItemProperty -Path $RegPath -Name "Publisher" -Value "PULLR Studio"
Set-ItemProperty -Path $RegPath -Name "InstallLocation" -Value $InstallDir
Set-ItemProperty -Path $RegPath -Name "DisplayIcon" -Value "$IcoPath,0"
$UninstallCmd = "powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$InstallDir\Uninstall-PULLR.ps1`""
Set-ItemProperty -Path $RegPath -Name "UninstallString" -Value $UninstallCmd
Set-ItemProperty -Path $RegPath -Name "NoModify" -Value 1 -Type DWord
Set-ItemProperty -Path $RegPath -Name "NoRepair" -Value 1 -Type DWord
Write-Ok "Registered PULLR in Windows Apps & Features."

# 8. Verify installed launcher
if (-not (Test-Path $ExePath) -or -not (Test-Path $DesktopLnk)) {
    throw "Installation verification failed."
}
Write-Ok "PULLR installation verified at $InstallDir"
exit 0
