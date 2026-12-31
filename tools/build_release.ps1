<#
.SYNOPSIS
    Build MakhosArena standalone Windows GUI executable and portable ZIP release.
.DESCRIPTION
    Verifies version parity across pyproject.toml and makhos_arena/__init__.py,
    runs headless Qt tests (QT_QPA_PLATFORM=offscreen), stages a clean PyInstaller
    build under dist_stage/ so directory locks on dist\MakhosArena never cause
    WinError 5, optionally bundles standalone Freed V3.1 (single-file embedded NNUE)
    and/or Freed V2 engines with clean portable data/ JSON configs, checks for dev
    path/state leaks, and emits release\MakhosArena-v<Version>-win-x64.zip plus
    release\SHA256SUMS.txt.
#>
param(
    [string]$Version = "0.2.2",
    [string]$BundleFreedDir = "",
    [string]$BundleFreedV2Dir = "",
    [switch]$SkipTests
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$PrevQtPlatform = $env:QT_QPA_PLATFORM
Push-Location $RepoRoot

try {
    Write-Host "[0/5] Verifying version parity ($Version) across pyproject.toml and makhos_arena/__init__.py..."
    @'
import ast
import pathlib
import sys
import tomllib

expected = sys.argv[1].strip()
root = pathlib.Path(sys.argv[2])

pyproject_data = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
pyproject_ver = str(pyproject_data.get("project", {}).get("version", "")).strip()

init_tree = ast.parse((root / "makhos_arena" / "__init__.py").read_text(encoding="utf-8"))
init_ver = ""
for node in init_tree.body:
    if isinstance(node, ast.Assign):
        for target in node.targets:
            if isinstance(target, ast.Name) and target.id == "__version__":
                if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                    init_ver = node.value.value.strip()

if not expected or expected != pyproject_ver or expected != init_ver:
    sys.stderr.write(
        "Version parity check failed: "
        f"-Version={expected!r}, pyproject.toml={pyproject_ver!r}, "
        f"makhos_arena/__init__.py={init_ver!r}\n"
    )
    sys.exit(1)

print(f"  Version parity verified: {expected}")
'@ | python -B - $Version $RepoRoot
    if ($LASTEXITCODE -ne 0) { throw "Version parity verification failed for Version=$Version" }

    if (-not $SkipTests) {
        Write-Host "[1/5] Running headless unit tests (QT_QPA_PLATFORM=offscreen)..."
        $env:QT_QPA_PLATFORM = "offscreen"
        python -B -c "import pytest" 2>$null
        if ($LASTEXITCODE -eq 0) {
            python -B -m pytest -q
        } else {
            python -B -m unittest discover -s tests -q
        }
        if ($LASTEXITCODE -ne 0) { throw "Unit tests failed (exit $LASTEXITCODE)" }
    }

    Write-Host "[2/5] Building MakhosArena.exe via PyInstaller (--windowed --onedir, staged)..."
    $BuildStamp = "{0}_{1}" -f (Get-Date -Format "yyyyMMdd_HHmmss"), $PID
    $StageBase = Join-Path $RepoRoot "dist_stage"
    $StageRoot = Join-Path $StageBase ("v{0}_{1}" -f $Version, $BuildStamp)
    $StageDistRoot = Join-Path $StageRoot "dist"
    $StageWorkRoot = Join-Path $StageRoot "work"
    New-Item -ItemType Directory -Force -Path $StageDistRoot | Out-Null
    New-Item -ItemType Directory -Force -Path $StageWorkRoot | Out-Null

    python -B -m PyInstaller --noconfirm --clean --distpath $StageDistRoot --workpath $StageWorkRoot "makhos_arena.spec"
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed (exit $LASTEXITCODE)" }

    $StageDistDir = Join-Path $StageDistRoot "MakhosArena"
    $StageExePath = Join-Path $StageDistDir "MakhosArena.exe"
    if (-not (Test-Path -LiteralPath $StageExePath -PathType Leaf)) {
        throw "Expected EXE missing: $StageExePath"
    }

    Write-Host "[3/5] Verifying PE Subsystem == IMAGE_SUBSYSTEM_WINDOWS_GUI (2)..."
    $subsys = @'
import struct
import sys

with open(sys.argv[1], "rb") as fh:
    data = fh.read()
pe_off = struct.unpack_from("<I", data, 0x3C)[0]
assert data[pe_off:pe_off + 4] == b"PE\x00\x00", "Invalid PE header"
opt_off = pe_off + 24
subsystem = struct.unpack_from("<H", data, opt_off + 68)[0]
print(subsystem)
'@ | python -B - $StageExePath
    if ($LASTEXITCODE -ne 0 -or $subsys.Trim() -ne "2") {
        throw "Expected PE Subsystem 2 (WINDOWS_GUI), got: $subsys"
    }
    Write-Host "  PE Subsystem verified: $($subsys.Trim()) (IMAGE_SUBSYSTEM_WINDOWS_GUI)"

    Write-Host "[4/5] Copying README.md, README_TH.md, and LICENSE into portable folder..."
    Copy-Item -Force (Join-Path $RepoRoot "README.md") (Join-Path $StageDistDir "README.md")
    if (Test-Path (Join-Path $RepoRoot "README_TH.md")) {
        Copy-Item -Force (Join-Path $RepoRoot "README_TH.md") (Join-Path $StageDistDir "README_TH.md")
    }
    if (Test-Path (Join-Path $RepoRoot "LICENSE")) {
        Copy-Item -Force (Join-Path $RepoRoot "LICENSE") (Join-Path $StageDistDir "LICENSE")
    }

    $BundledSpecs = New-Object System.Collections.Generic.List[string]
    $HasV2Bundled = $false

    if ($BundleFreedDir) {
        $FreedSrc = (Resolve-Path -LiteralPath $BundleFreedDir).Path
        $FreedExe = Join-Path $FreedSrc "freed.exe"
        if (-not (Test-Path -LiteralPath $FreedExe -PathType Leaf)) {
            throw "Missing required Freed binary: $FreedExe"
        }
        $ModelFile = Join-Path $FreedSrc "model.mknnue"
        $TuneFile = Join-Path $FreedSrc "freed.exe.tune"
        $HasExternalModel = Test-Path -LiteralPath $ModelFile -PathType Leaf

        if (-not $HasExternalModel) {
            Write-Host "[4b/5] Bundling single-file Freed V3.1 (embedded NNUE) from $FreedSrc..."
            $EngDst = Join-Path $StageDistDir "engines\freed-v3.1"
            New-Item -ItemType Directory -Force -Path $EngDst | Out-Null
            Copy-Item -Force -LiteralPath $FreedExe -Destination (Join-Path $EngDst "freed.exe")
            $FreedLicense = Join-Path $FreedSrc "LICENSE"
            if (Test-Path -LiteralPath $FreedLicense -PathType Leaf) {
                Copy-Item -Force -LiteralPath $FreedLicense -Destination (Join-Path $EngDst "LICENSE")
            }
            if (Test-Path -LiteralPath $TuneFile -PathType Leaf) {
                Copy-Item -Force -LiteralPath $TuneFile -Destination (Join-Path $EngDst "freed.exe.tune")
            }
            $BundledSpecs.Add("v3.1:embedded") | Out-Null
        } else {
            Write-Host "[4b/5] Bundling multi-file Freed V2 (external NNUE) from $FreedSrc..."
            $EngDst = Join-Path $StageDistDir "engines\freed-v2"
            New-Item -ItemType Directory -Force -Path $EngDst | Out-Null
            Copy-Item -Force -LiteralPath $FreedExe -Destination (Join-Path $EngDst "freed.exe")
            Copy-Item -Force -LiteralPath $ModelFile -Destination (Join-Path $EngDst "model.mknnue")
            if (Test-Path -LiteralPath $TuneFile -PathType Leaf) {
                Copy-Item -Force -LiteralPath $TuneFile -Destination (Join-Path $EngDst "freed.exe.tune")
            }
            $BundledSpecs.Add("v2:external") | Out-Null
            $HasV2Bundled = $true
        }
    }

    if ($BundleFreedV2Dir) {
        $FreedV2Src = (Resolve-Path -LiteralPath $BundleFreedV2Dir).Path
        $FreedV2Exe = Join-Path $FreedV2Src "freed.exe"
        if (-not (Test-Path -LiteralPath $FreedV2Exe -PathType Leaf)) {
            throw "Missing required Freed V2 binary: $FreedV2Exe"
        }
        Write-Host "[4c/5] Bundling Freed V2 compatibility engine from $FreedV2Src..."
        $EngV2Dst = Join-Path $StageDistDir "engines\freed-v2"
        New-Item -ItemType Directory -Force -Path $EngV2Dst | Out-Null
        Copy-Item -Force -LiteralPath $FreedV2Exe -Destination (Join-Path $EngV2Dst "freed.exe")
        $V2ModelFile = Join-Path $FreedV2Src "model.mknnue"
        $V2TuneFile = Join-Path $FreedV2Src "freed.exe.tune"
        $V2Mode = "embedded"
        if (Test-Path -LiteralPath $V2ModelFile -PathType Leaf) {
            Copy-Item -Force -LiteralPath $V2ModelFile -Destination (Join-Path $EngV2Dst "model.mknnue")
            $V2Mode = "external"
        }
        if (Test-Path -LiteralPath $V2TuneFile -PathType Leaf) {
            Copy-Item -Force -LiteralPath $V2TuneFile -Destination (Join-Path $EngV2Dst "freed.exe.tune")
        }
        if (-not $HasV2Bundled) {
            $BundledSpecs.Add("v2:$V2Mode") | Out-Null
            $HasV2Bundled = $true
        }
    }

    if ($BundledSpecs.Count -gt 0) {
        $DataDst = Join-Path $StageDistDir "data"
        New-Item -ItemType Directory -Force -Path $DataDst | Out-Null
        $SpecsCsv = ($BundledSpecs -join ",")
        @'
import json
import sys
from pathlib import Path

data_dir = Path(sys.argv[1])
root_dir = Path(sys.argv[2])
version = sys.argv[3].strip()
specs = [tok.strip() for tok in sys.argv[4].split(",") if tok.strip()]

engines = []
for spec in specs:
    kind, _, mode = spec.partition(":")
    if kind == "v3.1":
        engines.append(
            {
                "id": "freed-v3.1.0",
                "name": "Freed V3.1.0",
                "protocol": "uci",
                "command": ["%ArenaPath%/engines/freed-v3.1/freed.exe"],
                "working_dir": "%ArenaPath%/engines/freed-v3.1",
                "adapter_path": "",
                "adapter_kwargs": {},
                "options": {
                    "Threads": 4,
                    "Hash": 256,
                    "Rules": "project",
                    "OwnBook": False,
                    "NnueFile": "<embedded>",
                },
                "env": {},
                "author": "1112eee2",
                "notes": "Freed V3.1.0 standalone C17 single-file embedded NNUE (zero-Python)",
                "enabled": True,
                "verified": True,
                "verified_utc": "",
                "discovered_options": [],
                "metadata": {"source": "bundled"},
            }
        )
    elif kind == "v2":
        cmd = ["%ArenaPath%/engines/freed-v2/freed.exe"]
        if mode == "external":
            cmd.extend(["--nnue-model", "%ArenaPath%/engines/freed-v2/model.mknnue"])
        engines.append(
            {
                "id": "freed-v2",
                "name": "Freed V2",
                "protocol": "uci",
                "command": cmd,
                "working_dir": "%ArenaPath%/engines/freed-v2",
                "adapter_path": "",
                "adapter_kwargs": {},
                "options": {
                    "Threads": 4,
                    "Hash": 128,
                    "Rules": "project",
                    "OwnBook": False,
                },
                "env": {},
                "author": "1112eee2",
                "notes": "Freed V2 standalone C17 Multi-ISA NNUE (zero-Python)",
                "enabled": True,
                "verified": True,
                "verified_utc": "",
                "discovered_options": [],
                "metadata": {"source": "bundled"},
            }
        )

engines_payload = {
    "version": 1,
    "engines": engines,
}
(data_dir / "engines.json").write_text(
    json.dumps(engines_payload, indent=2, ensure_ascii=False) + "\n",
    encoding="utf-8",
)

settings_payload = {
    "language": "th",
    "theme": "arena_warm",
    "default_movetime_ms": 1000,
    "default_rules_profile": "project",
}
(data_dir / "settings.json").write_text(
    json.dumps(settings_payload, indent=2, ensure_ascii=False) + "\n",
    encoding="utf-8",
)

primary_engine = engines[0]["name"] if engines else "Freed V3.1.0"
is_embedded = any(s.startswith("v3.1:") for s in specs)
embedded_note = " (NNUE \u0e1d\u0e31\u0e07\u0e43\u0e19\u0e44\u0e1f\u0e25\u0e4c\u0e40\u0e14\u0e35\u0e22\u0e27)" if is_embedded else ""

guide = (
    f"{primary_engine} + MakhosArena v{version} \u2014 \u0e0a\u0e38\u0e14\u0e1e\u0e23\u0e49\u0e2d\u0e21\u0e40\u0e25\u0e48\u0e19\u0e17\u0e31\u0e19\u0e17\u0e35 (\u0e44\u0e21\u0e48\u0e15\u0e49\u0e2d\u0e07\u0e15\u0e34\u0e14\u0e15\u0e31\u0e49\u0e07 Python)\n"
    "1. \u0e41\u0e15\u0e01\u0e44\u0e1f\u0e25\u0e4c ZIP \u0e17\u0e31\u0e49\u0e07\u0e42\u0e1f\u0e25\u0e40\u0e14\u0e2d\u0e23\u0e4c\u0e2d\u0e2d\u0e01\u0e21\u0e32\u0e01\u0e48\u0e2d\u0e19 (\u0e2b\u0e49\u0e32\u0e21\u0e14\u0e31\u0e1a\u0e40\u0e1a\u0e34\u0e25\u0e04\u0e25\u0e34\u0e01\u0e40\u0e1b\u0e34\u0e14\u0e08\u0e32\u0e01\u0e43\u0e19\u0e44\u0e1f\u0e25\u0e4c ZIP \u0e42\u0e14\u0e22\u0e15\u0e23\u0e07)\n"
    "2. \u0e14\u0e31\u0e1a\u0e40\u0e1a\u0e34\u0e25\u0e04\u0e25\u0e34\u0e01 MakhosArena.exe (\u0e2b\u0e32\u0e01 Windows SmartScreen \u0e40\u0e15\u0e37\u0e2d\u0e19 \u0e43\u0e2b\u0e49\u0e01\u0e14 More info -> Run anyway)\n"
    f"3. \u0e04\u0e25\u0e34\u0e01\u0e40\u0e14\u0e34\u0e19\u0e2b\u0e21\u0e32\u0e01\u0e14\u0e33\u0e44\u0e14\u0e49\u0e40\u0e25\u0e22 \u0e1a\u0e2d\u0e17 {primary_engine}{embedded_note} \u0e08\u0e30\u0e40\u0e14\u0e34\u0e19\u0e42\u0e15\u0e49\u0e15\u0e2d\u0e1a\u0e43\u0e2b\u0e49\u0e2d\u0e31\u0e15\u0e42\u0e19\u0e21\u0e31\u0e15\u0e34\u0e17\u0e31\u0e19\u0e17\u0e35\n"
    "4. \u0e2a\u0e25\u0e31\u0e1a\u0e1d\u0e31\u0e48\u0e07/\u0e42\u0e2b\u0e21\u0e14\u0e01\u0e32\u0e23\u0e40\u0e25\u0e48\u0e19\u0e44\u0e14\u0e49\u0e17\u0e35\u0e48\u0e40\u0e21\u0e19\u0e39 \u0e40\u0e01\u0e21 -> \u0e42\u0e2b\u0e21\u0e14\u0e01\u0e32\u0e23\u0e40\u0e25\u0e48\u0e19 \u0e2b\u0e23\u0e37\u0e2d\u0e44\u0e2d\u0e04\u0e2d\u0e19\u0e23\u0e39\u0e1b\u0e2b\u0e38\u0e48\u0e19\u0e22\u0e19\u0e15\u0e4c\u0e1a\u0e19\u0e41\u0e16\u0e1a\u0e40\u0e04\u0e23\u0e37\u0e48\u0e2d\u0e07\u0e21\u0e37\u0e2d\n"
    "5. \u0e15\u0e31\u0e49\u0e07\u0e40\u0e27\u0e25\u0e32\u0e04\u0e34\u0e14\u0e01\u0e14 Ctrl+L | \u0e08\u0e31\u0e14\u0e01\u0e32\u0e23\u0e40\u0e2d\u0e19\u0e08\u0e34\u0e19/\u0e1b\u0e23\u0e31\u0e1a Threads & Hash \u0e01\u0e14 F11 | \u0e40\u0e1b\u0e25\u0e35\u0e48\u0e22\u0e19\u0e2a\u0e35\u0e01\u0e23\u0e30\u0e14\u0e32\u0e19\u0e01\u0e14 F7\n"
    "6. \u0e40\u0e1b\u0e25\u0e35\u0e48\u0e22\u0e19\u0e20\u0e32\u0e29\u0e32 \u0e44\u0e17\u0e22/English \u0e44\u0e14\u0e49\u0e17\u0e35\u0e48\u0e40\u0e21\u0e19\u0e39 \u0e40\u0e04\u0e23\u0e37\u0e48\u0e2d\u0e07\u0e21\u0e37\u0e2d (Extras) -> \u0e40\u0e1b\u0e25\u0e35\u0e48\u0e22\u0e19\u0e20\u0e32\u0e29\u0e32 (Choose Language)\n"
)
(root_dir / "\u0e27\u0e34\u0e18\u0e35\u0e43\u0e0a\u0e49\u0e07\u0e32\u0e19-\u0e2d\u0e48\u0e32\u0e19\u0e01\u0e48\u0e2d\u0e19\u0e40\u0e25\u0e48\u0e19.txt").write_text(guide, encoding="utf-8")
'@ | python -B - $DataDst $StageDistDir $Version $SpecsCsv
        if ($LASTEXITCODE -ne 0) { throw "Failed to generate portable data/ files" }

        $leak = Select-String -Path (Join-Path $DataDst "*.json") -Pattern 'C:\\Python|D:\\sw|D:\\ThaiMakhos|Pinggo|D:\\MakhosArena'
        if ($leak) { throw "Hardcoded dev path leak detected in portable data/: $leak" }

        $stateLeak = Select-String -Path (Join-Path $DataDst "settings.json") -Pattern 'window_geometry_b64|splitter_states'
        if ($stateLeak) { throw "Dev window/splitter geometry leak detected in portable settings.json: $stateLeak" }
    }

    Write-Host "[5/5] Creating portable ZIP and SHA256SUMS.txt..."
    $ReleaseDir = Join-Path $RepoRoot "release"
    New-Item -ItemType Directory -Force -Path $ReleaseDir | Out-Null
    $ZipName = "MakhosArena-v$Version-win-x64.zip"
    $ZipPath = Join-Path $ReleaseDir $ZipName
    if (Test-Path -LiteralPath $ZipPath) { Remove-Item -Force -LiteralPath $ZipPath }

    Compress-Archive -Path $StageDistDir -DestinationPath $ZipPath -CompressionLevel Optimal

    $ExeHash = (Get-FileHash -Algorithm SHA256 -Path $StageExePath).Hash.ToLowerInvariant()
    $ZipHash = (Get-FileHash -Algorithm SHA256 -Path $ZipPath).Hash.ToLowerInvariant()
    $ShaFile = Join-Path $ReleaseDir "SHA256SUMS.txt"
    @(
        "$ZipHash  $ZipName"
        "$ExeHash  MakhosArena/MakhosArena.exe"
    ) | Set-Content -Encoding ASCII -Path $ShaFile

    # Best-effort atomic swap into dist\MakhosArena without failing on directory locks (WinError 5).
    # If the folder itself has an open handle (e.g. an IDE workspace root), mirror its contents in-place
    # via robocopy /MIR so MakhosArena.exe, _internal/, engines/, data/, and docs are synced cleanly.
    $FinalDistDir = Join-Path $RepoRoot "dist\MakhosArena"
    $FinalExePath = $StageExePath
    $DistParent = Join-Path $RepoRoot "dist"
    $BackupDir = Join-Path $DistParent ("MakhosArena.old_{0}" -f $BuildStamp)
    $SyncedToDist = $false
    try {
        New-Item -ItemType Directory -Force -Path $DistParent | Out-Null
        $MovedOld = $false
        if (Test-Path -LiteralPath $FinalDistDir) {
            Move-Item -LiteralPath $FinalDistDir -Destination $BackupDir -ErrorAction Stop
            $MovedOld = $true
        }
        try {
            Move-Item -LiteralPath $StageDistDir -Destination $FinalDistDir -ErrorAction Stop
            $FinalExePath = Join-Path $FinalDistDir "MakhosArena.exe"
            $SyncedToDist = $true
            if ($MovedOld -and (Test-Path -LiteralPath $BackupDir)) {
                Remove-Item -Recurse -Force -LiteralPath $BackupDir -ErrorAction SilentlyContinue
            }
        } catch {
            if ($MovedOld -and (Test-Path -LiteralPath $BackupDir) -and (-not (Test-Path -LiteralPath $FinalDistDir))) {
                Move-Item -LiteralPath $BackupDir -Destination $FinalDistDir -ErrorAction SilentlyContinue
            }
            throw
        }
    } catch {
        Write-Host "  dist\MakhosArena folder handle is locked; syncing contents in-place via robocopy /MIR..."
        New-Item -ItemType Directory -Force -Path $FinalDistDir | Out-Null
        $null = & robocopy $StageDistDir $FinalDistDir /MIR /R:2 /W:1 /NFL /NDL /NJH /NJS /NC /NS /NP
        $rc = $LASTEXITCODE
        if ($rc -lt 8) {
            $FinalExePath = Join-Path $FinalDistDir "MakhosArena.exe"
            $SyncedToDist = $true
        } else {
            Write-Warning "robocopy in-place sync exited with code $rc. Release ZIP/SHA256SUMS succeeded; staged portable folder kept at: $StageDistDir"
        }
    }

    if ($SyncedToDist) {
        Remove-Item -Recurse -Force -LiteralPath $StageRoot -ErrorAction SilentlyContinue
        if ((Test-Path -LiteralPath $StageBase) -and (@(Get-ChildItem -LiteralPath $StageBase -Force).Count -eq 0)) {
            Remove-Item -Force -LiteralPath $StageBase -ErrorAction SilentlyContinue
        }
    }

    Write-Host "Release ready:"
    Write-Host "  EXE : $FinalExePath (SHA256: $ExeHash)"
    Write-Host "  ZIP : $ZipPath (SHA256: $ZipHash)"
    Write-Host "  SUMS: $ShaFile"
} finally {
    if ($null -eq $PrevQtPlatform) {
        Remove-Item Env:QT_QPA_PLATFORM -ErrorAction SilentlyContinue
    } else {
        $env:QT_QPA_PLATFORM = $PrevQtPlatform
    }
    Pop-Location
}
