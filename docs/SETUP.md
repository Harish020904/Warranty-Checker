# Developer Setup Guide

## Prerequisites

- **OS:** Windows 11 (64-bit, Build `22000` or later recommended; MSI/EXE installers require Build `>= 22000`).
- **Python:** Python `3.13` (`3.13.17` verified).
- **Packaging Tools (only needed to rebuild `.msi` / `-Setup.exe`):**
  - WiX Toolset v7 (`C:\Program Files\WiX Toolset v7.0\bin\wix.exe`)
  - Inno Setup 6 (`ISCC.exe`)
  - Python build dependencies in `requirements-dev.txt`

## 1. Install Dependencies (Hash-Pinned)

Runtime dependencies only:

```powershell
python -m pip install --require-hashes -r requirements.txt
```

Full build, test, and PE-analysis toolchain:

```powershell
python -m pip install --require-hashes -r requirements-dev.txt
```

Install Playwright Chromium if not already cached in `%LOCALAPPDATA%\ms-playwright`:

```powershell
python -m playwright install chromium
```

## 2. Run the Application from Source

```powershell
python main.py
# Or pass an initial CSV path:
python main.py tests\my_serials.csv
```

## 3. Run Automated Tests

Run the offline unit + mocked suite (`SKIP_LIVE_VENDOR_TESTS=1`):

```powershell
$env:SKIP_LIVE_VENDOR_TESTS="1"
python -m unittest discover -s tests -v
```

Run live vendor tests (launches headed Playwright Chromium against real portals):

```powershell
Remove-Item Env:SKIP_LIVE_VENDOR_TESTS -ErrorAction SilentlyContinue
python -m unittest tests/test_dell.py -v
```

## 4. Troubleshooting

- **Missing Playwright browser binary:** Run `python -m playwright install chromium` or ensure `PLAYWRIGHT_BROWSERS_PATH` points to an `ms-playwright` folder containing `chromium-*`.
- **WiX v7 `error WIX7015` (OSMF EULA):** Check whether the Open Source Maintenance Fee applies to your organization; `installer/build_all.py` passes `--acceptEula wix7` for CLI execution.
- **PowerShell `2>&1` with `python -m unittest`:** Windows PowerShell 5.1 can treat `stderr` lines from `unittest` as non-terminating error records when piped; run directly without redirection or use `cmd /c "... 2>&1"`.
