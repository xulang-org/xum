#Requires -Version 5.1
<#
.SYNOPSIS
    Install xum (Xu Media Engine) prebuilt Windows x64 release with SHA-256 verification.
.EXAMPLE
    irm https://github.com/xulang-org/xum/releases/latest/download/install.ps1 | iex
#>
$ErrorActionPreference = 'Stop'

$Repo = 'xulang-org/xum'
$DefaultVersion = 'latest'
$Version = if ($env:XUM_VERSION) { $env:XUM_VERSION } else { $DefaultVersion }
$ReleaseBaseUrl = if ($env:XUM_RELEASE_BASE_URL) { $env:XUM_RELEASE_BASE_URL.TrimEnd('/') } else { "https://github.com/$Repo/releases" }
$InstallDir = if ($env:XUM_INSTALL_DIR) { $env:XUM_INSTALL_DIR } else { Join-Path $env:LOCALAPPDATA 'xum' }
$Target = 'windows-x64'

if ([System.Runtime.InteropServices.RuntimeInformation]::OSArchitecture -ne 'X64' -and
    [System.Runtime.InteropServices.RuntimeInformation]::OSArchitecture -ne 'Arm64') {
    throw "Unsupported Windows architecture. xum provides Windows x64 binaries."
}

if ($Version -eq 'latest') {
    $BaseUrl = "$ReleaseBaseUrl/latest/download"
    $Asset = "xum-$Target.zip"
    $Tag = ''
} else {
    $Tag = if ($Version.StartsWith('v')) { $Version } else { "v$Version" }
    $BaseUrl = "$ReleaseBaseUrl/download/$Tag"
    $Asset = "xum-$Tag-$Target.zip"
}

