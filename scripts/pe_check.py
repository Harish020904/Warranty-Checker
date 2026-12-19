#!/usr/bin/env python3
"""PE binary hardening and path-leakage checker for Bulk Warranty Checker.

Evaluates checks from checks.md §2.2:
  - CHK-BIN-01: ASLR (DYNAMIC_BASE), DEP (NX_COMPAT), High-Entropy VA (x64)
  - CHK-BIN-02: Control Flow Guard (GUARD_CF) across 1st-party and 3rd-party PEs
  - CHK-BIN-03: No writable + executable (W^X) sections
  - CHK-BIN-05: No personal build-machine path leakage (C:\\Users\\, PDB paths)

Also extracts embedded Windows manifest requestedExecutionLevel for CHK-PKG-07.
"""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass, field
import json
import mmap
from pathlib import Path
import re
import sys
from typing import Any

try:
    import pefile
except ImportError as exc:  # pragma: no cover - runtime dependency check
    print(
        json.dumps(
            {
                "error": f"pefile import failed: {exc}",
                "checks": {},
            },
            indent=2,
        )
    )
    sys.exit(2)


IMAGE_DLLCHARACTERISTICS_HIGH_ENTROPY_VA = 0x0020
IMAGE_DLLCHARACTERISTICS_DYNAMIC_BASE = 0x0040
IMAGE_DLLCHARACTERISTICS_NX_COMPAT = 0x0100
IMAGE_DLLCHARACTERISTICS_GUARD_CF = 0x4000

IMAGE_SCN_MEM_EXECUTE = 0x20000000
IMAGE_SCN_MEM_WRITE = 0x80000000

PE_EXTENSIONS = {".exe", ".dll", ".pyd", ".sys", ".ocx"}

MACHINE_NAMES = {
    0x014C: "x86",
    0x8664: "x64",
    0xAA64: "ARM64",
}

# Match personal Windows build-machine user paths in PDBs and raw strings.
PERSONAL_PDB_RE = re.compile(
    r"(?:^[A-Za-z]:[/\\]Users[/\\]|^/(?:Users|home)/[^/]+/)",
    re.IGNORECASE,
)
EXEC_LEVEL_RE = re.compile(
    r"requestedExecutionLevel[^>]*\blevel\s*=\s*['\"]([^'\"]+)['\"]",
    re.IGNORECASE,
)

# Case-insensitive markers for C:\Users\ and C:/Users/ in ASCII and UTF-16LE.
_WIN_USERS_ASCII_MARKERS = (
    b":\\users\\",
    b":\\Users\\",
    b":\\USERS\\",
    b":/users/",
    b":/Users/",
    b":/USERS/",
)
_WIN_USERS_UTF16_MARKERS = (
    b":\x00\\\x00u\x00s\x00e\x00r\x00s\x00\\\x00",
    b":\x00\\\x00U\x00s\x00e\x00r\x00s\x00\\\x00",
    b":\x00/\x00u\x00s\x00e\x00r\x00s\x00/\x00",
    b":\x00/\x00U\x00s\x00e\x00r\x00s\x00/\x00",
)


@dataclass
class PEFileReport:
    path: str
    relative_path: str
    party: str  # "first_party" or "third_party"
    role: str   # "app_exe", "installer_exe", "bundled_internal", "other"
    arch: str
    is_64bit: bool
    is_managed_il_only: bool
    dll_characteristics: str
    bin_01_pass: bool | None  # None when N/A (pure IL)
    bin_01_missing: list[str] = field(default_factory=list)
    guard_cf: bool = False
    wx_sections: list[str] = field(default_factory=list)
    pdb_paths: list[str] = field(default_factory=list)
    personal_path_leaks: list[str] = field(default_factory=list)
    requested_execution_level: str | None = None
    parse_error: str | None = None


