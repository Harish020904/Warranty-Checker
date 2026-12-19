# Operations Runbook

## 1. Where Logs Live

- **Portable runs (writable folder):** `warranty_checker.log` beside `WarrantyChecker.exe`.
- **Installed runs (`C:\Program Files\Bulk Warranty Checker\`):** `%LOCALAPPDATA%\Bulk Warranty Checker\warranty_checker.log`.
- **MSI / Setup QA logs (dev host):** `installer\qa_logs\` (git-ignored).

## 2. Resuming After Crashes or Interruptions

- Progress is committed atomically to `warranty_checkpoint.json` after every unique serial lookup.
- Re-open the same input CSV with **Resume from checkpoint** enabled to skip finished rows (`OK`, `NOT FOUND`, `INVALID SERIAL FORMAT`, `PRODUCT ID NOT AVAILABLE`, `CAPTCHA SKIPPED`, `MANUAL CHECK NEEDED`) and retry only `ERROR` and remaining rows.
- Click **Clear Saved Checkpoint** in the GUI to force a clean lookup pass for the currently selected CSV.

## 3. Common Vendor & Runtime Issues

| Symptom | Cause | Action |
|---|---|---|
| **Apple shows `CAPTCHA SKIPPED`** | User clicked **Skip this serial** or image CAPTCHA on `checkcoverage.apple.com` was not completed | Solve the visual CAPTCHA in Chromium and click **Continue** in the prompt. |
| **HP returns `PRODUCT ID NOT AVAILABLE`** | Multi-product serial (`HTTP 406`) without Product Number (`productSpecs`) | Add the HP Product Number in the CSV `Product ID` column and re-run. Candidate `altProductNumber` guesses are intentionally blocked. |
| **HP returns `HTTP 504` / timeout** | Transient `support.hp.com` gateway timeout | Re-run with **Resume** enabled; `ERROR` rows automatically retry. |
| **Acer returns `NOT FOUND` on non-India unit** | Default portal `apn.acer.co.in/Acer/WarrantyValidation` covers India APN database | Override `vendors.Acer.url` in `vendors.json` (must remain `https://`) if regional lookup is required. |
| **Vendor stops mid-batch with `MANUAL CHECK NEEDED`** | Repeated failures hit `consecutive_failure_limit` (`4`) | Check `warranty_checker.log`, resolve connectivity/block issue, and resume later. |
| **Brand guessed as `UNKNOWN` or wrong vendor** | Unseen serial prefix or ambiguous alphanumeric length | Supply explicit `Brand` in input CSV (`Dell`, `Lenovo`, `HP`, `Acer`, `Apple`), or refine `core/serial_classifier.py`. |
| **Windows SmartScreen warning** | Current local builds are `L0` unsigned (`NotSigned`) | For future signed releases, complete [VERIFY.md](security/VERIFY.md) Digital Signatures, SHA-256, and attestation checks before allowing. |

## 4. Handling Portal Selector or URL Changes

Update `config/vendors.json` (or `%LOCALAPPDATA%\Bulk Warranty Checker\config\vendors.json` when installed) without recompiling unless a portal workflow changes structurally. All overridden URLs must begin with `https://`.
