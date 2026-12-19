# HANDOFF.md — Bulk Warranty Checker

> Written for an incoming engineer/model with zero prior context. Read [PROJECT_CONTEXT.md](PROJECT_CONTEXT.md), [PROGRESS.md](PROGRESS.md), and [DECISIONS.md](DECISIONS.md) alongside this file.

## 1. Current Goal
Build complete for Steps 1–7 plus portable ZIP, Windows `.msi` (WiX v7), and Windows `.exe` Setup (Inno Setup 6) packaging strictly following `Books/MSI-Packaging-Book.pdf`! All 5 vendor adapters (Dell, Lenovo, HP, Acer, Apple), UI-agnostic `WarrantyRunner`, Tkinter desktop GUI, portable `dist/WarrantyChecker/WarrantyChecker.exe`, `releases/BulkWarrantyChecker-1.0.0-Win10_Win11-x64-Portable.zip`, `releases/BulkWarrantyChecker-1.0.0-Win10_Win11-x64.msi`, and `releases/BulkWarrantyChecker-1.0.0-Win10_Win11-x64-Setup.exe` are built and verified. Next user action: distribute/install via Portable ZIP, `.msi`, or `-Setup.exe`, or add fleet serials to `tests/my_serials.csv`.

## 2. Exact Current State

### What Is Done
- **Core (`core/`):** `models.py`, `dates.py`, `brand_detect.py`, `serial_classifier.py` (separately-trained per-vendor generative feature models + structural gates), `csv_io.py`, `checkpoint.py`, `logger.py`, `config_loader.py` are implemented and verified.
- **Adapter Contract & Registry (`vendors/`):**
  - `vendors/base.py`: `VendorAdapter`, `CaptchaHandler` (`Callable[[brand, serial, message], CaptchaAction]`). Zero GUI/Playwright imports.
  - `vendors/__init__.py`: `ADAPTER_REGISTRY` registers all 5 brands: `"Dell"`, `"Lenovo"`, `"HP"`, `"Acer"`, `"Apple"`. Exposes `list_registered_brands()`, `has_adapter()`, `get_adapter()`.
- **Config (`config/vendors.json`):** Contains live-verified URLs, selectors, `date_format`, and `api_endpoints` for all 5 vendors (**Dell**, **Lenovo**, **HP**, **Acer**, **Apple**). Copied alongside the executable at `dist/WarrantyChecker/config/vendors.json`.
- **Implemented Adapters:**
  - `vendors/dell.py` + `tests/test_dell.py` + `docs/dell_live_inspection.md`
  - `vendors/lenovo.py` + `tests/test_lenovo.py` + `docs/lenovo_live_inspection.md`
  - `vendors/hp.py` + `tests/test_hp.py` + `docs/hp_live_inspection.md`
  - `vendors/acer.py` + `tests/test_acer.py` + `docs/acer_live_inspection.md`
  - `vendors/apple.py` + `tests/test_apple.py` + `docs/apple_live_inspection.md`
- **Implemented Runner, GUI & Portable `.exe`:**
  - `runner/runner.py`, `runner/__init__.py`: `WarrantyRunner`, `RunControl`, `PlaywrightChromiumSession` (backwards-compatible alias `PlaywrightEdgeSession`), `configure_playwright_browsers_path()` (zero Tkinter imports). Launches Playwright's built-in Chromium (`channel: "chromium"` -> omits Playwright `channel` kwarg).
  - `ui/app.py`, `ui/__init__.py`, `main.py`: Tkinter GUI with CSV/output folder pickers, checkpoint resume + clear, Start (`Alt+S`), Pause/Resume, Stop, live counters, per-row progress table, thread-safe topmost `_CaptchaModal` (`Continue`/`Skip`). Supports passing CSV via CLI / drag-and-drop and calls `configure_playwright_browsers_path()` on startup.
  - `warranty_checker.spec`: PyInstaller `--onedir --windowed` spec bundling `playwright/driver` + `%LOCALAPPDATA%\ms-playwright` Chromium (`chromium-*`, `ffmpeg-*`, `winldd-*`) -> `dist/WarrantyChecker/WarrantyChecker.exe` (completely self-contained without Edge or Python).
  - `README.md` (and `dist/WarrantyChecker/README.md`) covering usage, statuses, maintenance edits, known limits, and SmartScreen/AV allowlisting.
