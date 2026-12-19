# DECISIONS.md — Architectural & Design Decisions

Do not reverse these decisions casually; each was made to satisfy `PROJECT_CONTEXT.md` constraints or resolve live-site behavior.

## 1. Tech Stack & Packaging
- **Python 3.13 + Playwright Chromium (`headless=False`) + Tkinter + PyInstaller (`--onedir`, `--windowed`):**
  - Switched from system Microsoft Edge (`channel="msedge"`) to **Playwright Chromium** (`PlaywrightChromiumSession`, `channel="chromium"` -> built-in Playwright Chromium without `channel` kwarg), bundling `ms-playwright/chromium-*`, `ffmpeg-*`, and `winldd-*` directly inside `dist/WarrantyChecker/_internal/ms-playwright/` via `warranty_checker.spec` and wiring `configure_playwright_browsers_path()` in `main.py` and `runner/runner.py`.
  - `--onedir` preferred over `--onefile` (Section 8 of `PROJECT_CONTEXT.md`) because unsigned PyInstaller `--onefile` binaries unpack into `%TEMP%` and trigger significantly more Windows Defender / SmartScreen false positives.
  - Lookup logic in `core/`, `vendors/`, and `runner/` MUST remain completely independent of Tkinter (`ui/`) so a localhost web UI (Section 10) can reuse it directly.

## 2. Clean `VendorAdapter` & `CaptchaHandler` Abstraction
- `vendors/base.py` has **zero Playwright or GUI imports** (Playwright `page` is typed as `Any`, and UI interaction goes solely through `captcha_handler(brand, serial, message) -> CaptchaAction`).
- Adapters return `LookupResult` normalized via `build_result()` and `core.models.LookupResult.__post_init__()`:
  - Any non-`OK` status wipes `warranty_start` and `warranty_end` to `""`.
  - Any `OK` result with `warranty_end` but no `warranty_start` automatically sets `Error = "start date not shown by vendor"`.

## 3. Dell In-Page `fetch()` Instead of Clicking `#btnSubmit`
- Live Edge inspection showed clicking Dell's `#btnSubmit` fires `POST /support/assetdiscovery/en-in/validate/asset`, which Akamai (`AkamaiGHost`) rejects with `HTTP 403` when `navigator.webdriver === true`.
- However, Dell's official same-origin endpoints (`/support/contractservices/en-in/af` and `/entitlement/contractservicesapi/v1`) return `HTTP 200` when invoked via `fetch(..., {credentials: "include"})` inside the loaded headed Edge page context.
- **Decision:** Keep the real Edge session open on `dell.com/support/contractservices/en-in/`, dismiss OneTrust cookies, check for CAPTCHAs, and call `/af` -> `/contractservicesapi/v1` via in-page `fetch()` with DOM fallback. Never bypass Edge or make direct `requests`/`urllib` calls outside the browser session.

## 4. Lenovo SPA Hydration Read-Back & Machine-Category Date Span
- Lenovo's Vue SPA sometimes drops characters if typed immediately after initial selector appearance. `LenovoAdapter._fill_and_submit()` verifies `inp.input_value()` after `press_sequentially()` and retries up to 4 times before submitting.
- Lenovo `getIbaseInfo` includes component/battery sub-warranties alongside machine warranties. `LenovoAdapter` prefers `category == "MACHINE"` records across `baseWarranties`, `upgradeWarranties`, `contractWarranties`, and `currentWarranty`, choosing earliest `startDate` and latest `endDate`.

## 5. HP Guardrails (No Candidate PN Guessing & No Anchor-Badge False CAPTCHA)
- When HP cannot uniquely identify a serial (`productSpecs.code == 406` or `state == "MI"`), HP still puts a candidate `altProductNumber` in `warranty.data`; similarly, `204` SN/PN mismatch can still populate `warranty.data`. `HPAdapter` strictly checks `productSpecs.code` BEFORE reading `warranty.data` and returns `PRODUCT ID NOT AVAILABLE` without ever substituting HP's guess.
- HP renders an invisible reCAPTCHA Enterprise anchor iframe (`256x60`) on every page load. `captcha_indicator` intentionally excludes `anchor` and matches only interactive challenge frames (`bframe`, etc.) so normal lookups do not trigger false CAPTCHA pauses.