def _extract_manifest_level(pe: pefile.PE) -> str | None:
    """Return requestedExecutionLevel from RT_MANIFEST (type 24) if embedded."""
    rt_manifest = pefile.RESOURCE_TYPE.get("RT_MANIFEST", 24)
    dir_res = getattr(pe, "DIRECTORY_ENTRY_RESOURCE", None)
    if not dir_res:
        return None
    for entry in dir_res.entries:
        if entry.id != rt_manifest or not hasattr(entry, "directory"):
            continue
        for res_id in entry.directory.entries:
            if not hasattr(res_id, "directory"):
                continue
            for lang in res_id.directory.entries:
                data_rva = lang.data.struct.OffsetToData
                size = lang.data.struct.Size
                raw = pe.get_memory_mapped_image()[data_rva : data_rva + size]
                text = raw.decode("utf-8", errors="ignore")
                match = EXEC_LEVEL_RE.search(text)
                if match:
                    return match.group(1)
    return None


def _is_pure_il_managed(pe: pefile.PE) -> bool:
    """Return True if the PE is a pure-IL .NET assembly (COMIMAGE_FLAGS_ILONLY)."""
    com_idx = pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_COM_DESCRIPTOR"]
    if len(pe.OPTIONAL_HEADER.DATA_DIRECTORY) <= com_idx:
        return False
    com_dir = pe.OPTIONAL_HEADER.DATA_DIRECTORY[com_idx]
    if com_dir.VirtualAddress == 0 or com_dir.Size < 16:
        return False
    try:
        offset = pe.get_offset_from_rva(com_dir.VirtualAddress)
        # COR20 header: cb (4), Major (2), Minor (2), MetaData RVA/Size (8), Flags (4 at +16)
        raw_flags = pe.__data__[offset + 16 : offset + 20]
        if len(raw_flags) == 4:
            flags = int.from_bytes(raw_flags, "little")
            return bool(flags & 0x00000001)  # COMIMAGE_FLAGS_ILONLY
    except Exception:
        return False
    return False


def _scan_personal_paths(file_path: Path) -> list[str]:
    """Scan binary file via mmap for personal C:\\Users\\ or C:/Users/ path leaks."""
    hits: set[str] = set()
    size = file_path.stat().st_size
    if size == 0:
        return []
    with file_path.open("rb") as fh:
        with mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ) as mm:
            for marker in _WIN_USERS_ASCII_MARKERS:
                idx = mm.find(marker)
                while idx != -1:
                    if idx >= 1 and chr(mm[idx - 1]).isalpha():
                        end = idx + len(marker)
                        while end < size and end - (idx - 1) < 160:
                            b = mm[end]
                            if b < 0x20 or b > 0x7E or b in b"\"'<>|":
                                break
                            end += 1
                        text = bytes(mm[idx - 1 : end]).decode("ascii", errors="ignore").strip()
                        if len(text) > 10:
                            hits.add(text)
                    if len(hits) >= 20:
                        return sorted(hits)
                    idx = mm.find(marker, idx + len(marker))

            for marker in _WIN_USERS_UTF16_MARKERS:
                idx = mm.find(marker)
                while idx != -1:
                    if idx >= 2 and mm[idx - 1] == 0 and chr(mm[idx - 2]).isalpha():
                        end = idx + len(marker)
                        while end + 1 < size and end - (idx - 2) < 320:
                            lo, hi = mm[end], mm[end + 1]
                            if hi != 0 or lo < 0x20 or lo > 0x7E or lo in b"\"'<>|":
                                break
                            end += 2
                        text = bytes(mm[idx - 2 : end]).decode("utf-16le", errors="ignore").strip()
                        if len(text) > 10:
                            hits.add(text)
                    if len(hits) >= 20:
                        return sorted(hits)
                    idx = mm.find(marker, idx + len(marker))
    return sorted(hits)


