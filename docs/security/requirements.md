# requirements.md — Security Requirements for the Signed .exe / .msi Release

> **Audience:** Google Antigravity (agent) and the maintainer.
> **Goal:** Define everything this product must satisfy so that its Windows installer can be *demonstrated* (with evidence) to be authentic, untampered, and built to recognised security standards.
> **Companion file:** `checks.md` (the executable verification of every requirement below).

---

## 0. Ground rules (read first)

1. **Evidence, not claims.** A requirement is "met" only when `checks.md` produces a PASS with saved evidence. No evidence = not met.
2. **No invented facts.** Inspect the real codebase first. Fill in Section 1 from actual files. If something is unknown, mark it `UNKNOWN` and ask the maintainer in the plan artifact. Never guess.
3. **Honest wording.** Automated checks prove *conformance evidence* against a standard. They do **not** equal a formal certification (Common Criteria, STQC, CERT-In audit). Those need an external body (Tier 3). Never write "certified" for anything Tier 3 that has not been issued.
4. **Tiers**
   - **Tier 1 – Mandatory:** release is blocked if any fails.
   - **Tier 2 – Expected:** must pass or have a written, dated waiver in `security/waivers.md`.
   - **Tier 3 – External:** needs a third party (paid / lab / auditor). Tracked as `MANUAL`, never auto-passed.
5. **Applicability.** Requirements that do not apply (e.g. no network code, no service, no driver) are marked `N/A` with a one-line reason, never silently skipped.

---

## 1. Product facts (Antigravity: fill from the codebase)

| Item | Value |
|---|---|
| Product name / publisher legal name | |
| Language(s) / framework(s) / build tool | |
| Shipped artifacts (exe, dll, sys, msi, bundle) | |
| Installer technology (WiX / Inno / NSIS / MSIX / other) | |
| Architectures (x64 / x86 / ARM64) | |
| Runs as service / driver / scheduled task? | |
| Needs admin (elevation)? Why? | |
| Network access? (outbound/inbound, protocols) | |
| Auto-update mechanism? | |
| Stores credentials / personal data? | |
| Third-party dependencies (ecosystem + lockfiles) | |
| Source host and CI (GitHub / GitLab, workflow files) | |

These facts decide which requirements are `N/A`. Store the filled table in `security/product-facts.md`.

---

## 2. Standards this project targets

| Standard | Scope | How it is used here |
|---|---|---|
| Microsoft Authenticode (X.509, SHA-256) | File signing | Signature on every shipped PE file and the installer |
| CA/Browser Forum Code Signing Baseline Requirements | Certificate & key rules | Publicly trusted CA, hardware-protected key |
| RFC 3161 | Timestamping | Signatures stay valid after cert expiry |
| NIST SP 800-218 SSDF | Secure development | Practice groups PO, PS, PW, RV mapped to checks |
| SLSA v1.0 (Build track) | Build integrity & provenance | Target Build L2; L3 as stretch |
| Microsoft SDL / binary hardening guidance | Compiled binaries | ASLR, DEP, CFG, stack protection |
| CWE Top 25 | Code weaknesses | SAST rule coverage |
| OWASP ASVS | Application security | **Only if** the product has network/web/auth surface |
| CycloneDX or SPDX | SBOM | Machine-readable component inventory |
| ISO/IEC 15408 (Common Criteria) / IC3S | Product evaluation | **Tier 3, external** |
| STQC testing, CERT-In empanelled VAPT (India) | Government / regulated use | **Tier 3, external** |
| Indian CCA-licensed Class 3 code signing cert | Domestic legal/government use | Optional, in addition to a global CA cert |

---

## 3. Requirements

### 3.1 Code signing and key custody (SIGN)

