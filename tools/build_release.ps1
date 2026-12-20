<#
.SYNOPSIS
    Build MakhosArena standalone Windows GUI executable and portable ZIP release.
#>
param(
    [string]$Version = "0.2.1",
    [string]$BundleFreedDir = "",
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

    Write-Host "[4/5] Copying README.md, README_TH.md, and LICENSE into portable folder..."
    $DistDir = Join-Path $RepoRoot "dist\MakhosArena"
    Copy-Item -Force (Join-Path $RepoRoot "README.md") (Join-Path $DistDir "README.md")
    if (Test-Path (Join-Path $RepoRoot "README_TH.md")) {
        Copy-Item -Force (Join-Path $RepoRoot "README_TH.md") (Join-Path $DistDir "README_TH.md")
    }
    if (Test-Path (Join-Path $RepoRoot "LICENSE")) {
        Copy-Item -Force (Join-Path $RepoRoot "LICENSE") (Join-Path $DistDir "LICENSE")
    }

    if ($BundleFreedDir) {
        Write-Host "[4b/5] Bundling standalone Freed V2 engine from $BundleFreedDir..."
        $FreedSrc = (Resolve-Path -LiteralPath $BundleFreedDir).Path
        $EngDst = Join-Path $DistDir "engines\freed-v2"
        New-Item -ItemType Directory -Force -Path $EngDst | Out-Null
        foreach ($f in @("freed.exe", "model.mknnue", "freed.exe.tune")) {
            $srcFile = Join-Path $FreedSrc $f
            if (-not (Test-Path -LiteralPath $srcFile -PathType Leaf)) {
                throw "Missing required Freed bundle file: $srcFile"
            }
            Copy-Item -Force -LiteralPath $srcFile -Destination (Join-Path $EngDst $f)
        }
        $DataDst = Join-Path $DistDir "data"
        New-Item -ItemType Directory -Force -Path $DataDst | Out-Null
        @'
import json, sys
from pathlib import Path

data_dir = Path(sys.argv[1])
root_dir = Path(sys.argv[2])
engines = [
    {
        "id": "freed-v2",
        "name": "Freed V2",
        "protocol": "uci",
        "command": [
            "%ArenaPath%/engines/freed-v2/freed.exe",
            "--nnue-model",
            "%ArenaPath%/engines/freed-v2/model.mknnue",
        ],
        "working_dir": "%ArenaPath%/engines/freed-v2",
        "options": {"Threads": 4, "Hash": 128, "Rules": "project", "OwnBook": False},
        "author": "1112eee2",
        "notes": "Freed V2 standalone C17 Multi-ISA NNUE (zero-Python)",
        "enabled": True,
        "verified": True,
        "metadata": {"source": "bundled"},
    }
]
(data_dir / "engines.json").write_text(json.dumps(engines, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
settings = {
    "language": "th",
    "theme": "arena_warm",
    "default_movetime_ms": 1000,
    "default_rules_profile": "project",
}
(data_dir / "settings.json").write_text(json.dumps(settings, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
guide = (
    "Freed V2 + MakhosArena \u2014 \u0e0a\u0e38\u0e14\u0e1e\u0e23\u0e49\u0e2d\u0e21\u0e40\u0e25\u0e48\u0e19\u0e17\u0e31\u0e19\u0e17\u0e35 (\u0e44\u0e21\u0e48\u0e15\u0e49\u0e2d\u0e07\u0e15\u0e34\u0e14\u0e15\u0e31\u0e49\u0e07 Python)\n"
    "1. \u0e41\u0e15\u0e01\u0e44\u0e1f\u0e25\u0e4c ZIP \u0e17\u0e31\u0e49\u0e07\u0e42\u0e1f\u0e25\u0e40\u0e14\u0e2d\u0e23\u0e4c\u0e2d\u0e2d\u0e01\u0e21\u0e32\u0e01\u0e48\u0e2d\u0e19\n"
    "2. \u0e14\u0e31\u0e1a\u0e40\u0e1a\u0e34\u0e25\u0e04\u0e25\u0e34\u0e01 MakhosArena.exe (\u0e2b\u0e32\u0e01 SmartScreen \u0e40\u0e15\u0e37\u0e2d\u0e19 \u0e43\u0e2b\u0e49\u0e01\u0e14 More info -> Run anyway)\n"
    "3. \u0e04\u0e25\u0e34\u0e01\u0e40\u0e14\u0e34\u0e19\u0e2b\u0e21\u0e32\u0e01\u0e14\u0e33\u0e44\u0e14\u0e49\u0e40\u0e25\u0e22 \u0e1a\u0e2d\u0e17 Freed V2 \u0e08\u0e30\u0e40\u0e14\u0e34\u0e19\u0e42\u0e15\u0e49\u0e15\u0e2d\u0e1a\u0e43\u0e2b\u0e49\u0e2d\u0e31\u0e15\u0e42\u0e19\u0e21\u0e31\u0e15\u0e34\u0e17\u0e31\u0e19\u0e17\u0e35\n"
    "\u0e2a\u0e25\u0e31\u0e1a\u0e1d\u0e31\u0e48\u0e07\u0e44\u0e14\u0e49\u0e17\u0e35\u0e48\u0e40\u0e21\u0e19\u0e39 \u0e40\u0e01\u0e21 -> \u0e42\u0e2b\u0e21\u0e14\u0e01\u0e32\u0e23\u0e40\u0e25\u0e48\u0e19 \u0e2b\u0e23\u0e37\u0e2d\u0e44\u0e2d\u0e04\u0e2d\u0e19\u0e23\u0e39\u0e1b\u0e2b\u0e38\u0e48\u0e19\u0e22\u0e19\u0e15\u0e4c\u0e1a\u0e19\u0e41\u0e16\u0e1a\u0e40\u0e04\u0e23\u0e37\u0e48\u0e2d\u0e07\u0e21\u0e37\u0e2d\n"
)
(root_dir / "\u0e27\u0e34\u0e18\u0e35\u0e43\u0e0a\u0e49\u0e07\u0e32\u0e19-\u0e2d\u0e48\u0e32\u0e19\u0e01\u0e48\u0e2d\u0e19\u0e40\u0e25\u0e48\u0e19.txt").write_text(guide, encoding="utf-8")
'@ | python -B - $DataDst $DistDir
        if ($LASTEXITCODE -ne 0) { throw "Failed to generate portable data/ files" }
        $leak = Select-String -Path (Join-Path $DataDst "*.json") -Pattern 'C:\\Python|D:\\sw|D:\\ThaiMakhos|Pinggo'
        if ($leak) { throw "Hardcoded dev path leak detected in portable data/: $leak" }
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