- **Test Template:** `tests/my_serials.csv` (and `dist/WarrantyChecker/sample_my_serials.csv`) has 10 placeholder rows waiting for real user serials.

### What Is Half-Done / In Progress / Needs Attention
- **Real Fleet Serials Untested:** Only publicly shown sample serials, invalid/malformed tokens, and non-existent serials have been tested live. Real user fleet serials (including a valid Acer serial and a user-solved Apple CAPTCHA result) await user CSV input.
- **No Git Repo:** Workspace is not a git repository; maintain dated folder backups (`Warranty_checker_backup_YYYYMMDD_HHMM`) at milestones.

### Exact Next 3 Steps
1. Have the user populate `tests/my_serials.csv` (or select their real CSV in `dist/WarrantyChecker/WarrantyChecker.exe`).
2. Run a full batch (solving Apple CAPTCHA interactively in Edge when prompted) and verify `Brand` guesses + any `PRODUCT ID NOT AVAILABLE` / `NOT FOUND` rows.
3. Refine `ACER_PREFIXES` / `LENOVO_PREFIXES` / `HP_PREFIXES_3` in `core/brand_detect.py` if any real-fleet serial prefixes caused `UNKNOWN`.

## 3. Environment, How to Run & Test
- **OS & Runtime:** Windows, `Python 3.13.17`, `playwright 1.65.2`, Microsoft Edge at `C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe`. `pyinstaller` not installed yet. `pytest` is not installed — use `python -m unittest`.
- **Offline tests (fast, mocked + core):**
  ```powershell
  cmd /c "set SKIP_LIVE_VENDOR_TESTS=1 && python -m unittest tests/test_core.py tests/test_dell.py tests/test_lenovo.py tests/test_hp.py -v"
  ```
- **Live Edge tests per vendor:**
  ```powershell
  cmd /c "python -m unittest tests/test_dell.py -v"
  cmd /c "python -m unittest tests/test_lenovo.py -v"
  cmd /c "python -m unittest tests/test_hp.py -v"
  ```

## 4. Known Bugs / Gotchas
- **HP 504 outages:** `support.hp.com/in-en/check-warranty` returned `HTTP 504 Gateway Time-out` during 2026-12-17 live checks; also earlier in that session `HU265BM18V` resolved to `OK` instead of `406`. Verify HP live payloads when HP gateway is healthy.
- **PowerShell `2>&1` quirk:** PowerShell 5.1 wraps `stderr` output from `python -m unittest` into `NativeCommandError` exit code 1 when piped/redirected directly. Use `cmd /c "... 2>&1"` when running commands cleanly.
- **Dell `0000000` dummy tag is mutable:** `0000000` is a real registered asset on Dell whose backend warranty dates changed between 2026-11-28 (`30-10-2023`..`31-10-2028`) and 2026-12-17 (`12-02-2025`..`13-02-2028`). `test_dell.py` now validates status=`OK` and `dd-mm-yyyy` regex rather than hardcoded dates for `0000000`; `ZZZZZZZ` still checks `08-01-2026`..`08-01-2076`.

## 5. Live-Observed Vendor Page Details

