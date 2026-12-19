# Threat Model — Bulk Warranty Checker (`0.1.0`)

> **Scope:** Desktop application (`main.py`, `ui/app.py`, `runner/runner.py`, `core/*.py`, `vendors/*.py`), configuration (`config/vendors.json`), PyInstaller `--onedir` bundle (`dist/WarrantyChecker/WarrantyChecker.exe`), and Windows 11 x64 release packages (`BulkWarrantyChecker-0.1.0.msi`, `-Setup.exe`, `-Portable.zip`).
> **Source basis:** Directly inspected repository files and `security/product-facts.md`.

---

## Assets

| Asset | Location / Format | Sensitivity / Value |
|---|---|---|
| **Application binaries & runtime** | `dist/WarrantyChecker/WarrantyChecker.exe`, `_internal/` (Python 3.13, OpenSSL, Playwright `node.exe`, Chromium `chromium-1255`), and installers in `releases/` | High integrity — arbitrary code execution on user workstations (and SYSTEM/Admin context during per-machine install) |
| **Vendor configuration** | `config/vendors.json` (installed under `Program Files\Bulk Warranty Checker\config\` or user override in `%LOCALAPPDATA%\Bulk Warranty Checker\config\vendors.json`) | High integrity — controls target vendor URLs, API endpoints, timeouts, and DOM selectors |
| **User input CSVs** | User-selected `.csv` files (passed via GUI dialog or `sys.argv[1]`) containing hardware serial numbers, optional brand names, and optional Product IDs | Low/Medium confidentiality (hardware inventory metadata), untrusted input |
| **Output reports, checkpoints, logs** | `<input_name>_warranty_results.csv`, `warranty_checkpoint.json`, `warranty_checker.log` (in `%LOCALAPPDATA%\Bulk Warranty Checker\` when installed, or beside `WarrantyChecker.exe` in portable mode) | Medium integrity & local privacy (filesystem paths, serial numbers, lookup errors) |
| **Release signing & CI trust chain** | CI workflow (`.github/workflows/security.yml`), HSM/cloud signing identity (`UNKNOWN`), `SHA256SUMS.txt`, SBOM, and provenance attestation | Critical integrity — protects end-user trust and Authenticode identity |

---

## Trust Boundaries

1. **Local User & Filesystem -> Application Process (`main.py`, `core/csv_io.py`, `core/config_loader.py`):**
   - Untrusted inputs crossing into the Python process: CSV files (`utf-8-sig` / `utf-8` / `cp1252`), CLI argument `sys.argv[1]`, `WARRANTY_CHECKER_DATA_DIR` environment variable (`core/logger.py`), and `config/vendors.json` (including per-user overrides in `%LOCALAPPDATA%\Bulk Warranty Checker\`).
2. **Application Process -> Bundled Playwright Node Driver & Chromium (`runner/runner.py`, `playwright/driver/node.exe`, `chrome.exe`):**
   - Local IPC between Python `playwright.sync_api` and Node.js / Chromium processes running under the current Windows user account.
3. **Bundled Chromium -> Public Vendor Web Portals (Untrusted Internet):**
   - Outbound HTTPS traffic (and in-page `page.evaluate` / `fetch`) to `www.dell.com`, `pcsupport.lenovo.com`, `support.hp.com`, `apn.acer.co.in`, and `checkcoverage.apple.com`, plus third-party cookies, scripts, and CAPTCHA frames served by those portals. No inbound listening ports exist.
4. **Build / CI Pipeline -> End-User Windows Endpoint:**
   - PyPI packages (`requirements.txt`, `requirements-dev.txt`), Playwright Chromium download, PyInstaller/WiX/Inno Setup packaging, Authenticode signing (`UNKNOWN` / TBD), HTTPS distribution (`UNKNOWN` / TBD), and elevated per-machine installation into `C:\Program Files\Bulk Warranty Checker\`.

---

## Threats

| ID | Category | Threat Description | Affected Surface |
|---|---|---|---|
| **T-01** | Tampering / Supply Chain | Compromised PyPI dependency, floating GitHub Action tag, or unverified binary uploaded from a developer machine introduces malicious code into `WarrantyChecker.exe` or installers. | `requirements*.txt`, `.github/workflows/security.yml`, `dist/`, `releases/` |
| **T-02** | Spoofing / Tampering | Unsigned or MITM-substituted `.msi` / `-Setup.exe` / `-Portable.zip` tricks users into executing attacker binaries or triggers SmartScreen blocks. | `releases/*` (`NotSigned` in pre-release) |
| **T-03** | Elevation of Privilege | Weak ACLs on `C:\Program Files\Bulk Warranty Checker\` or DLL search-order hijacking allows a standard user to replace `.dll`/`.exe` or `config\vendors.json` executed by another user or admin repair. | `installer/Package.wxs`, `installer/WarrantyChecker.iss`, `WarrantyChecker.exe` |
| **T-04** | Tampering / Downgrade | Malicious or misconfigured `vendors.json` (or `WARRANTY_CHECKER_DATA_DIR` override) redirects browser navigation or `fetch()` to an untrusted or plaintext `http://` endpoint (`vendors/dell.py` and `vendors/lenovo.py` currently accept `http://` in custom URLs). | `core/config_loader.py`, `vendors/*.py`, `%LOCALAPPDATA%\Bulk Warranty Checker\` |
| **T-05** | Untrusted Content / Browser Exploit | Compromised vendor portal or third-party script served inside Chromium exploits the bundled `chromium-1255` engine or injects malicious strings into parsed warranty fields. | `vendors/*.py`, bundled Chromium |
| **T-06** | Input Injection / CSV Formula Injection | Maliciously crafted CSV input or vendor-returned text containing leading `=`, `+`, `-`, `@` could trigger spreadsheet formula execution if a user opens `<input_name>_warranty_results.csv` in Excel, or malformed CSV/JSON causes crash/DoS. | `core/csv_io.py`, `core/checkpoint.py` |
| **T-07** | Information Disclosure | Build-machine paths (`C:\Users\...`) leaked in compiled PE debug directories, secrets committed to Git, or sensitive local paths/data logged to `warranty_checker.log`. | `_internal/*.exe/*.dll`, repo history, `core/logger.py` |

---

## Mitigations

| Threat | Implemented Controls | Release-Gated Controls (`checks.md`) |
|---|---|---|
| **T-01** (Supply chain) | Runtime & build Python dependencies pinned with exact versions and PyPI SHA-256 hashes in `requirements.txt` and `requirements-dev.txt`; clean build script (`installer/build_all.py`) strips stale logs/checkpoints. | CI-only clean `windows-latest` builds (`CHK-BLD-01`), pinned action SHAs (`CHK-DEP-05`), `osv-scanner` + `pip-audit` (`CHK-DEP-02`), CycloneDX SBOM (`CHK-DEP-03`), Trivy license scan (`CHK-DEP-04`), and SLSA provenance (`CHK-BLD-02`). |
| **T-02** (Binary authenticity) | `SHA256SUMS.txt` generation and verification built into release workflow and verification script. | Hardware/cloud HSM Authenticode SHA-256 signing + RFC 3161 timestamping on every PE and installer (`CHK-SIGN-01..07`), HTTPS-only official distribution (`CHK-DIST-01`), and `docs/security/VERIFY.md` (`CHK-DIST-03`). |
| **T-03** (Privilege & ACLs) | App runs without elevation as a standard user; per-machine installers target `ProgramFiles64Folder` (`C:\Program Files\Bulk Warranty Checker`); `core/logger.py` routes runtime logs/checkpoints/overrides to `%LOCALAPPDATA%\Bulk Warranty Checker\` when `Program Files` is read-only. | Installer ACL audit via `icacls` (`CHK-PKG-04`), clean install/uninstall diff (`CHK-PKG-01..02`), MSI ICE validation (`CHK-PKG-06`), PE hardening ASLR/DEP/CFG + BinSkim (`CHK-BIN-01..04`). |
| **T-04** (Transport / config) | All default URLs in `config/vendors.json` and `core/config_loader.py` use `https://`; numeric timeouts/delays/retries are validated in `_validate_config()`. | `CHK-RUN-02` flags `verify=False` / `ignore_https_errors` / insecure `http://` paths; `CHK-SDEV-06` tracks manual input-validation audit (including tightening `http://` URL override checks in `vendors/dell.py` and `vendors/lenovo.py`). |
| **T-05** (Browser & parsing) | Vendor adapters run with zero GUI imports, extract narrow expected fields (dates via `core/dates.py`, statuses from `core/models.py`), and never use `eval()` on vendor text in Python. | Semgrep SAST (`CHK-SDEV-02`), Defender scan (`CHK-MAL-01`), and periodic updates to bundled Playwright/Chromium tracked via `osv-scanner` and `pip-audit`. |
| **T-06** (CSV / file input) | Serial numbers are normalized and restricted locally to ASCII alphanumeric (`^[A-Z0-9]+$`, length 5–30) before vendor submission (`core/csv_io.py`); checkpoints use `tempfile.mkstemp` + `os.fsync` + `os.replace` (`core/checkpoint.py`). | `CHK-SDEV-06` manual code audit of CSV output escaping and `WARRANTY_CHECKER_DATA_DIR` / `sys.argv[1]` handling. |
| **T-07** (Disclosure) | No credentials, telemetry, or vendor logins exist in the app (`product-facts.md`). | `gitleaks` secret scan on repo history and built payloads (`CHK-SDEV-01`, `CHK-RUN-01`), PE debug-path scan (`CHK-BIN-05`), and log scan for secrets/PII (`CHK-RUN-03`). |
