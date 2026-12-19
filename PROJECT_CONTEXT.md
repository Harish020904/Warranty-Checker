# PROJECT CONTEXT: Bulk Warranty Checker (free warrantycheck.info-style tool)

> Hand this whole file to the build agent. Build in the priority order in section 9. Do not skip the "verify live" rules in section 6.

## 1. Goal

An IT admin has a CSV of device serial numbers (desktops, laptops, monitors) from five brands: **HP, Dell, Acer, Apple, Lenovo**. For each serial, find the **warranty start date and end date** from the vendor's official public warranty-check page, and write results to an output CSV. Free, no pricing model, no paid APIs, no paid CAPTCHA solvers.

## 2. Users and environment

- Primary user: IT administrator in India, Windows only. Others will reuse it later, so keep it simple and self-explanatory.
- **Must run as a portable Windows .exe** with no installation (no Python, Node or Chrome install required on the target PC). Microsoft Edge is preinstalled on Windows and may be used.
- No proxy, no vendor portal accounts (no Dell TechDirect, HP partner, Lenovo/Acer business login). Only public warranty pages.
- Scale: ~210 serials now (HP 57, Dell 67, Acer 27, Apple 1, Lenovo 58). Must handle up to ~500 per run.
- Later (not now): a localhost Python web UI version using the same core logic. Therefore **keep the lookup logic separate from the UI**.

## 3. Input

CSV file. Known columns: `Serial Number` only. Example row: `1 | sn1-for-desktop |` (index plus serial).

**There is NO brand column.** The tool must therefore:
1. Accept an optional `Brand` column if present (values like `ACER`, `HP`, `DELL INDIA PVT. LTD`, `APPLE`, `LENOVO`; normalize case and strip suffixes so `DELL INDIA PVT. LTD` becomes Dell).
2. If absent or blank, **guess the brand from the serial format** (heuristics, section 5) and show the guess in the output `Brand` column so the user can verify.
3. Let the user override a wrong guess (re-run with a corrected Brand column).

Messy serials to handle:
- Dell: normally 7 alphanumeric characters (Service Tag).
- Lenovo: 8 characters such as `PG050BBP`.
- Cells with two serials, e.g. `MP2999DM,SVR006WQV`: split on comma, check each, output one row per serial.
- Values like `SC/19-20/064906` look like **internal asset tags, not vendor serials**. Do not send these to vendors; mark `INVALID SERIAL FORMAT`.
- Trim whitespace, uppercase, remove duplicates (keep one lookup, copy result to duplicate rows).

## 4. Output

CSV (UTF-8 with BOM so Excel opens it correctly). Columns, in this order:

| Column | Notes |
|---|---|
| Serial Number | as given (after split/cleanup) |
| Brand | normalized brand name (detected or supplied) |
| Warranty Start | `dd-mm-yyyy`, blank if vendor does not show it |
| Warranty End | `dd-mm-yyyy` |
| Status | one of the values below |
| Error | short human-readable cause if Status is not `OK` |