$TmpDir = Join-Path ([System.IO.Path]::GetTempPath()) ("xum-install-" + [System.Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $TmpDir -Force | Out-Null

$InstallParent = Split-Path -Parent $InstallDir
if (-not $InstallParent) { $InstallParent = '.' }
$StageDir = Join-Path $InstallParent (".xum-stage-" + [System.Guid]::NewGuid().ToString('N'))
$BackupDir = Join-Path $InstallParent (".xum-backup-" + [System.Guid]::NewGuid().ToString('N'))
$Swapped = $false

try {
    $ZipPath = Join-Path $TmpDir $Asset
    $SumsPath = Join-Path $TmpDir 'SHA256SUMS'

    Write-Host "Downloading $Asset from $BaseUrl..."
    Invoke-WebRequest -Uri "$BaseUrl/$Asset" -OutFile $ZipPath -UseBasicParsing
    Invoke-WebRequest -Uri "$BaseUrl/SHA256SUMS" -OutFile $SumsPath -UseBasicParsing

    $Matches = @(Get-Content $SumsPath | ForEach-Object { $_.Trim() } | Where-Object { $_ -match "^([0-9a-fA-F]{64})\s+\*?$([regex]::Escape($Asset))$" })
    if ($Matches.Count -eq 0) {
        throw "SHA256SUMS is missing checksum entry for $Asset"
    }
    if ($Matches.Count -gt 1) {
        throw "SHA256SUMS contains duplicate entries ($($Matches.Count)) for $Asset"
    }

    $ExpectedSha = ($Matches[0] -split '\s+')[0].ToLowerInvariant()
    if ($ExpectedSha -notmatch '^[0-9a-f]{64}$') {
        throw "Invalid SHA-256 checksum format in SHA256SUMS for $Asset"
    }
    if (Get-Command Get-FileHash -ErrorAction SilentlyContinue) {
        $ActualSha = (Get-FileHash -Path $ZipPath -Algorithm SHA256).Hash.ToLowerInvariant()
    } else {
        $Hasher = [System.Security.Cryptography.SHA256]::Create()
        try {
            $Stream = [System.IO.File]::OpenRead($ZipPath)
            try {
                $ActualSha = ([System.BitConverter]::ToString($Hasher.ComputeHash($Stream)) -replace '-', '').ToLowerInvariant()
            } finally {
                $Stream.Dispose()
            }
        } finally {
            $Hasher.Dispose()
        }
    }
    if ($ActualSha -ne $ExpectedSha) {
        throw "SHA-256 checksum mismatch for $Asset! Expected $ExpectedSha, got $ActualSha."
    }

    $ExtractDir = Join-Path $TmpDir 'extract'
    Expand-Archive -Path $ZipPath -DestinationPath $ExtractDir -Force
    $BundleDir = Get-ChildItem -Path $ExtractDir -Directory | Select-Object -First 1
    if (-not $BundleDir -or
        -not (Test-Path (Join-Path $BundleDir.FullName 'xum.exe')) -or
        -not (Test-Path (Join-Path $BundleDir.FullName 'native'))) {
        throw "Unexpected archive layout in $Asset"
    }

    New-Item -ItemType Directory -Path $InstallParent -Force | Out-Null
    New-Item -ItemType Directory -Path $StageDir -Force | Out-Null
    Copy-Item -Path (Join-Path $BundleDir.FullName '*') -Destination $StageDir -Recurse -Force

    $StagedExe = Join-Path $StageDir 'xum.exe'
    $StagedVer = (& $StagedExe --version 2>&1) | Out-String
    if ($LASTEXITCODE -ne 0) {
        throw "Staged xum.exe failed verification (exit $LASTEXITCODE); existing installation kept intact."
    }
    if ($Version -ne 'latest') {
        $ExpVer = $Tag.TrimStart('v')
        if ($StagedVer -notmatch [regex]::Escape("xum $ExpVer")) {
            throw "Staged binary version mismatch (expected xum $ExpVer, got: $StagedVer)"
        }
    }

    $HadExisting = Test-Path $InstallDir
    if ($HadExisting) {
        Move-Item -Path $InstallDir -Destination $BackupDir -ErrorAction Stop
    }
    try {
        Move-Item -Path $StageDir -Destination $InstallDir -ErrorAction Stop
        $Swapped = $true
        $Exe = Join-Path $InstallDir 'xum.exe'
        $VerOut = (& $Exe --version 2>&1) | Out-String
        if ($LASTEXITCODE -ne 0) {
            throw "Installed xum.exe failed verification (exit $LASTEXITCODE)"
        }
    } catch {
        if ($Swapped -and (Test-Path $InstallDir)) {
            Remove-Item -Path $InstallDir -Recurse -Force -ErrorAction SilentlyContinue
        }
        if ($HadExisting -and (Test-Path $BackupDir) -and -not (Test-Path $InstallDir)) {
            Move-Item -Path $BackupDir -Destination $InstallDir -ErrorAction SilentlyContinue
        }
        throw
    }

    if (Test-Path $BackupDir) {
        Remove-Item -Path $BackupDir -Recurse -Force -ErrorAction SilentlyContinue
    }

    # Add InstallDir to current user's PATH if not already present (only after install succeeds)
    $UserPath = [Environment]::GetEnvironmentVariable('Path', 'User')
    $Entries = if ($UserPath) { $UserPath -split ';' | Where-Object { $_ -ne '' } } else { @() }
    if ($Entries -notcontains $InstallDir) {
        $NewUserPath = ($Entries + $InstallDir) -join ';'
        [Environment]::SetEnvironmentVariable('Path', $NewUserPath, 'User')
        $env:Path = "$InstallDir;$env:Path"
        Write-Host "Added $InstallDir to your User PATH (restart open terminals to pick up changes)."
    }

    Write-Host "Installed: $($VerOut.Trim())"
    Write-Host "Location : $Exe"
    Write-Host "Tip      : For full video/audio codecs on Windows, ensure FFmpeg shared DLLs (avcodec/avutil) are on PATH."
} finally {
    if (Test-Path $StageDir) {
        Remove-Item -Path $StageDir -Recurse -Force -ErrorAction SilentlyContinue
    }
    Remove-Item -Path $TmpDir -Recurse -Force -ErrorAction SilentlyContinue
}
