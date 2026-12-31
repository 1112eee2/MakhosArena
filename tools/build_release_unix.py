#!/usr/bin/env python3
"""Build portable Linux/macOS MakhosArena GUI releases (standalone, zero-Python).

Verifies version parity across pyproject.toml, makhos_arena/__init__.py, and
tools/build_release.ps1, packages MakhosArena via PyInstaller (--onedir),
optionally bundles an external standalone UCI engine if --bundle-freed-dir is
explicitly passed, generates clean portable data/settings.json, runs leak and
runtime smoke tests, and emits release/MakhosArena-v<Ver>-<platform>.tar.gz
plus release/SHA256SUMS-<platform>.txt.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import tomllib

REPO_ROOT = Path(__file__).resolve().parents[1]
LEAK_PATTERNS = re.compile(r"C:\\Python|D:\\sw|D:\\ThaiMakhos|Pinggo|D:\\MakhosArena|/home/runner|/Users/runner")
STATE_LEAK_PATTERNS = re.compile(r"window_geometry_b64|splitter_states")


def detect_platform_tag() -> str:
    sys_name = platform.system().lower()
    mach = platform.machine().lower()
    arch = "arm64" if mach in ("arm64", "aarch64") else "x64"
    if sys_name == "darwin":
        return f"macos-{arch}"
    if sys_name == "linux":
        return f"linux-{arch}"
    raise SystemExit(f"Unsupported Unix host for build_release_unix.py: {sys_name}/{mach}")


def verify_version_parity(expected: str) -> str:
    pyproject_ver = str(
        tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        .get("project", {})
        .get("version", "")
    ).strip()

    init_tree = ast.parse((REPO_ROOT / "makhos_arena" / "__init__.py").read_text(encoding="utf-8"))
    init_ver = ""
    for node in init_tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "__version__" for t in node.targets
        ):
            if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                init_ver = node.value.value.strip()

    ps1 = (REPO_ROOT / "tools" / "build_release.ps1").read_text(encoding="utf-8")
    m = re.search(r'\[string\]\$Version\s*=\s*"([^"]+)"', ps1)
    ps1_ver = m.group(1).strip() if m else ""

    target = expected.strip() or pyproject_ver
    if not target or not (target == pyproject_ver == init_ver == ps1_ver):
        raise SystemExit(
            f"Version parity failed: target={target!r}, pyproject={pyproject_ver!r}, "
            f"__init__={init_ver!r}, build_release.ps1={ps1_ver!r}"
        )
    print(f"[0/5] Version parity OK: {target}")
    return target


def write_portable_configs(dist_dir: Path, version: str, bundled: bool, has_external_model: bool) -> None:
    data_dir = dist_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)

    settings_json = (
        json.dumps(
            {
                "language": "th",
                "theme": "arena_warm",
                "default_movetime_ms": 1000,
                "default_rules_profile": "project",
            },
            indent=2,
            ensure_ascii=False,
        )
        + "\n"
    )
    if LEAK_PATTERNS.search(settings_json):
        raise SystemExit("Hardcoded path leak detected in portable settings.json")
    if STATE_LEAK_PATTERNS.search(settings_json):
        raise SystemExit("Window/splitter state leak detected in portable settings.json")
    (data_dir / "settings.json").write_text(settings_json, encoding="utf-8")

    if bundled:
        if not has_external_model:
            eng_entry = {
                "id": "freed-v3.1.0",
                "name": "Freed V3.1.0",
                "protocol": "uci",
                "command": ["%ArenaPath%/engines/freed-v3.1/freed"],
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
        else:
            eng_entry = {
                "id": "freed-v3",
                "name": "Freed V3",
                "protocol": "uci",
                "command": [
                    "%ArenaPath%/engines/freed-v3.1/freed",
                    "--nnue-model",
                    "%ArenaPath%/engines/freed-v3.1/model.mknnue",
                ],
                "working_dir": "%ArenaPath%/engines/freed-v3.1",
                "adapter_path": "",
                "adapter_kwargs": {},
                "options": {
                    "Threads": 4,
                    "Hash": 256,
                    "Rules": "project",
                    "OwnBook": False,
                },
                "env": {},
                "author": "1112eee2",
                "notes": "Freed standalone C17 Multi-ISA NNUE (zero-Python)",
                "enabled": True,
                "verified": True,
                "verified_utc": "",
                "discovered_options": [],
                "metadata": {"source": "bundled"},
            }
        engines_json = json.dumps({"version": 1, "engines": [eng_entry]}, indent=2, ensure_ascii=False) + "\n"
        if LEAK_PATTERNS.search(engines_json):
            raise SystemExit("Hardcoded path leak detected in portable engines.json")
        (data_dir / "engines.json").write_text(engines_json, encoding="utf-8")

    guide = (
        f"MakhosArena v{version} — Thai Makhos Desktop GUI (Linux / macOS, standalone)\n"
        "1. แตกไฟล์ .tar.gz ทั้งโฟลเดอร์ออกมาก่อน (tar -xzf MakhosArena-*.tar.gz)\n"
        "2. เปิดเทอร์มินัลในโฟลเดอร์ MakhosArena แล้วรัน ./MakhosArena\n"
        "   (บน macOS หาก Gatekeeper เตือนครั้งแรก ให้คลิกขวา -> Open หรือรัน xattr -dr com.apple.quarantine .)\n"
        "3. เพิ่มเอนจิน UCI/TCI (เช่น Freed) ได้ที่กด F11 -> Add Engine แล้วเลือกไฟล์เอนจิน\n"
        "4. ตั้งเวลาคิดกด Ctrl+L | จัดการเอนจิน/ปรับ Threads & Hash กด F11 | เปลี่ยนสีกระดานกด F7\n"
        "5. เปลี่ยนภาษา ไทย/English ได้ที่เมนู เครื่องมือ (Extras) -> เปลี่ยนภาษา (Choose Language)\n"
    )
    (dist_dir / "วิธีใช้งาน-อ่านก่อนเล่น.txt").write_text(guide, encoding="utf-8")


def smoke_test_bundle(dist_dir: Path, bundled: bool, has_external_model: bool) -> None:
    app_bin = dist_dir / "MakhosArena"
    if not app_bin.is_file():
        raise SystemExit(f"Missing packaged MakhosArena binary: {app_bin}")

    # 1. Verify executable bit & --help on frozen MakhosArena binary (offscreen Qt safe)
    env = os.environ.copy()
    env["QT_QPA_PLATFORM"] = "offscreen"
    app_help = subprocess.run([str(app_bin), "--help"], env=env, capture_output=True, text=True, check=False)
    if app_help.returncode != 0 or "MakhosArena" not in app_help.stdout:
        raise SystemExit(
            f"Frozen MakhosArena --help failed (rc={app_help.returncode}):\n"
            f"STDOUT: {app_help.stdout}\nSTDERR: {app_help.stderr}"
        )
    print("  [smoke] Frozen MakhosArena --help PASS")

    if not bundled:
        return

    eng_bin = dist_dir / "engines" / "freed-v3.1" / "freed"
    if not eng_bin.is_file():
        raise SystemExit(f"Missing bundled Freed binary: {eng_bin}")

    ver = subprocess.check_output([str(eng_bin), "--version"], text=True).strip()
    print(f"  [smoke] Bundled Freed: {ver}")
    cmd = [str(eng_bin)]
    uci_lines = [
        "uci",
        "setoption name Threads value 2",
        "setoption name Hash value 64",
        "setoption name Rules value project",
        "setoption name OwnBook value false",
    ]
    if not has_external_model:
        uci_lines.append("setoption name NnueFile value <embedded>")
    else:
        cmd.extend(["--nnue-model", str(eng_bin.parent / "model.mknnue")])
    uci_lines.extend(["isready", "position startpos", "go depth 6", "quit"])

    uci_res = subprocess.run(
        cmd,
        input="\n".join(uci_lines) + "\n",
        cwd=str(eng_bin.parent),
        capture_output=True,
        text=True,
        check=False,
    )
    if uci_res.returncode != 0 or "error:" in uci_res.stdout.lower() or "bestmove " not in uci_res.stdout:
        raise SystemExit(f"Bundled Freed UCI smoke failed:\n{uci_res.stdout}\n{uci_res.stderr}")
    if not has_external_model and "nnue loaded <embedded>" not in uci_res.stdout:
        raise SystemExit(f"Expected embedded NNUE load, got:\n{uci_res.stdout}")
    print("  [smoke] Bundled Freed UCI + bestmove PASS")

    sys.path.insert(0, str(REPO_ROOT))
    from makhos_arena.config import EngineConfig

    payload = json.loads((dist_dir / "data" / "engines.json").read_text(encoding="utf-8"))
    cfg = EngineConfig.from_dict(payload["engines"][0])
    resolved_cmd = cfg.resolved_command(dist_dir)
    if Path(resolved_cmd[0]).resolve() != eng_bin.resolve():
        raise SystemExit(f"Resolved bundled engine mismatch: {resolved_cmd[0]} != {eng_bin}")
    print(f"  [smoke] Portable %ArenaPath% resolution PASS -> {resolved_cmd[0]}")


def create_tarball(dist_dir: Path, out_tar: Path) -> str:
    out_tar.parent.mkdir(parents=True, exist_ok=True)
    if out_tar.exists():
        out_tar.unlink()

    def _filter(ti: tarfile.TarInfo) -> tarfile.TarInfo | None:
        base = Path(ti.name).name
        if base.startswith("._") or base == ".DS_Store":
            return None
        return ti

    with tarfile.open(out_tar, "w:gz") as tf:
        tf.add(dist_dir, arcname="MakhosArena", filter=_filter)

    return hashlib.sha256(out_tar.read_bytes()).hexdigest().lower()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--version", default="", help="Expected MakhosArena version (defaults to pyproject.toml)")
    ap.add_argument("--platform", default="", help="Platform tag (e.g. linux-x64, linux-arm64, macos-arm64)")
    ap.add_argument(
        "--bundle-freed-dir",
        type=Path,
        default=None,
        help="Optional directory containing standalone Freed 'freed' binary (omitted for pure MakhosArena builds)",
    )
    ap.add_argument("--output-dir", type=Path, default=REPO_ROOT / "release")
    ap.add_argument("--skip-tests", action="store_true")
    args = ap.parse_args()

    version = verify_version_parity(args.version)
    plat = args.platform.strip() or detect_platform_tag()

    bundled = args.bundle_freed_dir is not None
    freed_src: Path | None = None
    freed_bin: Path | None = None
    if bundled:
        freed_src = args.bundle_freed_dir.resolve()
        freed_bin = freed_src / "freed"
        if not freed_bin.is_file():
            raise SystemExit(f"Missing required Freed Unix binary: {freed_bin}")

    if not args.skip_tests:
        print("[1/5] Running headless pytest suite (QT_QPA_PLATFORM=offscreen)...")
        env = os.environ.copy()
        env["QT_QPA_PLATFORM"] = "offscreen"
        subprocess.run([sys.executable, "-B", "-m", "pytest", "-q"], cwd=str(REPO_ROOT), env=env, check=True)

    with tempfile.TemporaryDirectory(prefix="makhos_arena_stage_") as tmp:
        stage = Path(tmp)
        dist_root = stage / "dist"
        work_root = stage / "work"
        print(f"[2/5] Building MakhosArena via PyInstaller ({plat})...")
        subprocess.run(
            [
                sys.executable,
                "-B",
                "-m",
                "PyInstaller",
                "--noconfirm",
                "--clean",
                "--distpath",
                str(dist_root),
                "--workpath",
                str(work_root),
                str(REPO_ROOT / "makhos_arena.spec"),
            ],
            cwd=str(REPO_ROOT),
            check=True,
        )

        dist_dir = dist_root / "MakhosArena"
        app_bin = dist_dir / "MakhosArena"
        if not app_bin.is_file():
            raise SystemExit(f"Expected PyInstaller binary missing: {app_bin}")
        app_bin.chmod(app_bin.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

        print("[3/5] Copying docs and generating clean portable data/...")
        for doc in ("README.md", "README_TH.md", "LICENSE"):
            src = REPO_ROOT / doc
            if src.is_file():
                shutil.copy2(src, dist_dir / doc)

        has_external = False
        if bundled and freed_src is not None and freed_bin is not None:
            eng_dst = dist_dir / "engines" / "freed-v3.1"
            eng_dst.mkdir(parents=True, exist_ok=True)
            dst_bin = eng_dst / "freed"
            shutil.copy2(freed_bin, dst_bin)
            dst_bin.chmod(dst_bin.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
            freed_lic = freed_src / "LICENSE"
            if freed_lic.is_file():
                shutil.copy2(freed_lic, eng_dst / "LICENSE")
            model_file = freed_src / "model.mknnue"
            has_external = model_file.is_file()
            if has_external:
                shutil.copy2(model_file, eng_dst / "model.mknnue")

        write_portable_configs(dist_dir, version, bundled, has_external)

        print("[4/5] Running packaged binary smoke tests...")
        smoke_test_bundle(dist_dir, bundled, has_external)

        print("[5/5] Archiving portable .tar.gz and writing SHA256SUMS...")
        archive_name = f"MakhosArena-v{version}-{plat}.tar.gz"
        out_tar = args.output_dir.resolve() / archive_name
        tar_sha = create_tarball(dist_dir, out_tar)
        sums_path = args.output_dir.resolve() / f"SHA256SUMS-{plat}.txt"
        sums_path.write_text(f"{tar_sha}  {archive_name}\n", encoding="utf-8", newline="\n")
        print(f"Release ready: {out_tar} ({out_tar.stat().st_size:,} B, SHA256={tar_sha})")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
