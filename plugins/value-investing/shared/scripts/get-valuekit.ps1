# get-valuekit.ps1 - make a `vk.cmd` launcher for valuekit and print its path (Windows PowerShell 5.1+ or pwsh).
#
#   $VK = & .\get-valuekit.ps1; & $VK version
#
# Order: an existing working launcher; the prebuilt self-contained binary from GitHub Releases (checked against
# SHA256SUMS); `dotnet run valuekit.cs` when a .NET 10 SDK is installed. Writes the launcher path to the output and
# exits 0, or writes "none" and exits 1 (the skills then fall back to manual mode).
# Environment: VALUEKIT_HOME, VALUEKIT_RELEASE_URL, VALUEKIT_NO_DOWNLOAD (same meaning as get-valuekit.sh).
$ErrorActionPreference = 'Stop'
$kit = if ($env:VALUEKIT_HOME) { $env:VALUEKIT_HOME } else { Join-Path (Get-Location) 'value-work/.kit' }
$bin = Join-Path $kit 'bin'
$isWin = ($PSVersionTable.PSEdition -eq 'Desktop') -or $IsWindows
$vk = Join-Path $bin ($(if ($isWin) { 'vk.cmd' } else { 'vk' }))
$releaseUrl = if ($env:VALUEKIT_RELEASE_URL) { $env:VALUEKIT_RELEASE_URL } else { 'https://github.com/brendankowitz/financial-skills/releases/latest/download' }
function Log($m) { [Console]::Error.WriteLine("get-valuekit: $m") }
function Works($p) { try { & $p version *> $null; return $LASTEXITCODE -eq 0 } catch { return $false } }

function Write-Launcher($exe, $extra) {
    New-Item -ItemType Directory -Force -Path $bin | Out-Null
    if ($isWin) { Set-Content -Path $vk -Encoding ASCII -Value "@echo off`r`n`"$exe`" $extra %*" }
    else { Set-Content -Path $vk -Value "#!/usr/bin/env bash`nexec `"$exe`" $extra `"`$@`"`n"; chmod +x $vk }
}

if ((Test-Path $vk) -and (Works $vk)) { $vk; exit 0 }

function Get-Rid {
    $arch = [System.Runtime.InteropServices.RuntimeInformation]::OSArchitecture.ToString().ToLowerInvariant()
    $os = if ($isWin) { 'win' } elseif ($IsMacOS) { 'osx' } else { 'linux' }
    "$os-$arch"
}

function Try-Download {
    $rid = Get-Rid
    $asset = "valuekit-$rid" + $(if ($rid -like 'win-*') { '.exe' } else { '' })
    $tmp = Join-Path ([IO.Path]::GetTempPath()) ([Guid]::NewGuid())
    New-Item -ItemType Directory -Path $tmp | Out-Null
    try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        Invoke-WebRequest -UseBasicParsing -Uri "$releaseUrl/$asset" -OutFile (Join-Path $tmp $asset)
        Invoke-WebRequest -UseBasicParsing -Uri "$releaseUrl/SHA256SUMS" -OutFile (Join-Path $tmp 'SHA256SUMS')
    } catch { Log "download of $asset failed (no release yet, or github.com blocked): $($_.Exception.Message)"; return $false }
    $want = (Get-Content (Join-Path $tmp 'SHA256SUMS') | Where-Object { ($_ -split '\s+')[1] -in @($asset, "*$asset") } | ForEach-Object { ($_ -split '\s+')[0] }) | Select-Object -First 1
    $got = (Get-FileHash -Algorithm SHA256 (Join-Path $tmp $asset)).Hash.ToLowerInvariant()
    if (-not $want -or $want.ToLowerInvariant() -ne $got) { Log "checksum mismatch for $asset - not using it"; return $false }
    New-Item -ItemType Directory -Force -Path $bin | Out-Null
    $dest = Join-Path $bin $asset
    Move-Item -Force (Join-Path $tmp $asset) $dest
    if (-not $isWin) { chmod +x $dest }
    if (-not (Works $dest)) { Log "$asset does not run here"; return $false }
    Write-Launcher $dest ''
    Log "using release binary $asset"
    return $true
}

if ($env:VALUEKIT_NO_DOWNLOAD -ne '1' -and (Try-Download) -and (Works $vk)) { $vk; exit 0 }

$cs = Join-Path $PSScriptRoot 'valuekit.cs'
$sdks = try { & dotnet --list-sdks 2>$null } catch { $null }
if ($sdks -and ($sdks | Where-Object { [int](($_ -split '\.')[0]) -ge 10 }) -and (Test-Path $cs)) {
    $env:DOTNET_CLI_TELEMETRY_OPTOUT = '1'; $env:DOTNET_NOLOGO = '1'
    Write-Launcher 'dotnet' "run `"$cs`" --"
    if (Works $vk) { Log 'using dotnet run (.NET SDK found)'; $vk; exit 0 }
}

Log 'no valuekit available: no release binary for this platform and no .NET 10 SDK - use manual mode'
Remove-Item -Force -ErrorAction SilentlyContinue $vk
'none'
exit 1