Status values: `OK`, `PRODUCT ID NOT AVAILABLE` (vendor demands a product number/ID we don't have), `NOT FOUND`, `INVALID SERIAL FORMAT`, `CAPTCHA SKIPPED`, `MANUAL CHECK NEEDED`, `ERROR`.

Rules:
- If the vendor needs a product ID, do **not** guess it. Status = `PRODUCT ID NOT AVAILABLE`, leave dates blank.
- If only an end date is shown, fill End, leave Start blank, Status `OK`, and note "start date not shown by vendor" in Error.
- Never invent or infer dates.

## 5. Brand detection heuristics (starting point; refine against real data)

Order of checks; if ambiguous, mark Brand as `UNKNOWN` and Status `MANUAL CHECK NEEDED` rather than guessing wrong.
- Dell: exactly 7 alphanumeric characters.
- Lenovo: 8 characters, commonly starting with letters like PF, PG, MP, R9, S1 (verify against the user's real list).
- HP: typically 10 characters, often starting with `CND`, `5CG`, `MXL`, `SGH`, `TRF` (verify).
- Apple: 10 to 12 alphanumeric characters (Apple serials never contain certain letters; verify).
- Acer: long serials (about 20+ characters, often starting with `NX`, `DT`, `UM` or similar).
These are from general knowledge and **must be validated against the user's real data**. When a Brand column is supplied, trust it.

## 6. How lookups work

Core principle: use each vendor's **official public warranty page**, driven by a real browser. The build agent must **inspect each live page at build time** (open it, look at form fields and the network calls it makes) to learn the current flow. Do not rely on remembered URLs or endpoints; they change.

Starting points (verify live, they may have changed):
- Dell: Dell support "check warranty / service tag" page, India site.
- Lenovo: Lenovo PC Support warranty lookup by serial.
- HP: HP "check warranty status" page. HP may ask for a Product Number: if so and none is available, return `PRODUCT ID NOT AVAILABLE`.
- Acer: Acer warranty / support page. May need SNID: same rule as HP.
- Apple: Apple "check coverage" page. CAPTCHA expected. Often shows only an end/coverage date.

Approach:
- Use a **visible (headed) browser** driven by automation, using the **installed Microsoft Edge** (so no browser needs bundling or downloading).
- Where the page itself calls a JSON endpoint that is simple to call from the page context, it is fine to read that response, but only through the real browser session.
- **CAPTCHA handling:** when a CAPTCHA or "verify you are human" appears, pause, bring the browser to the front, show a clear prompt ("Solve the CAPTCHA, then click Continue"), and resume. Provide a "Skip this serial" option which sets `CAPTCHA SKIPPED`. No automatic CAPTCHA solving, no paid services.
- **Politeness:** one request at a time per vendor, random delay of roughly 3 to 8 seconds between lookups, back off and retry (max 2 retries) on errors or rate-limit pages. Stop a vendor after repeated consecutive failures and mark remaining rows `MANUAL CHECK NEEDED`.

## 7. Architecture (keep modular so fixes are cheap)

- `core/`: CSV reading and cleaning, brand detection, date normalization (`dd-mm-yyyy`), result model, output writer.
- `vendors/`: **one adapter per vendor** (dell, lenovo, hp, acer, apple) with the same interface: input serial, output start/end/status/error. When a vendor changes its site, only that adapter changes.
- `ui/`: simple Windows GUI (suggested: Tkinter). Pick CSV, pick output folder, Start/Pause/Stop, per-row progress, live counts of OK/failed, CAPTCHA prompt.
- Suggested stack: Python + Playwright (using Edge channel) + Tkinter, packaged with PyInstaller into a portable .exe. The build agent may choose differently if justified, but must keep the portable-.exe requirement and the vendor-adapter separation.
- **Checkpointing:** save results as it goes (after every serial) to a local progress file next to the .exe, so a crash or closed window can resume without redoing finished serials.
- **Logging:** write a plain-text log file next to the .exe (no serial data sent anywhere except to the vendor's own site). No telemetry.
- Vendor URLs, field selectors and delays live in an editable config file, not hard-coded, so non-developers can tweak after a site change.

## 8. Known hard limits (do not pretend otherwise)

- Some vendors do not expose a start date. Blank start is expected for those.
- Monitors and some older devices may return `NOT FOUND` even though warranty exists.
- Vendor sites will change; adapters will need maintenance. Report this honestly in the README.
- Antivirus may flag an unsigned PyInstaller .exe. Include a README note on how to allow it, and prefer a one-folder build if one-file triggers more warnings.
- Apple has one item; it is acceptable for Apple to be `MANUAL CHECK NEEDED`, but the adapter should still be built.

## 9. Build order (user needs a result tonight)

1. Core: CSV in, cleaning/splitting, brand detection, output CSV with the six columns. Test with fake data.
2. **Dell** adapter (67 items) and **Lenovo** adapter (58 items): biggest, easiest wins.
3. **HP** adapter (57 items), including the `PRODUCT ID NOT AVAILABLE` path.
4. Simple GUI with progress and CAPTCHA pause/continue.
5. **Acer** (27) and **Apple** (1) adapters.
6. Package to portable .exe, test on a clean Windows PC without Python.
7. Write README: how to use, status meanings, what to do when a vendor breaks.

Milestone check: after step 3, roughly 180 of 210 devices are covered. If time runs short, ship at step 4 with steps 5 and 6 as run-from-script, and finish packaging afterwards.

## 10. Later (not tonight)

Localhost Python web app reusing `core/` and `vendors/`; optional extra output column "Active/Expired" computed from today's date; optional Excel output.

## 11. Acceptance criteria

- Given the user's CSV, produces the output CSV with Serial Number, Brand, Warranty Start, Warranty End, Status, Error.
- Dates are `dd-mm-yyyy`.
- Rows that cannot be resolved have a clear Status and Error, never blank silence and never made-up data.
- Can be stopped and resumed without redoing finished serials.
- Runs from a portable .exe on Windows without installing anything.
