<#
.SYNOPSIS
    Build MakhosArena standalone Windows GUI executable and portable ZIP release.
#>
param(
    [string]$Version = "0.1.0",
    [switch]$SkipTests
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Push-Location $RepoRoot

try {
    if (-not $SkipTests) {
        Write-Host "[1/5] Running unit tests..."
        python -B -m unittest discover -s tests -q
        if ($LASTEXITCODE -ne 0) { throw "Unit tests failed (exit $LASTEXITCODE)" }
    }

    Write-Host "[2/5] Building MakhosArena.exe via PyInstaller (--windowed --onedir)..."
    if (Test-Path "dist\MakhosArena") { Remove-Item -Recurse -Force "dist\MakhosArena" }
    if (Test-Path "build\makhos_arena") { Remove-Item -Recurse -Force "build\makhos_arena" }

    python -B -m PyInstaller --noconfirm --clean "makhos_arena.spec"
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed (exit $LASTEXITCODE)" }

    $ExePath = Join-Path $RepoRoot "dist\MakhosArena\MakhosArena.exe"
    if (-not (Test-Path $ExePath)) { throw "Expected EXE missing: $ExePath" }

    Write-Host "[3/5] Verifying PE Subsystem == IMAGE_SUBSYSTEM_WINDOWS_GUI (2)..."
    $subsys = @'
import struct, sys
data = open(sys.argv[1], "rb").read()
pe_off = struct.unpack_from("<I", data, 0x3C)[0]
assert data[pe_off:pe_off+4] == b"PE\x00\x00", "Invalid PE header"
opt_off = pe_off + 24
subsystem = struct.unpack_from("<H", data, opt_off + 68)[0]
print(subsystem)
'@ | python -B - $ExePath
    if ($subsys.Trim() -ne "2") {
        throw "Expected PE Subsystem 2 (WINDOWS_GUI), got: $subsys"
    }
    Write-Host "  PE Subsystem verified: $subsys (IMAGE_SUBSYSTEM_WINDOWS_GUI)"

    Write-Host "[4/5] Copying README.md and LICENSE into portable folder..."
    Copy-Item -Force (Join-Path $RepoRoot "README.md") (Join-Path $RepoRoot "dist\MakhosArena\README.md")
    if (Test-Path (Join-Path $RepoRoot "LICENSE")) {
        Copy-Item -Force (Join-Path $RepoRoot "LICENSE") (Join-Path $RepoRoot "dist\MakhosArena\LICENSE")
    }

    Write-Host "[5/5] Creating portable ZIP and SHA256SUMS.txt..."
    $ReleaseDir = Join-Path $RepoRoot "release"
    New-Item -ItemType Directory -Force -Path $ReleaseDir | Out-Null
    $ZipName = "MakhosArena-v$Version-win-x64.zip"
    $ZipPath = Join-Path $ReleaseDir $ZipName
    if (Test-Path $ZipPath) { Remove-Item -Force $ZipPath }

    Compress-Archive -Path (Join-Path $RepoRoot "dist\MakhosArena") -DestinationPath $ZipPath -CompressionLevel Optimal

    $ExeHash = (Get-FileHash -Algorithm SHA256 -Path $ExePath).Hash.ToLowerInvariant()
    $ZipHash = (Get-FileHash -Algorithm SHA256 -Path $ZipPath).Hash.ToLowerInvariant()
    $ShaFile = Join-Path $ReleaseDir "SHA256SUMS.txt"
    @(
        "$ZipHash  $ZipName"
        "$ExeHash  MakhosArena/MakhosArena.exe"
    ) | Set-Content -Encoding ASCII -Path $ShaFile

    Write-Host "Release ready:"
    Write-Host "  EXE : $ExePath (SHA256: $ExeHash)"
    Write-Host "  ZIP : $ZipPath (SHA256: $ZipHash)"
    Write-Host "  SUMS: $ShaFile"
} finally {
    Pop-Location
}
