"""Reproducible build pipeline for Portable ZIP, Windows MSI (.msi), and Setup (.exe)."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
APP_VERSION = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
WIX_EXE = Path(r"C:\Program Files\WiX Toolset v7.0\bin\wix.exe")
ISCC_EXE = Path(r"C:\Users\Administrator\AppData\Local\Programs\Inno Setup 6\ISCC.exe")


def _run(cmd: list[str], cwd: Path = ROOT) -> None:
    print(">>", " ".join(cmd))
    subprocess.run(cmd, cwd=str(cwd), check=True)


def main() -> None:
    # 1. Generate multi-resolution Windows icon
    _run([sys.executable, "installer/make_icon.py"])

    # 2. Build portable --onedir application
    _run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "warranty_checker.spec"])
    dist_dir = ROOT / "dist" / "WarrantyChecker"
    (dist_dir / "config").mkdir(parents=True, exist_ok=True)
    (dist_dir / "tests").mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROOT / "config" / "vendors.json", dist_dir / "config" / "vendors.json")
    shutil.copy2(ROOT / "tests" / "my_serials.csv", dist_dir / "tests" / "my_serials.csv")
    shutil.copy2(ROOT / "README.md", dist_dir / "README.md")

    # Ensure zero leftover runtime logs or checkpoints ship in clean builds.
    for stale in ("warranty_checker.log", "warranty_checkpoint.json"):
        (dist_dir / stale).unlink(missing_ok=True)

    releases = ROOT / "releases"
    releases.mkdir(parents=True, exist_ok=True)
    for legacy in releases.glob("BulkWarrantyChecker-*"):
        if legacy.is_file():
            legacy.unlink(missing_ok=True)

    # 3. Portable ZIP archive
    portable_zip = releases / f"BulkWarrantyChecker-{APP_VERSION}-Portable.zip"
    portable_zip.unlink(missing_ok=True)
    _run(["tar.exe", "-a", "-cf", str(portable_zip), "-C", str(ROOT / "dist"), "WarrantyChecker"])

    # 4. WiX v7 MSI installer
    _run([sys.executable, "installer/generate_wxs.py"])
    msi_out = releases / f"BulkWarrantyChecker-{APP_VERSION}.msi"
    msi_pdb = ROOT / "installer" / "build" / f"BulkWarrantyChecker-{APP_VERSION}.wixpdb"
    _run([
        str(WIX_EXE),
        "build",
        "--acceptEula",
        "wix7",
        "-arch",
        "x64",
        "-pdb",
        str(msi_pdb),
        "installer/Package.wxs",
        "installer/build/HarvestedFiles.wxs",
        "-o",
        str(msi_out),
    ])

    # 5. Inno Setup EXE installer
    _run([str(ISCC_EXE), "installer/WarrantyChecker.iss"])

    print("\nBuild complete:")
    for item in sorted(releases.glob("*")):
        size_mb = item.stat().st_size / (1024 * 1024)
        print(f"  - {item.name} ({size_mb:.1f} MB)")


if __name__ == "__main__":
    main()
