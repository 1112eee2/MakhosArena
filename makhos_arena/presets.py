"""Optional 1-click auto-discovery for local Thai Makhos engines and PGN archives.

Nothing here is hardcoded as a runtime requirement: if a path does not exist on
the host machine, that preset is simply omitted. Users can also register any
arbitrary UCI, TCI, or Python GauntletAdapter engine manually.
"""

from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import sys
from typing import Any

from .config import APP_ROOT, RELOC_TOKEN, EngineConfig

DEFAULT_SEARCH_ROOTS = (
    APP_ROOT.parent / "Freed",
    APP_ROOT.parent / "ThaiMakhosEngine",
)


def _env_path(name: str) -> Path | None:
    raw = os.environ.get(name, "").strip()
    return Path(raw) if raw else None


def _candidate_freed_roots(explicit: str | Path | None) -> list[Path]:
    roots: list[Path] = []
    if explicit:
        roots.append(Path(explicit))
    env_root = _env_path("FREED_ROOT")
    if env_root is not None:
        roots.append(env_root)
    roots.extend(DEFAULT_SEARCH_ROOTS)
    return roots


def _candidate_gauntlet_roots(explicit: str | Path | None) -> list[Path]:
    roots: list[Path] = []
    if explicit:
        roots.append(Path(explicit))
    env_root = _env_path("MAKHOS_GAUNTLET_ROOT")
    if env_root is not None:
        roots.append(env_root)
    for base in _candidate_freed_roots(None):
        roots.append(base / "build" / "runs" / "gauntlet_os")
    return roots


def _default_play_threads() -> int:
    cpus = os.cpu_count() or 2
    return max(1, min(4, cpus // 2))


def _freed_bundle_sort_key(sub: Path) -> tuple[int, tuple[int, ...], str]:
    """Sort bundled engine folders so newer Freed versions (e.g. freed-v3.1) precede freed-v2 / freed."""
    slug = sub.name.lower().replace(" ", "-")
    is_freed = 1 if (slug == "freed" or slug.startswith("freed-")) else 0
    ver_match = re.search(r"v(\d+(?:\.\d+)*)", slug)
    if ver_match:
        ver_tuple = tuple(int(part) for part in ver_match.group(1).split("."))
    elif slug == "freed":
        ver_tuple = (0,)
    else:
        nums = [int(n) for n in re.findall(r"\d+", slug)]
        ver_tuple = tuple(nums) if nums else (0,)
    return (is_freed, ver_tuple, slug)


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

    # Scan all bundled engine folders, preferring newer Freed versions (freed-v3.1 > freed-v2 > freed).
    candidate_dirs: list[tuple[str, str, Path]] = []
    for child in sorted(
        (p for p in engines_dir.iterdir() if p.is_dir()),
        key=_freed_bundle_sort_key,
        reverse=True,
    ):
        slug = child.name.lower().replace(" ", "-")
        if slug == "freed":
            label = "Freed"
        elif slug.startswith("freed"):
            suffix = child.name[5:].lstrip("-_ ").upper()
            label = f"Freed {suffix}".strip()
        else:
            label = child.name.replace("-", " ").title()
        candidate_dirs.append((slug, label, child))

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

    # 1. Optional external Freed checkout (explicit arg, FREED_ROOT env, or sibling directory)
    for f_root in _candidate_freed_roots(freed_root):
        candidate_pointers = [
            ("freed-local", "Freed (gui_release)", f_root / "config" / "gui_release.json"),
        ]
        matched = False
        for eid, label, ptr in candidate_pointers:
            if f_root.is_dir() and ptr.is_file():
                if any(e.id == eid for e in found):
                    matched = True
                    break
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
                        notes="Freed local checkout (UCI)",
                        metadata={"release_pointer": str(ptr), "source": "auto-discover"},
                    )
                )
                matched = True
                break
        if matched:
            break

    # 2. Optional external Open-Source Gauntlet engines (explicit arg, MAKHOS_GAUNTLET_ROOT, or sibling build dir)
    g_root = next((r for r in _candidate_gauntlet_roots(gauntlet_root) if r.is_dir()), None)
    if g_root is not None:
        # 2a. MakHosFish via native TCI v1 protocol!
        mhf_names = (
            ("makhosfish.exe", "makhosfish")
            if sys.platform == "win32"
            else ("makhosfish", "makhosfish.exe")
        )
        mhf_exe = next(
            (g_root / "bin" / name for name in mhf_names if (g_root / "bin" / name).is_file()),
            None,
        )
        mhf_pat = g_root / "repos" / "makhosfish" / "data" / "patterns" / "thai_e2.mhpw"
        mhf_repo = g_root / "repos" / "makhosfish"
        if mhf_exe is not None:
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
        APP_ROOT / "data" / "saved_games",
        APP_ROOT / "pgn",
    ]
    env_pgn = os.environ.get("MAKHOS_PGN_DIRS", "").strip()
    if env_pgn:
        dirs.extend(Path(p) for p in env_pgn.split(os.pathsep) if p.strip())
    for g_root in _candidate_gauntlet_roots(None):
        dirs.append(g_root / "pgn")
    for f_root in _candidate_freed_roots(None):
        dirs.append(f_root / "saved_games")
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