## 6. CSV Normalization, Per-Vendor Serial Classifier & Deduplication
- **Separately-trained per-vendor serial classifier (`core/serial_classifier.py` -> `core/brand_detect.py`):** Each vendor (`Dell`, `Lenovo`, `HP`, `Acer`, `Apple`) has an independent generative feature model (`VendorSerialModel.train()`) trained on that vendor's length, prefix n-grams (1–3 chars), letter/digit bucket counts, `I`/`O` presence, `CCYWWSSSSS` HP year+week structure (`[3]` digit + `[4:6]` week `00..53`), and sequential dummy rejection (`1234567`). This prevents HP 10-char factory codes like `1N13310617` (1 letter -> previously `UNKNOWN`) and `1N13380D44` (2 letters -> previously misrouted to `Apple`) from being misclassified, while still generalizing cleanly to unseen HP `CCYWWSSSSS` prefixes and keeping true ambiguous strings as `UNKNOWN`.
- Supplied `Brand` column overrides detection after corporate/country suffix normalization (`DELL INDIA PVT. LTD` -> `Dell`, `HEWLETT-PACKARD` -> `HP`).
- Internal asset tags (`SC/19-20/064906`, slashes, hyphens, spaces, `<5` or `>30` chars) fail locally as `INVALID SERIAL FORMAT` before reaching vendors.
- Vendor lookups are deduplicated by `Brand::SERIAL`, stored atomically after every serial in `warranty_checkpoint.json` keyed by normalized input CSV path, and expanded back to duplicate rows in the UTF-8-BOM output CSV.

## 7. Acer & Apple Adapter Decisions
- **Acer (`vendors/acer.py`):** Live inspection (`2026-12-18`) proved `https://apn.acer.co.in/Acer/WarrantyValidation` loads publicly (`HTTP 200`, no login gate, no Akamai block) and posts `Serial_no=<SERIAL>` to `POST /Acer/WarrantyValidationDetails`, returning both `Installation Date` (`Warranty Start`) and `Warranty Expiry Date` (`Warranty End`) in `dd/mm/yyyy` even on `UD30HSI...` units where `www.acer.com` hides dates (`reveal=N`) or resets HTTP/2 streams. `AcerAdapter` uses `apn.acer.co.in/Acer/WarrantyValidation` as default and retains `www.acer.com/in-en/support` support if configured via `vendors.json`.
- **Apple (`vendors/apple.py`):** `checkcoverage.apple.com` always presents a visual image CAPTCHA on anonymous checks (`#captcha-input`). `AppleAdapter` fills `#serial-number-input`, waits up to 8s for `#captcha-input` to render, brings Edge to front, pauses via `captcha_handler`, handles inline bad-CAPTCHA retries, and enforces the start-date-missing rule when only expiration date is exposed.

## 8. Packaging, Install-Safe Paths & MSI/EXE Installer Decisions
- **Install-safe `get_data_dir()` vs `get_app_dir()` (`core/logger.py`, `core/checkpoint.py`, `core/config_loader.py`):** Portable installs in writable folders keep `warranty_checker.log`, `warranty_checkpoint.json`, and `config/vendors.json` beside `WarrantyChecker.exe`; per-machine Program Files installs (`C:\Program Files\Bulk Warranty Checker\`, read-only to standard users) automatically route runtime logs/checkpoints and optional config overrides to `%LOCALAPPDATA%\Bulk Warranty Checker\` so standard users never hit `PermissionError` or UAC prompts.
- **Bundling Playwright + Chromium (`warranty_checker.spec`):** Bundles `playwright/driver` and `ms-playwright/{chromium-*,ffmpeg-*,winldd-*}` inside `_internal/`, embeds multi-resolution `assets/WarrantyChecker.ico` and PE version info (`1.0.0.0`), and uses `--onedir --windowed` to avoid `--onefile` temp-extraction SmartScreen false positives.
- **WiX v7 `.msi` (`installer/Package.wxs`, `installer/generate_wxs.py`):** Follows `Books/MSI-Packaging-Book.pdf` strictly: 1:1 Component-per-File with deterministic uppercase GUIDs (`uuid5`), file `KeyPath="yes"`, 3 Features (`FeatAppCore`=961, `FeatPlaywrightDriver`=120, `FeatChromiumRuntime`=314; strictly `< 1600` components per Feature), advertised Start Menu & Desktop shortcuts, embedded CABs, QA Property table (`ALLUSERS=1`, `ARPNOMODIFY/REMOVE/REPAIR=0`, `REBOOT=ReallySuppress`, `MSIRESTARTMANAGERCONTROL=Disable`), and `VersionNT64 AND VersionNT >= 603` LaunchCondition (supports both Windows 10 and Windows 11 x64 without `msiexec`'s shimmed `WindowsBuild=9600` false failure).
- **Inno Setup 6 `.exe` (`installer/WarrantyChecker.iss`):** Standalone GUI `.exe` installer targeting `MinVersion=10.0.10240`, `ArchitecturesAllowed=x64compatible`, `PrivilegesRequired=admin`, no Readme/URL shortcut clutter.
