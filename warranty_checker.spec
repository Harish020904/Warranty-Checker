# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for portable Windows --onedir build of Bulk Warranty Checker (Chromium)."""

import os
from pathlib import Path
import playwright

pw_driver_dir = Path(playwright.__file__).resolve().parent / "driver"

extra_datas = [
    ("config/vendors.json", "config"),
    ("assets/WarrantyChecker.ico", "assets"),
    (str(pw_driver_dir), "playwright/driver"),
]

# Bundle Playwright Chromium (and helper binaries) so the portable .exe runs without Edge or internet installs.
browsers_root = Path(
    os.environ.get("PLAYWRIGHT_BROWSERS_PATH") or (Path.home() / "AppData" / "Local" / "ms-playwright")
)
if browsers_root.exists():
    for pattern in ("chromium-*", "ffmpeg-*", "winldd-*"):
        for browser_dir in sorted(browsers_root.glob(pattern)):
            if browser_dir.is_dir():
                extra_datas.append((str(browser_dir), f"ms-playwright/{browser_dir.name}"))

a = Analysis(
    ["main.py"],
    pathex=["."],
    binaries=[],
    datas=extra_datas,
    hiddenimports=[
        "vendors.dell",
        "vendors.lenovo",
        "vendors.hp",
        "vendors.acer",
        "vendors.apple",
        "playwright.sync_api",
        "tkinter",
        "tkinter.ttk",
        "tkinter.filedialog",
        "tkinter.messagebox",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytest", "IPython", "matplotlib", "numpy", "pandas"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="WarrantyChecker",
    icon="assets/WarrantyChecker.ico",
    version="installer/version_info.txt",
    manifest="installer/WarrantyChecker.manifest",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="WarrantyChecker",
)
