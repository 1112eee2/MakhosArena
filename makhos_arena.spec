# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller specification for MakhosArena native Qt6 Windows GUI executable."""

from pathlib import Path
import sys

from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH).resolve()
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

ICON_PATH = ROOT / "assets" / "makhos_arena.ico"

datas = [
    (str(ROOT / "ui"), "ui"),
]
if ICON_PATH.is_file():
    datas.append((str(ICON_PATH), "assets"))

hiddenimports = sorted(
    set(collect_submodules("makhos_arena"))
    | {
        "PySide6.QtCore",
        "PySide6.QtGui",
        "PySide6.QtWidgets",
        "PySide6.QtSvg",
        "aiohttp",
        "aiohttp.web",
        "multidict",
        "yarl",
        "frozenlist",
        "aiosignal",
        "propcache",
    }
)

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
    # Exclude heavy unused Qt6 modules to keep portable EXE compact & fast
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineQuick",
    "PySide6.QtWebChannel",
    "PySide6.QtQml",
    "PySide6.QtQuick",
    "PySide6.QtQuickWidgets",
    "PySide6.QtQuickControls2",
    "PySide6.QtQuick3D",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DRender",
    "PySide6.Qt3DInput",
    "PySide6.Qt3DLogic",
    "PySide6.Qt3DExtras",
    "PySide6.Qt3DAnimation",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.QtCharts",
    "PySide6.QtDataVisualization",
    "PySide6.QtGraphs",
    "PySide6.QtGraphsWidgets",
    "PySide6.QtDesigner",
    "PySide6.QtHelp",
    "PySide6.QtSql",
    "PySide6.QtNetwork",
    "PySide6.QtPositioning",
    "PySide6.QtLocation",
    "PySide6.QtBluetooth",
    "PySide6.QtNfc",
    "PySide6.QtSensors",
    "PySide6.QtSerialPort",
    "PySide6.QtSerialBus",
    "PySide6.QtTest",
    "PySide6.QtOpenGL",
    "PySide6.QtOpenGLWidgets",
    "PySide6.QtPrintSupport",
    "PySide6.QtStateMachine",
    "PySide6.QtScxml",
    "PySide6.QtSpatialAudio",
    "PySide6.QtTextToSpeech",
    "PySide6.QtHttpServer",
    "PySide6.QtRemoteObjects",
    "PySide6.QtWebSockets",
    "PySide6.QtXml",
    "PySide6.QtUiTools",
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

# Prune avoidable PySide6 bloat while preserving Qt6Core/Gui/Widgets/Svg,
# platforms/qwindows.dll, platforms/qoffscreen.dll, styles/, and imageformats/.
_EXCLUDED_BINARY_NAMES = {
    "opengl32sw.dll",        # ~19.7 MB software OpenGL fallback, unused by 2D QPainter
    "qt6network.dll",        # ~1.7 MB QtNetwork binary (already excluded at Python level)
    "qtnetwork.pyd",
    "qtuiotouchplugin.dll",  # Generic TUIO network plugin (only consumer of Qt6Network.dll)
}


def _keep_binary(entry) -> bool:
    dest = str(entry[0]).replace("\\", "/").lower()
    src = str(entry[1]).replace("\\", "/").lower()
    name = Path(dest).name
    if name in _EXCLUDED_BINARY_NAMES:
        return False
    if name.startswith("qt6network.") or name.startswith("libqt6network."):
        return False
    if "pyside6/translations/" in dest or "pyside6/translations/" in src:
        return False
    return True


def _keep_data(entry) -> bool:
    dest = str(entry[0]).replace("\\", "/").lower()
    src = str(entry[1]).replace("\\", "/").lower()
    # App uses custom makhos_arena/gui/i18n.py; Qt .qm translations (~6.8 MB) are unused.
    if "pyside6/translations/" in dest or "pyside6/translations/" in src:
        return False
    if dest.endswith(".qm"):
        return False
    return True


a.binaries = type(a.binaries)(entry for entry in a.binaries if _keep_binary(entry))
a.datas = type(a.datas)(entry for entry in a.datas if _keep_data(entry))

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
    icon=str(ICON_PATH) if (sys.platform == "win32" and ICON_PATH.is_file()) else None,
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
