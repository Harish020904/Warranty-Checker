# Changelog

All notable changes to **Bulk Warranty Checker** are documented in this file using the [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) format, and this project adheres strictly to [Semantic Versioning](https://semver.org/spec/v2.0.0.html) (`MAJOR.MINOR.PATCH`).

## [0.1.0] - 2026-12-19

### Added
- Initial SemVer `0.1.0` (`v0.1.0`) release of Bulk Warranty Checker for **Windows 11 x64 (`Build >= 22000`)**.
- Playwright Chromium (`chromium-1255`) adapter engine supporting **Dell**, **Lenovo**, **HP**, **Acer** (`apn.acer.co.in` primary + legacy fallback), and **Apple** (`checkcoverage.apple.com` interactive CAPTCHA prompt).
- Decoupled `core/`, `vendors/`, `runner/` engine (`WarrantyRunner`), atomic per-serial checkpointing (`warranty_checkpoint.json`), per-vendor serial classifier (`core/serial_classifier.py`), and Tkinter GUI (`ui/app.py`) with `PerMonitorV2` DPI manifest (`installer/WarrantyChecker.manifest`) and DWM rounded-corner polish.
- Clean SemVer Windows 11 deliverables (`BulkWarrantyChecker-0.1.0.msi`, `BulkWarrantyChecker-0.1.0-Setup.exe`, `BulkWarrantyChecker-0.1.0-Portable.zip`) via `installer/build_all.py`.
- Security hardening: `https://`-only vendor URL validation (`RUN-02`), CSV formula-injection neutralization & `50 MB` file cap (`SDEV-06`), Windows safe DLL directory initialization (`SetDefaultDllDirectories`, `BIN-06`), and standard-user `%LOCALAPPDATA%` data isolation (`get_data_dir()`).
- Docs-as-Code suite (`docs/`), fail-closed verification runner (`scripts/security-check.ps1`, `scripts/pe_check.py`), hash-pinned `requirements.txt` / `requirements-dev.txt`, `.gitlab-ci.yml`, and `.github/workflows/security.yml`.
