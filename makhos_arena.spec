# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller specification for MakhosArena standalone Windows GUI executable."""

from pathlib import Path

ROOT = Path(SPECPATH).resolve()
ICON_PATH = ROOT / "assets" / "makhos_arena.ico"

datas = [
    (str(ROOT / "ui"), "ui"),
]

hiddenimports = [
    "makhos_arena",
    "makhos_arena.cli",
    "makhos_arena.desktop",
    "makhos_arena.server",
    "makhos_arena.core",
    "makhos_arena.pdn",
    "makhos_arena.openings",
    "makhos_arena.stats",
    "makhos_arena.analysis",
    "makhos_arena.config",
    "makhos_arena.presets",
    "makhos_arena.engines",
    "makhos_arena.engines.base",
    "makhos_arena.engines.uci",
    "makhos_arena.engines.tci",
    "makhos_arena.engines.adapter_driver",
    "makhos_arena.engines.manager",
    "makhos_arena.tournament",
    "makhos_arena.tournament.store",
    "makhos_arena.tournament.runner",
    "aiohttp",
    "aiohttp.web",
    "multidict",
    "yarl",
    "frozenlist",
    "aiosignal",
    "propcache",
]

excludes = [
    "tkinter",
    "_tkinter",
    "PIL",
    "numpy",
    "scipy",
    "matplotlib",
    "torch",
    "pytest",
    "unittest",
    "pydoc",
    "IPython",
    "jupyter",
]

a = Analysis(
    [str(ROOT / "makhos_arena" / "__main__.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=1,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="MakhosArena",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ICON_PATH) if ICON_PATH.is_file() else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="MakhosArena",
)
