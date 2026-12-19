# Architecture — Bulk Warranty Checker

## Repository Folder Map

```text
Warranty_checker/
├── main.py                      # Windows DLL/DPI hardening + GUI entrypoint
├── core/                        # UI-agnostic parsing, brand classifier, dates, checkpoints, logging
├── vendors/                     # Base contract + Dell, Lenovo, HP, Acer, Apple Playwright adapters
├── runner/                      # Batch orchestration + single shared Playwright Chromium session
├── ui/                          # Tkinter desktop window, queue polling, modal CAPTCHA dialog
├── config/vendors.json          # Vendor URLs, selectors, API paths, timeouts, retry/delay defaults
├── assets/WarrantyChecker.ico   # Multi-resolution Windows app/installer icon
├── installer/                   # Windows 11 manifest, PyInstaller version info, WiX .wxs, Inno .iss, QA scripts
├── scripts/                     # Fail-closed security check suite (security-check.ps1, pe_check.py)
├── security/                    # Product facts, config.json, waivers.md, and versioned evidence reports
├── tests/                       # Unit, mocked, and live Chromium adapter tests + my_serials.csv template
├── docs/                        # Docs-as-Code documentation, ADRs, vendor inspections, security guides
└── .github/workflows/           # SHA-pinned CI and release verification workflow (security.yml)
```

## Component Boundaries

1. **`core/` (`models.py`, `csv_io.py`, `brand_detect.py`, `serial_classifier.py`, `dates.py`, `checkpoint.py`, `config_loader.py`, `logger.py`):**
   - Zero GUI or Playwright imports.
   - Validates serial format locally, classifies blank brands via per-vendor trained heuristics, deduplicates `Brand::SERIAL` lookups, enforces `https://` vendor URLs, neutralizes CSV formula prefixes on output strings, and resolves writable data paths cleanly (`get_data_dir()`).
2. **`vendors/` (`base.py`, `dell.py`, `lenovo.py`, `hp.py`, `acer.py`, `apple.py`):**
   - Implements `VendorAdapter.lookup(page, serial, config, product_id, captcha_handler, logger) -> LookupResult`.
   - Never imports Tkinter; signals human CAPTCHAs solely via the `captcha_handler` callback.
3. **`runner/` (`runner.py`):**
   - Owns `PlaywrightChromiumSession` and `WarrantyRunner`.
   - Schedules sequential vendor requests with randomized `min_delay_sec..max_delay_sec` (`3–8s`), retries (`max_retries=2`), per-vendor circuit breaker (`consecutive_failure_limit=4`), stop/pause signals (`RunControl`), and atomic per-serial checkpointing.
   - Exposes `RunProgressEvent` callbacks so either Tkinter (`ui/app.py`) or a future localhost web server can drive runs.
4. **`ui/` (`app.py`):**
   - Thin desktop layer with background worker threading, thread-safe `queue.Queue` UI updates, Windows 11 Per-Monitor V2 DPI + DWM corner polish, and topmost `_CaptchaModal`.

## System Architecture Diagram

```mermaid
flowchart TB
    Main["main.py (DLL + Win11 DPI Init)"] --> UI["ui/app.py (Tkinter GUI)"]
    UI -->|CSV path + RunControl| Runner["runner/runner.py (WarrantyRunner)"]
    UI <-->|Queue events / CaptchaAction| Runner
    Runner --> Core["core/* (CSV, Brand Detect, Dates, Config, Checkpoint)"]
    Runner --> Session["PlaywrightChromiumSession (Chromium 1255)"]
    Runner --> Adapters["vendors/* (Dell, Lenovo, HP, Acer, Apple)"]
    Adapters --> Session
    Session -->|HTTPS| Portals["Official Public Vendor Portals"]
    Core --> Storage["Results CSV, checkpoint.json, log"]
```

## Lookup Request Lifecycle

```mermaid
sequenceDiagram
    participant User
    participant UI as ui/app.py
    participant Runner as WarrantyRunner
    participant CP as CheckpointManager
    participant Adapter as VendorAdapter
    participant Chrome as Playwright Chromium

    User->>UI: Select CSV and click Start Lookup
    UI->>Runner: Start worker thread
    Runner->>CP: Load completed records for CSV
    loop Each unique Brand::SERIAL not completed
        Runner->>Adapter: lookup(page, serial, config, product_id, captcha_handler)
        Adapter->>Chrome: Navigate / in-page fetch (HTTPS)
        alt CAPTCHA detected
            Adapter->>UI: Invoke captcha_handler (blocking queue dialog)
            UI->>User: Show Continue / Skip modal + bring Chromium forward
            User-->>Adapter: CaptchaAction.CONTINUE or SKIP
        end
        Adapter-->>Runner: Normalized LookupResult
        Runner->>CP: Atomic save (mkstemp + os.replace)
        Runner->>UI: Emit RunProgressEvent
    end
    Runner->>UI: Write UTF-8-BOM results CSV + emit RunSummary
```