### Dell (`vendors/dell.py`, `docs/dell_live_inspection.md`)
- **URL:** `https://www.dell.com/support/contractservices/en-in/` (shared `www.dell.com` origin with `support/home/en-in`).
- **DOM:** Cookie banner `#onetrust-accept-btn-handler`. Input `#homemfe-dropdown-input`, button `#btnSubmit`. Zero Shadow DOM / lookup iframes.
- **Anti-bot & Why We Use In-Page `fetch()`:** Clicking `#btnSubmit` triggers `POST /support/assetdiscovery/en-in/validate/asset`, which Akamai (`AkamaiGHost`) blocks with `HTTP 403` when `navigator.webdriver === true`. Instead, once the Edge session loads `contractservices/en-in/`, `DellAdapter` executes in-page `fetch(..., {credentials: "include"})`:
  1. `POST /support/contractservices/en-in/af` with `{"identifier": "<SERIAL>"}` -> `{"af": <int>, "ea": "<encrypted_id>"}` (`0` = `servicetag`, `1` = `serialnumber` EMC, `2` = `mcc`, `3` = `mvs`, `-1` = invalid). Fallback: `GET /support/components/detectproduct/encvalue/<SERIAL>?appname=warranty`.
  2. `POST /support/contractservices/en-in/entitlement/contractservicesapi/v1` with `{"assetFormat": ..., "assetId": "<ea>", "appName": "home"}` -> JSON with `warrantyResponseCode` (`"200"` or `"204"`), `onSupport`, `isIssueWithAsset`, `warrantyStartDate`, `warrantyEndDate` (`"%B %d, %Y"` e.g. `"January 8, 2026"`).
- **Special cases:**
  - `af == 1` (`serialnumber`, EMC restricted): maps to `MANUAL CHECK NEEDED` unless dates returned.
  - `ABCD123` (valid dock without support entitlement): `warrantyResponseCode: "200"`, `onSupport: false`, `isIssueWithAsset: true`, null dates -> `NOT FOUND` (`"Your Support Service details are unavailable"`).
  - `NONEX99`: `af: -1`, `warrantyResponseCode: "204"` -> `NOT FOUND`.
  - DOM fallback reads `#warrantystatusenddatetext, #warrantystatustextdate`.

### Lenovo (`vendors/lenovo.py`, `docs/lenovo_live_inspection.md`)
- **URL:** `https://pcsupport.lenovo.com/in/en/warranty-lookup` (`#/`).
- **Playwright Chromium In-Page API Flow (Primary):** Navigating Chromium directly to `/in/en/products/.../<serial>/warranty` receives `HTTP 403 Access Denied` on Lenovo's CDN. However, once `pcsupport.lenovo.com/in/en/warranty-lookup` loads (`200 OK`), `_try_in_page_api_lookup()` calls the official same-origin endpoints via `fetch(..., {credentials: "include"})`:
  1. `GET /in/en/api/v4/mse/getproducts?productId=<SERIAL>` (`[]` -> `NOT FOUND`, `len > 1` -> `PRODUCT ID NOT AVAILABLE`).
  2. `IsSupported == false` -> `GET /in/en/api/v4/warranty/getwarrantyandrepair?productid=<SERIAL>.ibase`.
  3. Supported -> `POST /in/en/api/v4/upsell/redport/getIbaseInfo` (`{"serialNumber": ..., "machineType": ..., "country": "in", "language": "en"}`).
- **UI/DOM Fallback:** `_fill_and_submit()` handles floating wrapper clicks, Vue hydration read-back retries, `window.ds_warranties`, and expanded `.warranty-sheet__cell` accordion DOM fallbacks (also covered by unit tests).
- **CAPTCHA:** Pauses on challenge/403/429; resets deadline and re-submits if needed after `CaptchaAction.CONTINUE`.

### HP (`vendors/hp.py`, `docs/hp_live_inspection.md`)
- **URL:** `https://support.hp.com/in-en/check-warranty`.
- **DOM Quirks:**
  - Cookie banner `#onetrust-accept-btn-handler`.
  - Serial input `#inputtextpfinder` (`maxlength="18"`, client regex `^[A-Za-z0-9.-]{5,18}$`).
  - Dynamic Submit ID: `#FindMyProduct` turns into `#FindMyProductNumber` when PN is requested — always target `button.submitBtn, #FindMyProduct, #FindMyProductNumber`.
  - Product Number input ID contains a literal space (`"product-number inputtextPN"`) — target `input[formcontrolname='productNumber']`.
  - **CRITICAL CAPTCHA FALSE-POSITIVE TRAP:** HP loads invisible reCAPTCHA Enterprise with an always-visible `256x60` badge iframe (`iframe[src*="recaptcha/enterprise/anchor"]`). NEVER match `anchor`; only match interactive challenge frames (`bframe`, `title*='recaptcha challenge'`, `hcaptcha`, `turnstile`, etc.).
