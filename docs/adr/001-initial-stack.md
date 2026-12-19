# ADR 001: Initial Architecture, Packaging, and Security Verification Gate

- **Status:** Accepted
- **Date:** 2026-12-19

## Context

Bulk Warranty Checker must run reliably on Windows 11 desktops with no preinstalled Python, Node.js, or Edge setup, survive vendor anti-bot quirks without paid APIs or bypassing CAPTCHAs, avoid crashing standard-user installations under `Program Files`, and provide verifiable release evidence against strict security requirements.

## Decisions

1. **Bundled Playwright Chromium + `--onedir` PyInstaller:**
   - Use Playwright's Chromium (`chromium-1255`, `ffmpeg-1013`, `winldd-1007`) packaged inside `--onedir --windowed` (`WarrantyChecker.exe`) instead of `--onefile` (which extracts into `%TEMP%` and triggers heavier antivirus heuristics) or relying on system browsers.
2. **UI-Decoupled Architecture (`core/`, `vendors/`, `runner/` vs `ui/`):**
   - Keep `core/`, `vendors/`, and `runner/` free of `tkinter` imports so a future localhost web UI can reuse `WarrantyRunner` and `CaptchaHandler` callbacks unchanged.
3. **Browser-Context Vendor Adapters & Strict Accuracy:**
   - Execute vendor lookups inside the visible headed Playwright Chromium session (`page.evaluate` same-origin `fetch()` on Dell/Lenovo/Acer APN; `#inputtextpfinder` flow on HP; interactive CAPTCHA pause on Apple), enforce `https://`-only URLs (`RUN-02`), neutralize CSV formula prefixes (`SDEV-06`), and never guess dates or HP `altProductNumber` candidates.
4. **Windows 11 Install-Safe Packaging (`Program Files` vs `%LOCALAPPDATA%`):**
   - Embed a Windows 11 `PerMonitorV2` DPI + `longPathAware` manifest in `WarrantyChecker.exe`.
   - Enforce Windows 11 x64 (`Build >= 22000`) in WiX v7 `.msi` (`RegistrySearch` on `CurrentBuildNumber` to bypass `msiexec`'s shimmed `WindowsBuild=9600`) and Inno Setup 6 (`MinVersion=10.0.22000`).
   - Use `get_data_dir()` to route runtime logs, checkpoints, and user config overrides to `%LOCALAPPDATA%\Bulk Warranty Checker\` when installed under `Program Files`, while keeping portable folders self-contained.
5. **Fail-Closed Verification (`scripts/security-check.ps1`):**
   - Enforce explicit `PASS`, `FAIL`, `NOT RUN`, `MANUAL`, and `N/A` states stored under `security/evidence/<version>/`. Unrun checks count as `FAIL` for gating, keeping un-signed local builds honestly at Claim Level `L0`.

## Consequences

- Portable builds work zero-install from any writable folder, while `.msi` and `-Setup.exe` cleanly serve standard (non-admin) Windows 11 users after admin install.
- Releasing above `L0` requires completing maintainer configuration (publisher, license, security contact, HTTPS release URLs), CI hardware/cloud code signing, and clean-VM/CI scanner runs.
