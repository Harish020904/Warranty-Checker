# Agent Instructions — Bulk Warranty Checker

## Release & Security Verification Gate

- Versioning follows strict **Semantic Versioning (`MAJOR.MINOR.PATCH`)** in `VERSION` and `core/__init__.py` (`__version__`), with release tags formatted as `vMAJOR.MINOR.PATCH` (e.g. `v0.1.0`).
- Before any release change, run `scripts/security-check.ps1 -Version "<MAJOR.MINOR.PATCH>" -ArtifactDir "releases" -Tier all` and update `security/` evidence. Never mark a check PASS by editing the report by hand.

## Security Ground Rules (`requirements.md` & `checks.md`)

- **Evidence, not claims:** A check is `PASS` only when `scripts/security-check.ps1` (or an audited CI run) executes it and saves verifiable output under `security/evidence/<version>/`.
- **Fail closed:** A check that could not run locally is `NOT RUN` (which counts as `FAIL` for release gating), never `PASS`.
- **No invented facts:** Inspect real repository files and tool output. Mark unknown maintainer-owned values (publisher name, signing cert, official URLs, license, private security contact) as `UNKNOWN` or `TBD`.
- **Tier rules:**
  - **Tier 1 (Mandatory):** Blocks release on any `FAIL` or `NOT RUN`. Never waive Tier 1.
  - **Tier 2 (Expected):** Must `PASS` or have a written, dated waiver with owner, reason, and expiry date in `security/waivers.md`.
  - **Tier 3 (External):** Always `MANUAL` unless an issued third-party certificate/report is stored in `security/evidence/external/`. Never write `"certified"` without an issued Tier 3 document.
- **Applicability:** `N/A` checks are explicitly declared in `security/config.json` with a one-line reason (`CHK-PKG-05`, `CHK-PKG-09`).

## Documentation Rules

- When behavior, CLI/config options, or architecture change, update the matching doc (`README.md`, `docs/ARCHITECTURE.md`, `docs/REFERENCE.md`, `docs/DEPLOYMENT.md`, `docs/RUNBOOK.md`, `CHANGELOG.md`) in the same task.
- Whenever a new environment variable is referenced, add a placeholder entry to `.env.example` and document it in `docs/SETUP.md` and `docs/REFERENCE.md`.
- Keep `README.md` concise (80–150 lines); put deep-dive details in `docs/` with relative Markdown links and zero absolute local paths or real secrets.
- Check new feature work against [docs/PRODUCT_INTENT.md](docs/PRODUCT_INTENT.md) before adding scope or dependencies.