| ID | Tier | Requirement |
|---|---|---|
| SIGN-01 | 1 | Every shipped `.exe`, `.dll`, `.sys` and the final `.msi`/installer `.exe` carries a valid Authenticode signature using SHA-256 (or stronger) digest. |
| SIGN-02 | 1 | Every signature has an RFC 3161 timestamp from a trusted TSA. |
| SIGN-03 | 1 | Signing certificate chains to a publicly trusted root (Windows trust store) and its subject matches the legal publisher name in `security/product-facts.md`. |
| SIGN-04 | 1 | Private key lives in tamper-resistant custody (FIPS 140-2/3 Level 2+ token, HSM, or a managed cloud signing service). It is never in the repo, an artifact, or a plain CI secret file. |
| SIGN-05 | 1 | Signing happens only in the release pipeline, in a protected environment, only after all other checks pass. No manual signing from a developer machine for releases. |
| SIGN-06 | 1 | Inner binaries are signed *before* they are packaged; the installer is signed last; nothing modifies a file after it is signed. |
| SIGN-07 | 2 | Signing key size meets CA/B rules (RSA ≥ 3072 or ECC P-256+). Certificate expiry is tracked (alert ≥ 60 days before). |
| SIGN-08 | 2 | EV certificate (or equivalent reputation-building plan) documented. Note: EV no longer guarantees instant SmartScreen reputation; plan for reputation to build over time. |
| SIGN-09 | 3 | Optional: additional Indian CCA Class 3 code signing certificate for domestic government/legal use. |

### 3.2 Binary hardening (BIN)

| ID | Tier | Requirement |
|---|---|---|
| BIN-01 | 1 | All native PE files: ASLR (`DYNAMIC_BASE`), High-entropy VA (x64), DEP (`NX_COMPAT`). |
| BIN-02 | 1 | Control Flow Guard (`GUARD_CF`) enabled where the toolchain supports it; stack protection (`/GS`) for C/C++. |
| BIN-03 | 1 | No sections that are both writable and executable. |
| BIN-04 | 2 | Microsoft BinSkim run on every shipped binary with zero error-level findings (warnings reviewed). |
| BIN-05 | 2 | No debug symbols paths leaking private build-machine paths or usernames in release binaries. |
| BIN-06 | 2 | Process sets safe DLL search order (e.g. `SetDefaultDllDirectories`) if it loads libraries dynamically. |

### 3.3 Secure development (SDEV)

| ID | Tier | Requirement |
|---|---|---|
| SDEV-01 | 1 | No secrets in the repo or its history (API keys, tokens, certs, private keys). |
| SDEV-02 | 1 | SAST runs on every PR and on release (Semgrep and/or CodeQL); zero unresolved high/critical findings at release. |
| SDEV-03 | 2 | Protected default branch: required review, required status checks, no force-push. |
| SDEV-04 | 2 | `SECURITY.md` exists with a private vulnerability reporting channel and response targets. |
| SDEV-05 | 2 | Threat model document exists (`docs/security/THREAT_MODEL.md`) covering assets, trust boundaries, top threats, mitigations. |
| SDEV-06 | 2 | Input validation and safe handling reviewed for every external input (files, network, CLI args, registry, env). |

### 3.4 Dependencies and supply chain (DEP)

| ID | Tier | Requirement |
|---|---|---|
| DEP-01 | 1 | All dependencies pinned via lockfile (exact versions + hashes where the ecosystem supports it). |
| DEP-02 | 1 | Dependency vulnerability scan with zero known high/critical vulnerabilities at release (or documented, dated waiver). |
| DEP-03 | 1 | SBOM (CycloneDX or SPDX JSON) generated per release and published with the artifacts. |
| DEP-04 | 2 | License inventory generated; no license conflicts with the chosen product license. |
| DEP-05 | 2 | CI actions / build tools pinned to commit SHAs or exact versions, not floating tags. |

### 3.5 Build integrity (BLD)

| ID | Tier | Requirement |
|---|---|---|
| BLD-01 | 1 | Release artifacts are built only by CI from a tagged commit on a clean runner. |
| BLD-02 | 1 | Build provenance attestation generated and verifiable (SLSA Build L2 target). |
| BLD-03 | 1 | SHA-256 of every release artifact recorded in `SHA256SUMS.txt` and published with the release. |
| BLD-04 | 2 | Build is reproducible: two clean builds yield identical *unsigned* artifacts (documented exceptions only). |
| BLD-05 | 3 | SLSA Build L3 (hardened, isolated builder) as stretch goal. |

### 3.6 Installer hygiene (PKG)

