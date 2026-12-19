# Reference — CLI, Config, CSV Format, and Security Scripts

## 1. Application Entry Point (`main.py`)

```powershell
WarrantyChecker.exe [path_to_csv]
# From Python source:
python main.py [path_to_csv]
```

If `[path_to_csv]` exists on disk, the GUI pre-fills the Input CSV, defaults Output Folder to its parent directory, loads the CSV preview, and focuses **Start Lookup**.

## 2. Environment Variables

| Variable | Consumer | Behavior |
|---|---|---|
| `WARRANTY_CHECKER_DATA_DIR` | `core/logger.py` (`get_data_dir`) | Overrides directory for `warranty_checker.log`, `warranty_checkpoint.json`, and user `config\vendors.json` overrides. |
| `PLAYWRIGHT_BROWSERS_PATH` | `runner/runner.py` (`configure_playwright_browsers_path`) | Uses existing directory when it already contains `chromium-*`; otherwise resolves bundled `_internal\ms-playwright` next to `WarrantyChecker.exe`. |
| `SKIP_LIVE_VENDOR_TESTS` | `tests/test_*.py` | When `"1"`, skips live browser vendor integration tests during `unittest` runs. |

## 3. CSV Input & Output Specification (`core/csv_io.py`, `core/models.py`)

- **Accepted encodings:** `utf-8-sig`, `utf-8`, `cp1252`, `latin-1`.
- **Max input file size:** `50 MB` (`MAX_CSV_SIZE_BYTES = 52428800`).
- **Serial normalization:** Strips spaces, splits comma-separated serial cells into multiple rows, uppercases, and validates `^[A-Z0-9]+$` (length `5–30`). Internal asset tags (e.g., `SC/19-20/064906`) become `INVALID SERIAL FORMAT` locally.
- **Output encoding & columns:** UTF-8 with BOM (`utf-8-sig`), exact headers:
  `Serial Number`, `Brand`, `Warranty Start`, `Warranty End`, `Status`, `Error` (dates in `dd-mm-yyyy`). `Brand` and `Error` values starting with `=`, `+`, `-`, `@`, `\t`, or `\r` are neutralized with a leading `'`.

| Status | Meaning |
|---|---|
| `OK` | Official vendor portal returned real warranty dates (`Error` is blank or `"start date not shown by vendor"`). |
| `PRODUCT ID NOT AVAILABLE` | Vendor requires Product Number / SNID / Machine Type not present in input. |
| `NOT FOUND` | Vendor confirmed serial has no public record or entitlement. |
| `INVALID SERIAL FORMAT` | Rejected locally before contacting vendors. |
| `CAPTCHA SKIPPED` | User clicked **Skip this serial** during a human CAPTCHA pause. |
| `MANUAL CHECK NEEDED` | `UNKNOWN` brand, restricted enterprise/EMC asset, expired date hidden, or vendor circuit-breaker tripped. |
| `ERROR` | Network/HTTP error, invalid non-HTTPS URL config, or timeout after retries (automatically retried on **Resume**). |

## 4. Vendor Configuration Schema (`config/vendors.json`)

Resolved in priority order (`core/config_loader.py`): user override in `get_data_dir()/config/vendors.json` (when `data_dir != app_dir`), then `app_dir/config/vendors.json`, then bundled `_MEIPASS/config/vendors.json`.

- **Global keys:** `min_delay_sec` (`3`), `max_delay_sec` (`8`), `max_retries` (`2`), `consecutive_failure_limit` (`4`), `browser.channel` (`"chromium"`), `browser.headless` (`false`), `timeouts.*`.
- **Per-vendor (`vendors.Dell|Lenovo|HP|Acer|Apple`):** `url` (must start with `https://`), `api_endpoints` (must start with `https://` or `/`), `date_format`, `selectors.*`, and optional delay/retry overrides. Non-`https://` override URLs raise `ValueError` / return `STATUS_ERROR`.

## 5. Build, QA, and Security Scripts

| Script | Purpose | Usage |
|---|---|---|
| `installer/build_all.py` | Build icon, PyInstaller `--onedir`, portable `.zip`, `.msi`, and `-Setup.exe` | `python installer\build_all.py` |
| `installer/verify_qa.py` | Verify harvested `.wxs` `< 1600` components/feature & uppercase GUIDs | `python installer\verify_qa.py` |
| `installer/run_qa.ps1` | Run MSI silent install/repair/runtime/uninstall + EXE silent QA (admin) | `powershell -NoProfile -ExecutionPolicy Bypass -File installer\run_qa.ps1` |
| `scripts/security-check.ps1` | Run all checks from `docs/security/checks.md`, write `security/evidence/<ver>/` | `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\security-check.ps1 -Version "0.1.0" -ArtifactDir "releases" -Tier "all"` |
