# Security Policy — Bulk Warranty Checker

## Supported Versions

| Version | Platform | Security Support |
|---|---|---|
| `0.1.x` (`0.1.0`) | Windows 11 (x64) | Active (pre-release security baseline) |

---

## Reporting a Vulnerability

**Private reporting channel:** `TBD / UNKNOWN — configure before release`

> Maintainer action required prior to public release: configure a private vulnerability reporting channel here (for example, enable GitHub Private Vulnerability Reporting via Repository Security Advisories and/or specify a dedicated security contact email). **Do not report security vulnerabilities in public GitHub Issues or public pull requests.**

### What to Include

- Product version (`0.1.0`) and package type (`.msi`, `-Setup.exe`, `-Portable.zip`, or Python source).
- Clear description of the issue and affected component (e.g., CSV parser, config loader, installer ACLs, vendor adapter, or bundled dependency).
- Minimal steps to reproduce or proof of concept.
- Potential impact (e.g., arbitrary file write, privilege escalation during install, TLS bypass, or code execution).

---

## Response Targets (SLA)

Once the private reporting channel is configured for release:

| Milestone | Target |
|---|---|
| Initial acknowledgement | Within **48 hours** |
| Triage & severity assessment | Within **7 days** |
| Remediation / fix release (Critical & High) | Within **30 days** |
| Remediation / fix release (Medium & Low) | Within **90 days** |

We follow coordinated vulnerability disclosure and ask reporters to allow reasonable time to validate and ship a fix (or publish an advisory and SHA-256 checksums for the patched release) before public disclosure.

---

## Out of Scope / Operational Boundaries

- Third-party vendor warranty website availability, rate-limiting, or CAPTCHA challenges (`Dell`, `Lenovo`, `HP`, `Acer`, `Apple`).
- User-supplied local CSV files opened on the user's own workstation under standard user privileges, except where a parser or installer flaw introduces unintended code execution or privilege escalation.
