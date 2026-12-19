# Deployment & Release Pipeline

## 1. Local Windows 11 Build Pipeline (`installer/build_all.py`)

All packages target **Windows 11 x64 (`Build >= 22000`)** and produce:

| Output | Technology | Purpose |
|---|---|---|
| `dist/WarrantyChecker/` | PyInstaller `6.22.3` (`--onedir --windowed`) | Unpacked standalone directory bundling Python 3.13, Playwright Node driver, `chromium-1255`, `WarrantyChecker.ico`, and Windows 11 `PerMonitorV2` manifest (`installer/WarrantyChecker.manifest`). |
| `releases/BulkWarrantyChecker-0.1.0-Portable.zip` | `tar.exe -a -cf` | Portable zero-install archive. |
| `releases/BulkWarrantyChecker-0.1.0.msi` | WiX Toolset `7.0.1` (`installer/Package.wxs` + `generate_wxs.py`) | Enterprise MSI (`ALLUSERS=1`, `ProgramFiles64Folder`, 1,395 Components across 3 Features `< 1600`, embedded CABs, advertised shortcuts, `MajorUpgrade`, `WIN_BUILD_NUM >= 22000`). |
| `releases/BulkWarrantyChecker-0.1.0-Setup.exe` | Inno Setup `6` (`installer/WarrantyChecker.iss`) | Standalone Setup wizard (`MinVersion=10.0.22000`, `PrivilegesRequired=admin`, silent switch `/VERYSILENT /SUPPRESSMSGBOXES /NORESTART`). |

Versioning follows strict **Semantic Versioning (`MAJOR.MINOR.PATCH`)** stored in `VERSION` and `core/__init__.py` (`0.1.0`), tagged as `vMAJOR.MINOR.PATCH` (e.g. `v0.1.0`).

Build and verify locally (requires elevated PowerShell for `run_qa.ps1` Program Files install test):

```powershell
python installer\build_all.py
powershell -NoProfile -ExecutionPolicy Bypass -File installer\run_qa.ps1
```

## 2. CI/CD & Signing Pipelines (`.gitlab-ci.yml` and `.github/workflows/security.yml`)

GitLab CI (`.gitlab-ci.yml`, plus optional GitHub mirror `.github/workflows/security.yml`) enforces tag-gated (`v*`) SemVer releases:

1. **PR & Push Jobs (`tests`, `secrets-and-sast`, `dependency-and-sbom`, `build-and-verify`):**
   - Runs unit tests (`SKIP_LIVE_VENDOR_TESTS=1`), `gitleaks`, `semgrep`, `pip install --require-hashes`, `pip-audit`, `osv-scanner`, `syft` CycloneDX SBOM, `trivy` license scan, Windows build, `BinSkim`, and `scripts/security-check.ps1`.
2. **Tag-Only Release Job (`sign-and-release` on `refs/tags/v*`):**
   - Depends on all 4 upstream jobs (`needs:`) and requires GitHub protected environment `release`.
   - Placeholder step awaits cloud/HSM signing integration (Azure Trusted Signing / DigiCert KeyLocker / AWS KMS + RFC 3161 timestamping); **zero `.pfx`/private keys live in the repo or CI files**.
   - Signs inner PEs before repackaging MSI/Setup (`SIGN-06`), generates `SHA256SUMS.txt`, runs strict fail-closed `scripts/security-check.ps1 -Tier all`, and attaches SLSA provenance via `actions/attest-build-provenance`.