def inspect_pe_file(
    file_path: Path,
    repo_root: Path,
    party: str,
    role: str,
) -> PEFileReport:
    """Inspect one PE file for hardening flags, W^X sections, and path leaks."""
    try:
        rel = str(file_path.resolve().relative_to(repo_root.resolve())).replace("\\", "/")
    except ValueError:
        rel = str(file_path)

    pe: pefile.PE | None = None
    try:
        pe = pefile.PE(str(file_path), fast_load=True)
        pe.parse_data_directories(
            directories=[
                pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_DEBUG"],
                pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_RESOURCE"],
            ]
        )

        machine = pe.FILE_HEADER.Machine
        arch = MACHINE_NAMES.get(machine, hex(machine))
        is_64bit = pe.OPTIONAL_HEADER.Magic == 0x20B
        dll_chars = pe.OPTIONAL_HEADER.DllCharacteristics
        il_only = _is_pure_il_managed(pe)

        missing_bin01: list[str] = []
        if il_only:
            bin_01_pass: bool | None = None
        else:
            if not (dll_chars & IMAGE_DLLCHARACTERISTICS_DYNAMIC_BASE):
                missing_bin01.append("DYNAMIC_BASE")
            if not (dll_chars & IMAGE_DLLCHARACTERISTICS_NX_COMPAT):
                missing_bin01.append("NX_COMPAT")
            if is_64bit and not (dll_chars & IMAGE_DLLCHARACTERISTICS_HIGH_ENTROPY_VA):
                missing_bin01.append("HIGH_ENTROPY_VA")
            bin_01_pass = len(missing_bin01) == 0

        guard_cf = True if il_only else bool(dll_chars & IMAGE_DLLCHARACTERISTICS_GUARD_CF)

        wx_sections: list[str] = []
        for sec in pe.sections:
            chars = sec.Characteristics
            if (chars & IMAGE_SCN_MEM_WRITE) and (chars & IMAGE_SCN_MEM_EXECUTE):
                sec_name = sec.Name.rstrip(b"\x00").decode("ascii", errors="replace")
                wx_sections.append(sec_name)

        pdb_paths: list[str] = []
        leaks = set(_scan_personal_paths(file_path))
        for dbg in getattr(pe, "DIRECTORY_ENTRY_DEBUG", []) or []:
            entry = getattr(dbg, "entry", None)
            pdb_raw = getattr(entry, "PdbFileName", None)
            if pdb_raw:
                pdb_str = (
                    pdb_raw.rstrip(b"\x00").decode("utf-8", errors="replace")
                    if isinstance(pdb_raw, (bytes, bytearray))
                    else str(pdb_raw)
                )
                pdb_paths.append(pdb_str)
                if PERSONAL_PDB_RE.search(pdb_str):
                    leaks.add(f"PDB:{pdb_str}")

        manifest_level = _extract_manifest_level(pe)

        return PEFileReport(
            path=str(file_path),
            relative_path=rel,
            party=party,
            role=role,
            arch=arch,
            is_64bit=is_64bit,
            is_managed_il_only=il_only,
            dll_characteristics=f"0x{dll_chars:04x}",
            bin_01_pass=bin_01_pass,
            bin_01_missing=missing_bin01,
            guard_cf=guard_cf,
            wx_sections=wx_sections,
            pdb_paths=pdb_paths,
            personal_path_leaks=sorted(leaks),
            requested_execution_level=manifest_level,
        )
    except Exception as exc:
        return PEFileReport(
            path=str(file_path),
            relative_path=rel,
            party=party,
            role=role,
            arch="unknown",
            is_64bit=False,
            is_managed_il_only=False,
            dll_characteristics="0x0000",
            bin_01_pass=False,
            bin_01_missing=["PARSE_ERROR"],
            guard_cf=False,
            parse_error=str(exc),
        )
    finally:
        if pe is not None:
            pe.close()