| ID | Tier | Requirement |
|---|---|---|
| PKG-01 | 1 | Silent install (`msiexec /i … /qn`, or the installer's silent switch) succeeds with exit code 0 or documented 3010. |
| PKG-02 | 1 | Clean uninstall removes all installed files, services, tasks, firewall rules and registry keys it created (declared user data excepted). |
| PKG-03 | 1 | No bundled third-party software, no hidden extra downloads, no telemetry not disclosed in docs. |
| PKG-04 | 1 | Install directory is not writable by standard users (default `Program Files`); no weak ACLs on installed files, services or registry keys. |
| PKG-05 | 1 | Any installed service has a quoted path (no unquoted-service-path flaw) and runs with least privilege (not SYSTEM unless justified in docs). |
| PKG-06 | 2 | MSI passes ICE validation with no errors. |
| PKG-07 | 2 | Installer requests elevation only when required, and only for the install step. |
| PKG-08 | 2 | Upgrade and rollback paths tested (install N, upgrade to N+1, uninstall). |
| PKG-09 | 2 | Auto-update (if any) verifies signature and hash of the update before applying, over TLS 1.2+. |

### 3.7 Runtime security (RUN)

| ID | Tier | Requirement |
|---|---|---|
| RUN-01 | 1 | No hard-coded credentials, keys, or tokens in binaries or config. |
| RUN-02 | 1 | All network traffic uses TLS 1.2+ with certificate validation on; no "ignore cert errors" code paths. |
| RUN-03 | 2 | Logs contain no secrets or personal data. |
| RUN-04 | 2 | Temp files and config files created with restrictive permissions in per-user locations. |
| RUN-05 | 2 | Application runs correctly as a standard user where elevation is not essential. |

### 3.8 Malware and reputation (MAL)

| ID | Tier | Requirement |
|---|---|---|
| MAL-01 | 1 | Microsoft Defender full scan of every release artifact is clean. |
| MAL-02 | 2 | Tested on a clean Windows VM with SmartScreen enabled; publisher shows as verified, no unexpected warnings beyond normal reputation build-up. |
| MAL-03 | 2 | False-positive submissions made to Microsoft if flagged; tracked in `security/waivers.md`. |

### 3.9 Distribution (DIST)

| ID | Tier | Requirement |
|---|---|---|
| DIST-01 | 1 | Downloads served only over HTTPS from an official, documented location. |
| DIST-02 | 1 | Release page lists SHA-256 hashes and signature verification instructions. |
| DIST-03 | 2 | A verification guide (`docs/security/VERIFY.md`) shows an end user how to check signature, signer name and hash. |

### 3.10 External certifications (EXT) — Tier 3, never auto-passed

| ID | Requirement | Body |
|---|---|---|
| EXT-01 | Common Criteria evaluation (ISO/IEC 15408), if a procurement requires it | Accredited CC lab / IC3S in India (up to EAL4) |
| EXT-02 | Independent software quality and security testing for Indian government deployment | STQC (MeitY) |
| EXT-03 | VAPT before hosting/distribution for Indian public sector or regulated entities | CERT-In empanelled auditor |
| EXT-04 | Independent penetration test report for the release | Any reputable third party |
| EXT-05 | Store-style certification (e.g. Windows App Certification Kit / Microsoft Store submission) if distributing through that channel | Microsoft |

---

## 4. What you may claim (claim ladder)

| Level | Condition | Allowed wording |
|---|---|---|
| L0 | Any Tier 1 FAIL or NOT RUN | "Not yet verified." No security claims. |
| L1 | All Tier 1 PASS | "Signed, timestamped, hardened, scanned; build provenance and SBOM published." |
| L2 | L1 + all Tier 2 PASS or waived | "Built to the project's security baseline aligned with NIST SSDF and SLSA Build L2, with verifiable evidence." |
| L3 | L2 + relevant EXT items **issued** | May cite the specific issued certification by name, number and date. |

Never say "100% secure", "certified" (without an issued certificate), or "compliant with" a standard that was only partially checked.

---

## 5. Evidence layout

```
security/
├── product-facts.md
├── waivers.md                 # dated, justified exceptions with owners
├── evidence/
│   └── <version>/
│       ├── security-report.json
│       ├── SECURITY-REPORT.md
│       ├── sbom.cdx.json
│       ├── binskim.sarif
│       ├── sast.sarif
│       ├── SHA256SUMS.txt
│       └── provenance.intoto.jsonl
└── config.json                # expected publisher name, artifact list, thresholds
```

Evidence for every release is committed or attached to the release and never overwritten.