- **Network Flow:**
  1. `GET /wcc-services/searchresult/in-en?q=<SERIAL>&...` -> `verifyResponse.code` (`200`, `406`, `204`, `500`).
  2. `POST /wcc-services/profile/devices/warranty/specs?...` (page supplies `captchaToken` via `grecaptcha.enterprise.execute()`):
     - **CRITICAL TRAP (`406`):** `productSpecs.code == 406` ("Multiple products, need PN") or `warranty.data.state == "MI"` STILL includes a candidate `altProductNumber` in `warranty.data` — NEVER trust it! Always return `PRODUCT ID NOT AVAILABLE`.
     - **CRITICAL TRAP (`204`):** Mismatch (`204`) can still populate `warranty.data` with wrong-product dates — require `productSpecs.code == 200` before reading dates.
     - `w_state == "UN"` / `statusCode == 4` -> `NOT FOUND`. `w_state == "LR"` / `24,25` -> `MANUAL CHECK NEEDED`.
     - Valid `200`: read `warrantyStartDate` / `warrantyEndDate` + `entitlements[]` / `hardwareCarePackEndDate`.

### Acer (`vendors/acer.py`, `docs/acer_live_inspection.md`)
- **Primary URL (`2026-12-18` verified live):** `https://apn.acer.co.in/Acer/WarrantyValidation` (`HTTP 200`, no login wall, no CAPTCHA, no Akamai HTTP/2 block). Note: `https://apn.acer.co.in/` redirects to a partner login form, and `https://apn.acer.co.in/Rpt/EC_CustomerView.aspx` returns `404`, whereas `/Acer/WarrantyValidation` is open publicly.
- **Primary Flow:** Once `/Acer/WarrantyValidation` loads (page session reused across lookups), call `POST /Acer/WarrantyValidationDetails` (`application/x-www-form-urlencoded`, body `Serial_no=<SERIAL>`, avoiding the page's leftover `debugger;` statements and `#pageloader` overlay):
  - Valid serial returns an HTML table inside `#cbd` with `Product Serial Number`, `Product Model`, `Installation Date` (`dd/mm/yyyy` -> `Warranty Start`), and `Warranty Expiry Date` (`dd/mm/yyyy` -> `Warranty End`). Verified live on all 24 `UD30HSI...` serials (`100% OK`).
  - Invalid/unmatched serial returns JSON string `"Incorrect Serial Number."` (`"Incorrect Serial Number or Easy Care number"`) -> `NOT FOUND`.
- **Legacy Fallback (`www.acer.com/in-en/support`):** Preserved when `url` is overridden to `www.acer.com/...` (`GET /in-en/api/support/find/{type}/{serial}` + `POST /in-en/microService/queryWarranty` via `Promise.all`, with Akamai `ERR_HTTP2_PROTOCOL_ERROR` handling).

### Apple (`vendors/apple.py`, `docs/apple_live_inspection.md`)
- **URL:** `https://checkcoverage.apple.com/` -> `/?locale=en_IN`
- **Flow:** Always displays an image CAPTCHA (`#captcha-input`, `img.captcha-image.form-captcha-image`, `button.sign-in-button[type='submit']`). Adapter fills `#serial-number-input`, waits for `#captcha-input`, calls `page.bring_to_front()` and `captcha_handler`, and submits/awaits `/api/v1/captchaValidate` + `/coverage` or `/error`. Handles inline bad-CAPTCHA retry cleanly. End date only -> `OK` with `"start date not shown by vendor"`.

## 6. Model Selection Guidance
- **Use a stronger model (Pro / XHigh / High Thinking):** Live browser inspection for Acer and Apple (unpredictable DOM/network flows), building `vendors/acer.py` and `vendors/apple.py`, diagnosing tricky PyInstaller + Playwright Edge bundling issues, and building `runner/` + `ui/` thread/Playwright sync event handling cleanly.
- **Use a lighter/cheaper model (Flash):** Writing/updating `README.md`, updating `PROGRESS.md`/`HANDOFF.md` checklists, running unittest commands, formatting test fixtures.