def collect_targets(
    repo_root: Path,
    app_dir: Path,
    setup_exes: list[Path],
    extra_pes: list[Path],
) -> tuple[list[tuple[Path, str, str]], list[str]]:
    """Collect (path, party, role) tuples and missing-target errors."""
    targets: list[tuple[Path, str, str]] = []
    seen: set[Path] = set()
    missing: list[str] = []

    app_exe = app_dir / "WarrantyChecker.exe"
    if app_exe.is_file():
        resolved = app_exe.resolve()
        targets.append((resolved, "first_party", "app_exe"))
        seen.add(resolved)
    else:
        missing.append(f"Missing primary executable: {app_exe}")

    internal_dir = app_dir / "_internal"
    if internal_dir.is_dir():
        for p in sorted(internal_dir.rglob("*")):
            if p.is_file() and p.suffix.lower() in PE_EXTENSIONS:
                resolved = p.resolve()
                if resolved not in seen:
                    targets.append((resolved, "third_party", "bundled_internal"))
                    seen.add(resolved)
    else:
        missing.append(f"Missing _internal directory: {internal_dir}")

    # Include any other top-level PE files inside app_dir
    if app_dir.is_dir():
        for p in sorted(app_dir.iterdir()):
            if p.is_file() and p.suffix.lower() in PE_EXTENSIONS:
                resolved = p.resolve()
                if resolved not in seen:
                    targets.append((resolved, "first_party", "other"))
                    seen.add(resolved)

    for setup_exe in setup_exes:
        if setup_exe.is_file():
            resolved = setup_exe.resolve()
            if resolved not in seen:
                targets.append((resolved, "first_party", "installer_exe"))
                seen.add(resolved)
        else:
            missing.append(f"Missing setup executable: {setup_exe}")

    for extra in extra_pes:
        if extra.is_file():
            resolved = extra.resolve()
            if resolved not in seen:
                party = "third_party" if "_internal" in resolved.parts else "first_party"
                targets.append((resolved, party, "extra"))
                seen.add(resolved)
        else:
            missing.append(f"Missing extra PE: {extra}")

    return targets, missing


