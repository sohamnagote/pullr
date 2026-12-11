<#
.SYNOPSIS
    Builds the clean production Windows distribution of KLYP STUDIO under dist\KLYP-STUDIO\
#>
$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$DistDir = Join-Path $RepoRoot "dist\KLYP-STUDIO"

Write-Host "[Build] Assembling KLYP STUDIO production distribution in $DistDir ..." -ForegroundColor Cyan

if (Test-Path $DistDir) {
    Remove-Item $DistDir -Recurse -Force
}
New-Item -ItemType Directory -Path $DistDir -Force | Out-Null

# 1. Compile native executables
$csc = "C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if (-not (Test-Path $csc)) { throw "C# compiler not found at $csc" }

$icoSrc = Join-Path $RepoRoot "klyp-studio.ico"
$outExe = Join-Path $DistDir "KLYP-STUDIO.exe"
$outSetup = Join-Path $DistDir "KLYP-STUDIO-Setup.exe"
$srcLauncher = Join-Path $RepoRoot "desktop\KLYPStudioLauncher.cs"
$srcSetup = Join-Path $RepoRoot "desktop\KLYPStudioSetup.cs"
$wv2Dir = Join-Path $RepoRoot "desktop\lib\webview2"
$wv2Core = Join-Path $wv2Dir "Microsoft.Web.WebView2.Core.dll"
$wv2WinForms = Join-Path $wv2Dir "Microsoft.Web.WebView2.WinForms.dll"
$wv2Loader = Join-Path $wv2Dir "WebView2Loader.dll"
foreach ($w in @($wv2Core, $wv2WinForms, $wv2Loader)) {
    if (-not (Test-Path $w)) { throw "Missing WebView2 binary: $w" }
}
& $csc /nologo /target:winexe /platform:x64 /optimize+ "/win32icon:$icoSrc" "/out:$outExe" "$srcLauncher" /r:System.Windows.Forms.dll /r:System.Drawing.dll "/r:$wv2Core" "/r:$wv2WinForms"
if ($LASTEXITCODE -ne 0) { throw "Failed compiling KLYP-STUDIO.exe" }

& $csc /nologo /target:winexe /platform:x64 /optimize+ "/win32icon:$icoSrc" "/out:$outSetup" "$srcSetup" /r:System.Windows.Forms.dll
if ($LASTEXITCODE -ne 0) { throw "Failed compiling KLYP-STUDIO-Setup.exe" }

Copy-Item $icoSrc (Join-Path $DistDir "klyp-studio.ico") -Force
Copy-Item $wv2Core (Join-Path $DistDir "Microsoft.Web.WebView2.Core.dll") -Force
Copy-Item $wv2WinForms (Join-Path $DistDir "Microsoft.Web.WebView2.WinForms.dll") -Force
Copy-Item $wv2Loader (Join-Path $DistDir "WebView2Loader.dll") -Force
Copy-Item (Join-Path $RepoRoot "desktop\Install-KLYP-STUDIO.ps1") (Join-Path $DistDir "Install-KLYP-STUDIO.ps1") -Force
Copy-Item (Join-Path $RepoRoot "desktop\Uninstall-KLYP-STUDIO.ps1") (Join-Path $DistDir "Uninstall-KLYP-STUDIO.ps1") -Force
Copy-Item (Join-Path $RepoRoot "desktop\Stop-KLYP-STUDIO.ps1") (Join-Path $DistDir "Stop-KLYP-STUDIO.ps1") -Force
Copy-Item (Join-Path $RepoRoot "desktop\README.txt") (Join-Path $DistDir "README.txt") -Force

# 2. Copy production backend + frontend (excluding __pycache__, tests, .env, data)
$AppDir = Join-Path $DistDir "application"
$StudioDst = Join-Path $AppDir "studio"
$WebDst = Join-Path $AppDir "web"
& robocopy (Join-Path $RepoRoot "studio") $StudioDst /E /XD "__pycache__" ".pytest_cache" /XF "*.pyc" "*.pyo" /NFL /NDL /NJH /NJS /NC /NS /NP | Out-Null
if ($LASTEXITCODE -ge 8) { throw "Failed copying studio" }
& (Join-Path $RepoRoot ".venv\Scripts\python.exe") -m compileall -q $StudioDst
& robocopy (Join-Path $RepoRoot "web") $WebDst /E /NFL /NDL /NJH /NJS /NC /NS /NP | Out-Null
if ($LASTEXITCODE -ge 8) { throw "Failed copying web" }

# 3. Assets folder
$AssetsDir = Join-Path $DistDir "assets"
New-Item -ItemType Directory -Path $AssetsDir -Force | Out-Null
Copy-Item $icoSrc (Join-Path $AssetsDir "klyp-studio.ico") -Force
foreach ($b in @("favicon.svg", "logo.svg", "logo-light.svg", "icon-192.png", "icon-512.png")) {
    $bp = Join-Path $RepoRoot "web\brand\$b"
    if (Test-Path $bp) { Copy-Item $bp (Join-Path $AssetsDir $b) -Force }
}

# 4. Self-contained Python runtime + site-packages
$PyBase = (& (Join-Path $RepoRoot ".venv\Scripts\python.exe") -c "import sys; print(sys.base_prefix)").Trim()
if (-not (Test-Path $PyBase)) { throw "Base Python runtime not found at $PyBase" }
$PyDst = Join-Path $DistDir "runtime\python"
& robocopy $PyBase $PyDst /E /XD "__pycache__" /XF "*.pyc" /NFL /NDL /NJH /NJS /NC /NS /NP | Out-Null
if ($LASTEXITCODE -ge 8) { throw "Failed copying Python runtime" }

$SpSrc = Join-Path $RepoRoot ".venv\Lib\site-packages"
$SpDst = Join-Path $DistDir "runtime\site-packages"
& robocopy $SpSrc $SpDst /E /XD "__pycache__" "pip" "pip-*" "setuptools*" /XF "*.pyc" /NFL /NDL /NJH /NJS /NC /NS /NP | Out-Null
if ($LASTEXITCODE -ge 8) { throw "Failed copying site-packages" }

# 5. Bundled FFmpeg & FFprobe
$FfmpegSrc = (Get-Command ffmpeg.exe -ErrorAction SilentlyContinue).Source
if (-not $FfmpegSrc) {
    $FfmpegSrc = "$env:LOCALAPPDATA\Microsoft\WinGet\Packages\Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe\ffmpeg-9.0.2-full_build\bin\ffmpeg.exe"
}
$FfmpegBinDir = Split-Path -Parent $FfmpegSrc
$FfmpegDst = Join-Path $DistDir "runtime\ffmpeg"
New-Item -ItemType Directory -Path $FfmpegDst -Force | Out-Null
Copy-Item (Join-Path $FfmpegBinDir "ffmpeg.exe") (Join-Path $FfmpegDst "ffmpeg.exe") -Force
Copy-Item (Join-Path $FfmpegBinDir "ffprobe.exe") (Join-Path $FfmpegDst "ffprobe.exe") -Force

Write-Host "[OK] Production distribution built at $DistDir" -ForegroundColor Green
Get-ChildItem $DistDir | Select-Object Name,Mode,Length
