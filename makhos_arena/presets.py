"""Optional 1-click auto-discovery for local Thai Makhos engines and PGN archives.

Nothing here is hardcoded as a runtime requirement: if a path does not exist on
the host machine, that preset is simply omitted. Users can also register any
arbitrary UCI, TCI, or Python GauntletAdapter engine manually.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import sys
from typing import Any

from .config import APP_ROOT, RELOC_TOKEN, EngineConfig

DEFAULT_SEARCH_ROOTS = (
    Path(r"D:\sw\b9_wave2"),
    Path(r"D:\ThaiMakhosEngine"),
)


def _default_play_threads() -> int:
    cpus = os.cpu_count() or 2
    return max(1, min(4, cpus // 2))


def discover_bundled_engines(
    *,
    app_root: str | Path | None = None,
) -> list[EngineConfig]:
    """Detect zero-Python bundled standalone engines shipped inside ``<AppRoot>/engines/``."""
    base = Path(app_root).resolve() if app_root is not None else APP_ROOT.resolve()
    engines_dir = base / "engines"
    if not engines_dir.is_dir():
        return []

    found: list[EngineConfig] = []
    seen_ids: set[str] = set()
    exe_names = ("freed.exe", "freed") if sys.platform == "win32" else ("freed", "freed.exe")

    candidate_dirs = [
        ("freed-v2", "Freed V2", engines_dir / "freed-v2"),
        ("freed", "Freed", engines_dir / "freed"),
    ]
    for eid, label, sub in candidate_dirs:
        if eid in seen_ids or not sub.is_dir():
            continue
        exe_path: Path | None = None
        for ename in exe_names:
            cand = sub / ename
            if cand.is_file():
                exe_path = cand
                break
        if exe_path is None:
            continue
        rel_sub = sub.relative_to(base).as_posix()
        rel_exe = exe_path.relative_to(base).as_posix()
        cmd = [f"{RELOC_TOKEN}/{rel_exe}"]
        model_path = sub / "model.mknnue"
        if model_path.is_file():
            rel_model = model_path.relative_to(base).as_posix()
            cmd.extend(["--nnue-model", f"{RELOC_TOKEN}/{rel_model}"])
        found.append(
            EngineConfig(
                id=eid,
                name=label,
                protocol="uci",
                command=cmd,
                working_dir=f"{RELOC_TOKEN}/{rel_sub}",
                options={
                    "Threads": _default_play_threads(),
                    "Hash": 128,
                    "Rules": "project",
                    "OwnBook": False,
                },
                author="1112eee2",
                notes="Bundled standalone C17 Multi-ISA NNUE Freed engine (zero-Python)",
                verified=True,
                metadata={"source": "bundled"},
            )
        )
        seen_ids.add(eid)
        break

    return found


def discover_local_engines(
    *,
    freed_root: str | Path | None = None,
    gauntlet_root: str | Path | None = None,
    python_exe: str | None = None,
) -> list[EngineConfig]:
    """Detect installed local Thai Makhos engines without mutating any external repo."""
    if python_exe:
        py = python_exe
    elif getattr(sys, "frozen", False):
        py = shutil.which("python") or shutil.which("python3") or "python"
    else:
        py = sys.executable
    found: list[EngineConfig] = list(discover_bundled_engines())

    # 1. Freed V2 candidate (D:\sw\b9_wave2) via native Makhos-UCI
    f_root = Path(freed_root) if freed_root else Path(r"D:\sw\b9_wave2")
    candidate_pointers = [
        ("freed-v2-b9-td2", "Freed V2 (b9_td2_pgo_pool)", f_root / "config" / "gui_release_b9_td2_pgo_pool.json"),
        ("freed-local", "Freed (gui_release)", f_root / "config" / "gui_release.json"),
    ]
    for eid, label, ptr in candidate_pointers:
        if f_root.is_dir() and ptr.is_file():
            found.append(
                EngineConfig(
                    id=eid,
                    name=label,
                    protocol="uci",
                    command=[
                        py,
                        "-B",
                        "-m",
                        "makhos.cli",
                        "uci",
                        "--release-pointer",
                        str(ptr),
                    ],
                    working_dir=str(f_root),
                    options={
                        "Threads": 1,
                        "Hash": 64,
                        "Rules": "project",
                        "OwnBook": False,
                    },
                    author="1112eee2",
                    notes="Freed native AVX2/BMI2 NNUE U3B2 + SpeedPackV3B + Pool (UCI)",
                    metadata={"release_pointer": str(ptr), "source": "auto-discover"},
                )
            )
            break

    # Fallback: check D:\ThaiMakhosEngine if D:\sw\b9_wave2 wasn't present
    if not found:
        alt_root = Path(r"D:\ThaiMakhosEngine")
        alt_ptr = alt_root / "config" / "gui_release.json"
        if alt_root.is_dir() and alt_ptr.is_file():
            found.append(
                EngineConfig(
                    id="freed-main",
                    name="Freed (ThaiMakhosEngine)",
                    protocol="uci",
                    command=[
                        py,
                        "-B",
                        "-m",
                        "makhos.cli",
                        "uci",
                        "--release-pointer",
                        str(alt_ptr),
                    ],
                    working_dir=str(alt_root),
                    options={
                        "Threads": 1,
                        "Hash": 64,
                        "Rules": "project",
                        "OwnBook": False,
                    },
                    author="1112eee2",
                    notes="Freed main release (UCI)",
                    metadata={"release_pointer": str(alt_ptr), "source": "auto-discover"},
                )
            )

    # 2. Local Open-Source Gauntlet engines under D:\ThaiMakhosEngine\build\runs\gauntlet_os
    g_root = (
        Path(gauntlet_root)
        if gauntlet_root
        else Path(r"D:\ThaiMakhosEngine\build\runs\gauntlet_os")
    )
    if g_root.is_dir():
        # 2a. MakHosFish via native TCI v1 protocol!
        mhf_exe = g_root / "bin" / "makhosfish.exe"
        mhf_pat = g_root / "repos" / "makhosfish" / "data" / "patterns" / "thai_e2.mhpw"
        mhf_repo = g_root / "repos" / "makhosfish"
        if mhf_exe.is_file():
            cmd = [str(mhf_exe)]
            if mhf_pat.is_file():
                cmd.extend(["--pattern", str(mhf_pat)])
            cmd.append("tci")
            found.append(
                EngineConfig(
                    id="makhosfish-e2",
                    name="MakHosFish-E2 (TCI)",
                    protocol="tci",
                    command=cmd,
                    working_dir=str(mhf_repo if mhf_repo.is_dir() else g_root),
                    options={
                        "RuleSet": "thai",
                        "Hash": 128,
                        "Eval": "e2" if mhf_pat.is_file() else "e1",
                        "MultiPV": 1,
                    },
                    author="siravidthongsook",
                    notes="C++20 MakHosFish via native TCI v1 (6-window E2 pattern eval)",
                    metadata={
                        "repo_url": "https://github.com/siravidthongsook/makhosfish",
                        "source": "auto-discover",
                    },
                )
            )

        # 2b. Limakhos Engine via GauntletAdapter bridge
        lim_adapter = g_root / "adapters" / "limakhos_adapter.py"
        if lim_adapter.is_file():
            found.append(
                EngineConfig(
                    id="limakhos-rust",
                    name="Limakhos Engine (Rust)",
                    protocol="adapter",
                    adapter_path=str(lim_adapter),
                    adapter_kwargs={},
                    working_dir=str(g_root),
                    author="BoonyakornTanrattanakorn",
                    notes="Rust bitboard engine (~7M NPS, 8 MB TT, TCA 2025 -> Freed isomorphism)",
                    metadata={
                        "repo_url": "https://github.com/BoonyakornTanrattanakorn/limakhos-engine",
                        "source": "auto-discover",
                    },
                )
            )

        # 2c. makhos-thai-next-move via GauntletAdapter bridge
        nm_adapter = g_root / "adapters" / "next_move_adapter.py"
        if nm_adapter.is_file():
            found.append(
                EngineConfig(
                    id="next-move-rust",
                    name="makhos-thai-next-move (Rust + TB4)",
                    protocol="adapter",
                    adapter_path=str(nm_adapter),
                    adapter_kwargs={"threads": 1, "use_tablebases": True},
                    working_dir=str(g_root),
                    author="niicez",
                    notes="Rust PVS/TT engine (~2.4M NPS) + 3-4 piece DTM tablebases",
                    metadata={
                        "repo_url": "https://github.com/niicez/makhos-thai-next-move",
                        "source": "auto-discover",
                    },
                )
            )

        # 2d. CU_Makhos AlphaZero via GauntletAdapter bridge
        az_adapter = g_root / "adapters" / "alphazero_adapter.py"
        if az_adapter.is_file():
            found.append(
                EngineConfig(
                    id="cu-makhos-alphazero",
                    name="CU_Makhos AlphaZero (ResNet-10x128)",
                    protocol="adapter",
                    adapter_path=str(az_adapter),
                    adapter_kwargs={"device": "auto"},
                    working_dir=str(g_root),
                    author="51616",
                    notes="PyTorch ResNet-10x128 (train_iter_268) + CUDA Graph PUCT MCTS",
                    metadata={
                        "repo_url": "https://github.com/51616/CU_Makhos",
                        "source": "auto-discover",
                    },
                )
            )

    return found


def discover_local_pgn_files(
    *,
    extra_dirs: list[str | Path] | None = None,
) -> list[dict[str, Any]]:
    """Find showcase/saved PGN files on disk for 1-click loading in the Database tab."""
    dirs: list[Path] = [
        Path(r"D:\ThaiMakhosEngine\build\runs\gauntlet_os\pgn"),
        Path(r"D:\sw\b9_wave2\saved_games"),
    ]
    if extra_dirs:
        dirs.extend(Path(d) for d in extra_dirs)

    found: list[dict[str, Any]] = []
    seen: set[str] = set()
    for directory in dirs:
        if not directory.is_dir():
            continue
        for ext in ("*.pgn", "*.pdn"):
            for path in sorted(directory.glob(ext)):
                key = str(path.resolve()).lower()
                if key in seen:
                    continue
                seen.add(key)
                stat = path.stat()
                found.append(
                    {
                        "name": path.name,
                        "path": str(path.resolve()),
                        "size_bytes": stat.st_size,
                        "folder": str(directory),
                    }
                )
    return found