def build_summary(reports: list[PEFileReport], missing_errors: list[str]) -> dict[str, Any]:
    """Build per-check verdicts and detailed 1st-party vs 3rd-party counts."""
    parse_errors = [r for r in reports if r.parse_error]
    first_party = [r for r in reports if r.party == "first_party"]
    third_party = [r for r in reports if r.party == "third_party"]

    # CHK-BIN-01
    bin01_applicable = [r for r in reports if r.bin_01_pass is not None]
    bin01_fail = [r for r in bin01_applicable if not r.bin_01_pass]
    bin01_status = (
        "FAIL"
        if (missing_errors or parse_errors or not bin01_applicable or bin01_fail)
        else "PASS"
    )

    # CHK-BIN-02 (strictly fail if ANY shipped PE lacks GUARD_CF)
    fp_cf_pass = [r for r in first_party if r.guard_cf and not r.parse_error]
    fp_cf_fail = [r for r in first_party if not r.guard_cf or r.parse_error]
    tp_cf_pass = [r for r in third_party if r.guard_cf and not r.parse_error]
    tp_cf_fail = [r for r in third_party if not r.guard_cf or r.parse_error]
    bin02_fail = fp_cf_fail + tp_cf_fail
    bin02_status = (
        "FAIL"
        if (missing_errors or parse_errors or not reports or bin02_fail)
        else "PASS"
    )

    # CHK-BIN-03 (W^X sections)
    bin03_fail = [r for r in reports if r.wx_sections]
    bin03_status = (
        "FAIL"
        if (missing_errors or parse_errors or not reports or bin03_fail)
        else "PASS"
    )

    # CHK-BIN-05 (personal path leaks)
    bin05_fail = [r for r in reports if r.personal_path_leaks]
    bin05_status = (
        "FAIL"
        if (missing_errors or parse_errors or not reports or bin05_fail)
        else "PASS"
    )

    manifests = {
        r.relative_path: r.requested_execution_level
        for r in first_party
        if r.requested_execution_level is not None
    }

    return {
        "counts": {
            "total_pes": len(reports),
            "first_party_pes": len(first_party),
            "third_party_pes": len(third_party),
            "parse_errors": len(parse_errors),
        },
        "missing_targets": missing_errors,
        "manifests": manifests,
        "checks": {
            "CHK-BIN-01": {
                "status": bin01_status,
                "first_party_pass": sum(1 for r in first_party if r.bin_01_pass is True),
                "first_party_fail": sum(1 for r in first_party if r.bin_01_pass is False),
                "third_party_pass": sum(1 for r in third_party if r.bin_01_pass is True),
                "third_party_fail": sum(1 for r in third_party if r.bin_01_pass is False),
                "failures": [
                    {
                        "path": r.relative_path,
                        "party": r.party,
                        "arch": r.arch,
                        "missing": r.bin_01_missing,
                    }
                    for r in bin01_fail
                ],
            },
            "CHK-BIN-02": {
                "status": bin02_status,
                "first_party_total": len(first_party),
                "first_party_pass": len(fp_cf_pass),
                "first_party_fail": len(fp_cf_fail),
                "third_party_total": len(third_party),
                "third_party_pass": len(tp_cf_pass),
                "third_party_fail": len(tp_cf_fail),
                "failures": [
                    {
                        "path": r.relative_path,
                        "party": r.party,
                        "role": r.role,
                        "arch": r.arch,
                        "dll_characteristics": r.dll_characteristics,
                    }
                    for r in bin02_fail
                ],
            },
            "CHK-BIN-03": {
                "status": bin03_status,
                "failures": [
                    {
                        "path": r.relative_path,
                        "party": r.party,
                        "wx_sections": r.wx_sections,
                    }
                    for r in bin03_fail
                ],
            },
            "CHK-BIN-05": {
                "status": bin05_status,
                "failures": [
                    {
                        "path": r.relative_path,
                        "party": r.party,
                        "leaks": r.personal_path_leaks,
                    }
                    for r in bin05_fail
                ],
            },
        },
        "files": [asdict(r) for r in reports],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify PE binary hardening flags.")
    parser.add_argument("--repo-root", default=".", help="Repository root path.")
    parser.add_argument(
        "--app-dir",
        default="dist/WarrantyChecker",
        help="Packaged application directory containing WarrantyChecker.exe and _internal/.",
    )
    parser.add_argument(
        "--setup-exe",
        action="append",
        default=[],
        help="Setup.exe installer path(s). If omitted, auto-discovers releases/*-Setup.exe if present.",
    )
    parser.add_argument(
        "--extra-pe",
        action="append",
        default=[],
        help="Additional PE path(s) to inspect.",
    )
    parser.add_argument("--output", help="Optional path to write JSON report.")
    args = parser.parse_args(argv)

    repo_root = Path(args.repo_root).resolve()
    app_dir = Path(args.app_dir)
    if not app_dir.is_absolute():
        app_dir = (repo_root / app_dir).resolve()

    setup_exes: list[Path] = []
    if args.setup_exe:
        for item in args.setup_exe:
            p = Path(item)
            setup_exes.append(p if p.is_absolute() else (repo_root / p).resolve())
    else:
        releases_dir = repo_root / "releases"
        if releases_dir.is_dir():
            setup_exes = sorted(releases_dir.glob("*-Setup.exe"))

    extra_pes = [
        Path(item) if Path(item).is_absolute() else (repo_root / item).resolve()
        for item in args.extra_pe
    ]

    targets, missing_errors = collect_targets(repo_root, app_dir, setup_exes, extra_pes)
    reports = [inspect_pe_file(path, repo_root, party, role) for path, party, role in targets]
    summary = build_summary(reports, missing_errors)

    payload = json.dumps(summary, indent=2)
    if args.output:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(payload, encoding="utf-8")

    print(payload)
    # Exit 0 if script ran cleanly; caller inspects per-check PASS/FAIL verdicts.
    # Exit 2 only if a PE file could not be parsed or targets were completely missing.
    if missing_errors or summary["counts"]["parse_errors"] > 0:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
