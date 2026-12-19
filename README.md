# Bulk Warranty Checker

Windows 11 desktop utility that checks hardware warranty start and end dates in bulk across Dell, Lenovo, HP, Acer, and Apple using Playwright Chromium.

## What It Is

IT teams and asset managers frequently receive hardware serial lists from spreadsheets where the brand column is missing, corporate suffixes vary, multiple serials appear in one cell, or internal asset tags are mixed in. Bulk Warranty Checker cleans and deduplicates those inputs, identifies each vendor from format rules and per-vendor scoring models, queries the official public vendor lookup portals sequentially, pauses for human CAPTCHAs when required, and writes an Excel-ready UTF-8-with-BOM CSV (`dd-mm-yyyy`) without paid APIs or fabricated dates.

## Key Features

- Supports **Dell**, **Lenovo**, **HP**, **Acer**, and **Apple** official public warranty portals.
- Runs independently on **Windows 11 (x64)** with Python 3.13, Playwright, and Chromium bundled (`chromium-1255`).
- Handles blank `Brand` columns, corporate suffix normalization, multi-serial comma splitting, and local invalid-tag filtering.
- Saves progress atomically after every serial so interrupted batches resume cleanly.
- Pauses visibly when a vendor shows a CAPTCHA with **Continue** and **Skip** controls.
- Enforces HTTPS-only vendor endpoints, CSV formula-injection neutralization, and standard-user `%LOCALAPPDATA%` runtime paths.

## How It Works

The Tkinter GUI loads a CSV into decoupled `core/`, `vendors/`, and `runner/` modules, deduplicates lookups by normalized brand and serial, drives a single headed Playwright Chromium session with polite 3–8 second delays, and saves checkpoints and results incrementally.

```mermaid
flowchart LR
    CSV["Input CSV"] --> Core["core/: Clean, Split, Brand Detect, Dedup"]
    Core --> Runner["runner/WarrantyRunner + CheckpointManager"]
    Runner --> Adapters["vendors/: Dell | Lenovo | HP | Acer | Apple"]
    Adapters --> Browser["Playwright Chromium (Visible Session)"]
    Browser -->|Captcha| Modal["GUI Captcha Prompt (Continue / Skip)"]
    Modal --> Browser
    Browser --> Output["UTF-8 BOM Results CSV (dd-mm-yyyy)"]
```

## Tech Stack

- **Application:** Python `3.13.17`, `tkinter` / `ttk`, `playwright==1.65.2`, `greenlet==3.5.6`
- **Packaging:** PyInstaller `6.22.3` (`--onedir --windowed`), WiX Toolset `7.0.1` (`.msi`), Inno Setup `6` (`-Setup.exe`)
- **Target OS:** Windows 11 64-bit (Build `22000` or later, x64)

## Install

Download releases from [GitHub Releases](https://github.com/Harish020904/Warranty-Checker/releases) once published (`v0.1.0` — see [Official Page](https://harish020904.github.io/Warranty-Checker/) and [Verification Guide](docs/security/VERIFY.md)):

- **Windows Installer:** `BulkWarrantyChecker-0.1.0.msi` (silent: `msiexec /i BulkWarrantyChecker-0.1.0.msi /qn`)
- **Setup Wizard:** `BulkWarrantyChecker-0.1.0-Setup.exe` (silent: `BulkWarrantyChecker-0.1.0-Setup.exe /VERYSILENT /SUPPRESSMSGBOXES /NORESTART`)
- **Portable Archive:** `BulkWarrantyChecker-0.1.0-Portable.zip` (extract anywhere writable and launch `WarrantyChecker.exe`)

### Verify Before You Run

1. Right-click the `.msi` or `.exe` -> **Properties** -> **Digital Signatures** and verify `"This digital signature is OK."` and the signer name *(note: local `0.1.0` pre-release builds are currently `NotSigned` / `L0`)*.
2. Check the SHA-256 hash against `SHA256SUMS.txt` using PowerShell:
   ```powershell
   Get-FileHash -Algorithm SHA256 .\BulkWarrantyChecker-0.1.0.msi
   ```
3. See [Verification Guide](docs/security/VERIFY.md) for attestation verification and SmartScreen guidance.

## Quick Start

1. Launch **Bulk Warranty Checker** from the Start Menu (or `WarrantyChecker.exe` in the portable folder).
2. Click **Browse CSV...** and load `tests/my_serials.csv` (or pass a CSV path from CLI: `python main.py tests\my_serials.csv`).
3. Click **Start Lookup** (`Alt+S`), solve any browser CAPTCHA prompt if shown, and inspect `<input>_warranty_results.csv`.

## Security and Trust

Release packages target signed, RFC 3161-timestamped Authenticode binaries with build provenance and CycloneDX SBOMs via CI, enforced fail-closed by `scripts/security-check.ps1`. Current local builds report **Claim Level `L0`** until code signing, CI tags, and external scanners run cleanly in CI. See [SECURITY.md](SECURITY.md), [Threat Model](docs/security/THREAT_MODEL.md), and [Security Report](security/evidence/0.1.0/SECURITY-REPORT.md).

## Project Status and Roadmap

Current version: **`0.1.0`** (SemVer `MAJOR.MINOR.PATCH`, tag `v0.1.0`). Upcoming milestones tracked in [Roadmap](docs/ROADMAP.md):

1. Configure legal publisher identity, CI code signing (HSM/cloud), and GitHub Actions tag releases (`L0 -> L1/L2`).
2. Run clean Windows 11 VM install/uninstall/SmartScreen captures and Windows SDK `msival2` ICE validation.
3. Validate real fleet serials in `tests/my_serials.csv` and optionally expose `WarrantyRunner` via a localhost web UI.

## Documentation Map

- [Product Intent](docs/PRODUCT_INTENT.md) — problem scope, non-goals, and trade-off principles
- [Docs Index](docs/README.md) — complete map of [Architecture](docs/ARCHITECTURE.md), [Setup](docs/SETUP.md), [Reference](docs/REFERENCE.md), [State & Storage](docs/DATABASE_OR_STATE.md), [Deployment](docs/DEPLOYMENT.md), [Runbook](docs/RUNBOOK.md), and [ADR-001](docs/adr/001-initial-stack.md)
- [Security](docs/security/VERIFY.md) — [Requirements](docs/security/requirements.md), [Checks](docs/security/checks.md), and [Threat Model](docs/security/THREAT_MODEL.md)
- [Changelog](CHANGELOG.md) — release history

## Contributing

Contributions must preserve UI decoupling, unit test coverage, and doc/security gates. See [CONTRIBUTING.md](CONTRIBUTING.md) and [Setup Guide](docs/SETUP.md).

## License and Contact

License: `UNKNOWN` (maintainer decision pending; no `LICENSE` file yet). Contact / security reporting: see [SECURITY.md](SECURITY.md).
