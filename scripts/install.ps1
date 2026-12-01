#Requires -Version 5.1
<#
.SYNOPSIS
    Install xum (Xu Media Engine) prebuilt Windows x64 release with SHA-256 verification.
.EXAMPLE
    irm https://github.com/xulang-org/xum/releases/latest/download/install.ps1 | iex
#>
$ErrorActionPreference = 'Stop'

$Repo = 'xulang-org/xum'
$Version = if ($env:XUM_VERSION) { $env:XUM_VERSION } else { 'latest' }
$InstallDir = if ($env:XUM_INSTALL_DIR) { $env:XUM_INSTALL_DIR } else { Join-Path $env:LOCALAPPDATA 'xum' }
$Target = 'windows-x64'

if ([System.Runtime.InteropServices.RuntimeInformation]::OSArchitecture -ne 'X64' -and
    [System.Runtime.InteropServices.RuntimeInformation]::OSArchitecture -ne 'Arm64') {
    throw "Unsupported Windows architecture. xum provides Windows x64 binaries."
}

if ($Version -eq 'latest') {
    $BaseUrl = "https://github.com/$Repo/releases/latest/download"
    $Asset = "xum-$Target.zip"
} else {
    $Tag = if ($Version.StartsWith('v')) { $Version } else { "v$Version" }
    $BaseUrl = "https://github.com/$Repo/releases/download/$Tag"
    $Asset = "xum-$Tag-$Target.zip"
}

$TmpDir = Join-Path ([System.IO.Path]::GetTempPath()) ("xum-install-" + [System.Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $TmpDir -Force | Out-Null

try {
    $ZipPath = Join-Path $TmpDir $Asset
    $SumsPath = Join-Path $TmpDir 'SHA256SUMS'

    Write-Host "Downloading $Asset from $BaseUrl..."
    Invoke-WebRequest -Uri "$BaseUrl/$Asset" -OutFile $ZipPath -UseBasicParsing
    Invoke-WebRequest -Uri "$BaseUrl/SHA256SUMS" -OutFile $SumsPath -UseBasicParsing

    $ExpectedLine = Get-Content $SumsPath | Where-Object { $_ -match "(\s|\*)$([regex]::Escape($Asset))$" } | Select-Object -First 1
    if ($ExpectedLine) {
        $ExpectedSha = ($ExpectedLine -split '\s+')[0].ToLowerInvariant()
        $ActualSha = (Get-FileHash -Path $ZipPath -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($ActualSha -ne $ExpectedSha) {
            throw "SHA-256 checksum mismatch for $Asset! Expected $ExpectedSha, got $ActualSha."
        }
    }

    $ExtractDir = Join-Path $TmpDir 'extract'
    Expand-Archive -Path $ZipPath -DestinationPath $ExtractDir -Force
    $BundleDir = Get-ChildItem -Path $ExtractDir -Directory | Select-Object -First 1
    if (-not $BundleDir -or -not (Test-Path (Join-Path $BundleDir.FullName 'xum.exe'))) {
        throw "Unexpected archive layout in $Asset"
    }

    if (Test-Path $InstallDir) {
        Remove-Item -Path $InstallDir -Recurse -Force
    }
    New-Item -ItemType Directory -Path $InstallDir -Force | Out-Null
    Copy-Item -Path (Join-Path $BundleDir.FullName '*') -Destination $InstallDir -Recurse -Force

    # Add InstallDir to current user's PATH if not already present
    $UserPath = [Environment]::GetEnvironmentVariable('Path', 'User')
    $Entries = if ($UserPath) { $UserPath -split ';' | Where-Object { $_ -ne '' } } else { @() }
    if ($Entries -notcontains $InstallDir) {
        $NewUserPath = ($Entries + $InstallDir) -join ';'
        [Environment]::SetEnvironmentVariable('Path', $NewUserPath, 'User')
        $env:Path = "$InstallDir;$env:Path"
        Write-Host "Added $InstallDir to your User PATH (restart open terminals to pick up changes)."
    }

    $Exe = Join-Path $InstallDir 'xum.exe'
    $VerOut = & $Exe --version
    Write-Host "Installed: $VerOut"
    Write-Host "Location : $Exe"
    Write-Host "Tip      : For full video/audio codecs on Windows, ensure FFmpeg shared DLLs (avcodec/avutil) are on PATH."
} finally {
    Remove-Item -Path $TmpDir -Recurse -Force -ErrorAction SilentlyContinue
}
