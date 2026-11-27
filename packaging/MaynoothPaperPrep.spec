# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for MaynoothPaperPrep (Windows and macOS).

Build from the repository root:

    uv run --group build pyinstaller packaging/MaynoothPaperPrep.spec
"""

import sys
import tomllib
from pathlib import Path

APP_NAME = "MaynoothPaperPrep"

# SPECPATH is injected by PyInstaller and points at the packaging/ directory.
ROOT = Path(SPECPATH).parent
ASSETS = ROOT / "assets"

with open(ROOT / "pyproject.toml", "rb") as handle:
    VERSION = tomllib.load(handle)["project"]["version"]

# Destinations mirror the repository layout: ui/windows.py finds the module
# catalogue relative to its own location (<bundle root>/util/modules.json).
datas = [
    (str(ROOT / "util" / "modules.json"), "util"),
    (str(ASSETS / "icon.png"), "assets"),
]

# PyInstaller's own hooks (plus pyinstaller-hooks-contrib) collect PySide6,
# keyring backends, cloudscraper's data files and markdown extensions, so no
# manual hidden imports are needed.
a = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=APP_NAME,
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
    icon=str(ASSETS / ("icon.icns" if sys.platform == "darwin" else "icon.ico")),
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name=APP_NAME,
)

if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name=f"{APP_NAME}.app",
        icon=str(ASSETS / "icon.icns"),
        bundle_identifier="io.github.maynoothpaperprep",
        version=VERSION,
        info_plist={
            "CFBundleName": APP_NAME,
            "CFBundleDisplayName": APP_NAME,
            "NSHighResolutionCapable": True,
        },
    )
