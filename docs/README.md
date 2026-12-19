# Documentation Index

- [Product Intent](PRODUCT_INTENT.md) — Why Bulk Warranty Checker exists, target audience, explicit non-goals, and design principles.
- [Architecture](ARCHITECTURE.md) — Module responsibilities, repository layout, and Mermaid system/sequence diagrams.
- [Setup Guide](SETUP.md) — Developer environment prerequisites, dependency hash install, and test execution.
- [Reference](REFERENCE.md) — CLI arguments, environment variables, `config/vendors.json` schema, CSV columns/statuses, build/QA scripts, and security flags.
- [State & Storage](DATABASE_OR_STATE.md) — Checkpoint JSON schema, portable vs. `%LOCALAPPDATA%` path resolution, and CSV output persistence.
- [Deployment & Release](DEPLOYMENT.md) — PyInstaller, WiX v7 `.msi`, Inno Setup 6 `-Setup.exe`, and CI/CD release pipeline.
- [Operations Runbook](RUNBOOK.md) — Diagnostics, log inspection, vendor error handling, CAPTCHA pauses, and Defender/SmartScreen guidance.
- [Roadmap](ROADMAP.md) — Open security milestones (`L0` -> `L1`/`L2`), fleet validation, and future localhost Web UI boundary.
- [ADR 001: Initial Stack](adr/001-initial-stack.md) — Architecture Decision Record explaining stack, packaging, and security gate choices.
- [Security Requirements](security/requirements.md) — Security baseline, tiers (`Tier 1–3`), and claim-level definitions (`L0–L3`).
- [Security Checks](security/checks.md) — Executable verification catalog (`CHK-*`) and standards mapping.
- [Threat Model](security/THREAT_MODEL.md) — Assets, trust boundaries, threats, and implemented mitigations.
- [Release Verification](security/VERIFY.md) — End-user guide for Authenticode signature, SHA-256, and provenance checks.
- Vendor Inspection Notes: [Dell](dell_live_inspection.md) | [Lenovo](lenovo_live_inspection.md) | [HP](hp_live_inspection.md) | [Acer](acer_live_inspection.md) | [Apple](apple_live_inspection.md)
