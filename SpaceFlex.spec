# -*- mode: python ; coding: utf-8 -*-
import os

from PyInstaller.utils.hooks import collect_all

# Resolved from the spec file, not from the machine it was first generated on, so a
# fresh clone builds anywhere. Run: python -m PyInstaller --noconfirm SpaceFlex.spec
HERE = SPECPATH if "SPECPATH" in globals() else os.getcwd()
SRC = os.path.join(HERE, "spaceflex.py")
ICON = os.path.join(HERE, "spaceflex.ico")
if not os.path.isfile(ICON):
    raise SystemExit(
        f"Missing {ICON} - the exe icon and the in-app window icon both come from "
        "it, so refusing to build without it."
    )

datas = []
binaries = []
hiddenimports = []
for pkg in ("customtkinter", "psutil"):
    pkg_datas, pkg_binaries, pkg_hidden = collect_all(pkg)
    datas += pkg_datas
    binaries += pkg_binaries
    hiddenimports += pkg_hidden
PREVIEW = os.path.join(HERE, "assets", "preview.jpg")
CREDITS = os.path.join(HERE, "assets", "CREDITS.md")
if not os.path.isfile(PREVIEW):
    raise SystemExit(
        f"Missing {PREVIEW} - it is the Display page's bundled real-game preview "
        "image (CC BY 3.0); refusing to build without it."
    )
if not os.path.isfile(CREDITS):
    raise SystemExit(
        f"Missing {CREDITS} - it carries the CC BY 3.0 attribution for the bundled "
        "Display preview image; refusing to build without it."
    )

# bundled so resource_path() finds the window icon and preview inside the onefile archive
datas += [(ICON, "."), (PREVIEW, "assets"), (CREDITS, "assets")]

a = Analysis(
    [SRC],
    pathex=[HERE],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='SpaceFlex',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=ICON,
)
