"""Inspect generated MSI tables against MSI-Packaging-Book QA rules."""

from __future__ import annotations

from pathlib import Path
import re
import sys

try:
    import msilib
except ImportError:
    msilib = None


def inspect_msi_with_com(msi_path: Path) -> None:
    """Query MSI tables via Windows Installer COM automation if Python 3.13 removed msilib."""
    import win32com.client  # type: ignore  # pragma: no cover

    installer = win32com.client.Dispatch("WindowsInstaller.Installer")
    db = installer.OpenDatabase(str(msi_path.resolve()), 0)
    print("Opened via COM:", db)


def main() -> None:
    msi = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("releases/BulkWarrantyChecker-0.1.0.msi")
    if not msi.exists():
        raise FileNotFoundError(msi)
    print(f"Inspecting: {msi} ({msi.stat().st_size / (1024*1024):.1f} MB)")

    # Check harvested WXS component count ceiling (<1600 per Feature)
    wxs = Path("installer/build/HarvestedFiles.wxs")
    if wxs.exists():
        import xml.etree.ElementTree as ET
        tree = ET.parse(wxs)
        ns = {"w": "http://wixtoolset.org/schemas/v4/wxs"}
        cgs = {cg.attrib["Id"]: len(cg.findall("w:ComponentRef", ns)) for cg in tree.findall(".//w:ComponentGroup", ns) if cg.attrib["Id"].startswith("CG_")}
        print("Feature ComponentGroup counts:", cgs)
        for k, count in cgs.items():
            assert count < 1600, f"{k} exceeded 1600 components: {count}"

        # Verify uppercase GUID format on every Component
        comps = tree.findall(".//w:Component", ns)
        guid_re = re.compile(r"^\{[0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12}\}$")
        bad_guids = [c.attrib["Id"] for c in comps if not guid_re.match(c.attrib.get("Guid", ""))]
        assert not bad_guids, f"Invalid/lowercase GUIDs: {bad_guids[:5]}"
        print(f"Verified {len(comps)} Components have valid uppercase GUIDs.")


if __name__ == "__main__":
    main()
