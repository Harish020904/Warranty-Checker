# Product Intent — Bulk Warranty Checker

## Problem Statement

Checking hardware warranty start and end dates across mixed enterprise PC fleets (**Dell, Lenovo, HP, Acer, Apple**) typically requires manually pasting dozens or hundreds of serial numbers into five different vendor web portals, solving CAPTCHAs, handling missing Product IDs, and cleaning messy Excel exports. Manual lookups do not scale, and spreadsheet exports often omit the `Brand` column, merge multiple serials in one cell, include corporate name variations, or mix in internal asset tags.

## Target Users

- **IT Administrators & Helpdesk Engineers** auditing device fleets for warranty coverage and refresh cycles.
- **Asset Managers & Procurement Teams** reconciling vendor purchase/installation and expiration dates from CSV inventories.
- **Offline / Regulated Windows Environments** needing a self-contained **Windows 11 (x64)** tool that runs without Python, Node.js, or external paid APIs.

## What Success Looks Like

1. A non-technical operator loads a real fleet CSV (messy headers, blank brands, or multi-serial cells) in `WarrantyChecker.exe` and gets an accurate, Excel-ready UTF-8-with-BOM CSV (`dd-mm-yyyy` dates) resuming smoothly across interruptions.
2. Zero fabricated or guessed warranty dates: every `OK` row reflects dates returned directly by the official vendor page; missing Product IDs (`PRODUCT ID NOT AVAILABLE`), invalid formats (`INVALID SERIAL FORMAT`), skipped CAPTCHAs (`CAPTCHA SKIPPED`), and unregistered devices (`NOT FOUND`) are reported transparently.
3. Shipped releases (`BulkWarrantyChecker-0.1.0.msi`, `BulkWarrantyChecker-0.1.0-Setup.exe`, `BulkWarrantyChecker-0.1.0-Portable.zip`) maintain fail-closed security evidence under `security/` with clean Windows 11 install, repair, and uninstall behavior.

## Explicit Non-Goals

- **No paid APIs or third-party warranty brokers:** All lookups run directly against official public vendor pages in Playwright Chromium.
- **No automated CAPTCHA solving or security bypass:** When a human challenge appears (e.g., Apple Check Coverage), the application brings Chromium to the front and waits for the user to solve or skip it.
- **No invented dates or candidate-product guessing:** Missing vendor start dates remain blank (`start date not shown by vendor`), and ambiguous multi-product HP/Lenovo responses return `PRODUCT ID NOT AVAILABLE`.
- **No telemetry, background services, or auto-updater:** Serial numbers are sent only to the matched vendor's public lookup portal; logs and checkpoints stay strictly local.

## Guiding Principles for Trade-Offs

1. **Accuracy over coverage:** Better to return `PRODUCT ID NOT AVAILABLE` or `MANUAL CHECK NEEDED` than guess a wrong warranty record.
2. **Fail-closed security & evidence:** No check is marked `PASS` without executable proof; release verification must block on Tier 1 failures (`scripts/security-check.ps1 -Tier all`).
3. **Politeness to vendor portals:** One serial at a time per vendor, randomized delays (`3–8` seconds default), capped retries (`2`), and per-vendor circuit breaking (`4` consecutive failures).
4. **UI decoupling:** Lookup, CSV, checkpoint, and vendor adapters (`core/`, `vendors/`, `runner/`) never import Tkinter (`ui/`) so a localhost web UI can reuse `WarrantyRunner` without rewrites.
5. **Standard-user safety:** Installed runs (`C:\Program Files\Bulk Warranty Checker\`) write logs/checkpoints only to `%LOCALAPPDATA%\Bulk Warranty Checker\`; portable folders remain self-contained beside `WarrantyChecker.exe`.
