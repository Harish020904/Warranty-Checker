# checks.md — Executable Verification of `requirements.md`

> **Audience:** Google Antigravity (agent) and CI.
> **Purpose:** Every requirement in `requirements.md` is verified here by a command that returns a real PASS or FAIL. Nothing is assumed.
> **Rule:** A check that did not run is `NOT RUN`, never `PASS`. A check that cannot run automatically is `MANUAL`. The system **fails closed**.

---

## 1. What Antigravity must build from this file

1. `security/config.json` — expected publisher name, list of shipped artifacts, thresholds.
2. `scripts/security-check.ps1` — runs every check below (parameters: `-Version`, `-ArtifactDir`, `-Tier 1|2|all`).
3. `.github/workflows/security.yml` (or `.gitlab-ci.yml` equivalent) — runs it on every PR and every release tag.
4. Output of each run, written to `security/evidence/<version>/`:
   - `security-report.json` (machine-readable)
   - `SECURITY-REPORT.md` (human-readable; format in Section 5)
5. Exit code: `0` only if every applicable Tier 1 check is `PASS`. Otherwise non-zero.

Use PowerShell for Windows-only checks and `pefile` (Python) or BinSkim for PE parsing. Install tools in CI from pinned versions.

Start by presenting a plan artifact listing which checks apply to this product (using `security/product-facts.md`) and which are `N/A`. Wait for approval before writing scripts.

---

## 2. Check catalog

Status values: `PASS`, `FAIL`, `NOT RUN`, `MANUAL`, `N/A`.
`$F` = each file listed in `security/config.json` → `artifacts`.

### 2.1 Signing (SIGN) — maps to Authenticode, CA/B BR, RFC 3161

| Check | Req | Command / method | PASS when |
|---|---|---|---|
| CHK-SIGN-01 | SIGN-01 | `signtool verify /pa /v /all "$F"` and `(Get-AuthenticodeSignature $F).Status` | Signtool exit 0 and Status is `Valid` for every artifact; digest is `sha256` or stronger in the `/v` output |
| CHK-SIGN-02 | SIGN-02 | `(Get-AuthenticodeSignature $F).TimeStamperCertificate` and `signtool verify /pa /tw` | Timestamp certificate present for every artifact |
| CHK-SIGN-03 | SIGN-03 | Build an `X509Chain` on `SignerCertificate`; compare `Subject` CN/O to `config.json.publisher` | Chain builds to a trusted root, no errors, subject matches |
| CHK-SIGN-04 | SIGN-04 | Inspect workflow files and repo: grep for `.pfx`, `.p12`, `PRIVATE KEY`, `-----BEGIN`; confirm signing uses a token/HSM/cloud signing action | No key material in repo or artifacts; signing step uses approved custody method. Otherwise `MANUAL` (attach custody proof) |
| CHK-SIGN-05 | SIGN-05 | Parse workflow: signing job runs only on tag/protected branch, `needs:` all test and scan jobs, uses a protected environment | All three true |
| CHK-SIGN-06 | SIGN-06 | Verify inner binaries inside the MSI/installer payload are signed (extract with `msiexec /a pkg.msi /qn TARGETDIR=...`, then verify each PE) and that installer signature is valid | All inner PE files valid, installer valid |
| CHK-SIGN-07 | SIGN-07 | `$c=(Get-AuthenticodeSignature $F).SignerCertificate; $c.PublicKey.GetRSAPublicKey().KeySize` (or ECDsa curve); `$c.NotAfter` | RSA ≥ 3072 or ECC ≥ P-256, and days to expiry ≥ 60 (else FAIL for Tier 2) |

### 2.2 Binary hardening (BIN) — maps to Microsoft SDL

| Check | Req | Command / method | PASS when |
|---|---|---|---|
| CHK-BIN-01 | BIN-01 | Python `pefile`: read `OPTIONAL_HEADER.DllCharacteristics`; flags `0x40` DYNAMIC_BASE, `0x100` NX_COMPAT, `0x20` HIGH_ENTROPY_VA (x64) | All native PE files have all required flags |
| CHK-BIN-02 | BIN-02 | Same read: `0x4000` GUARD_CF; for C/C++ also BinSkim `BA2014`-family rules | GUARD_CF set (or toolchain documented as unsupported) |
| CHK-BIN-03 | BIN-03 | `pefile`: iterate sections; flag where `IMAGE_SCN_MEM_WRITE` and `IMAGE_SCN_MEM_EXECUTE` both set | None found |
| CHK-BIN-04 | BIN-04 | `binskim analyze "$F" --output binskim.sarif --sarif-output-version Current` | Zero results with level `error`; warnings listed in report |
| CHK-BIN-05 | BIN-05 | `strings` / `pefile` debug directory: scan for `C:\Users\` and build-machine paths | No personal path leakage |

Managed (.NET) assemblies: skip native-only flags, run BinSkim managed rules, mark native flags `N/A` with reason.

### 2.3 Secure development (SDEV) — maps to NIST SSDF PW/PS/RV, CWE Top 25

| Check | Req | Command | PASS when |
|---|---|---|---|
| CHK-SDEV-01 | SDEV-01 | `gitleaks detect --source . --redact --report-format sarif --report-path secrets.sarif` (full history) | Exit 0, zero findings |
| CHK-SDEV-02 | SDEV-02 | `semgrep scan --config p/security-audit --config p/owasp-top-ten --sarif --output sast.sarif --error` and/or CodeQL for the detected language | Zero unresolved high/critical |
| CHK-SDEV-03 | SDEV-03 | `gh api repos/{owner}/{repo}/branches/{default}/protection` (GitHub) or GitLab protected-branches API | Review required, status checks required, force-push disabled |
| CHK-SDEV-04 | SDEV-04 | File exists: `SECURITY.md` with a contact channel and response targets | Present and non-empty |
| CHK-SDEV-05 | SDEV-05 | File exists: `docs/security/THREAT_MODEL.md` with sections: assets, trust boundaries, threats, mitigations | All four headings present |
| CHK-SDEV-06 | SDEV-06 | Antigravity code audit of every external input; list in report | `MANUAL` until reviewer signs off in `security/waivers.md` or the report |

### 2.4 Dependencies and supply chain (DEP) — maps to SSDF PS/PW, SLSA

| Check | Req | Command | PASS when |
|---|---|---|---|
| CHK-DEP-01 | DEP-01 | Verify lockfile exists and is committed for each ecosystem; run the frozen install (`npm ci`, `pip install --require-hashes`, `cargo build --locked`, `dotnet restore --locked-mode`) | Frozen install succeeds |
| CHK-DEP-02 | DEP-02 | `osv-scanner scan --recursive . --format sarif` plus the native auditor (`npm audit --audit-level=high`, `pip-audit`, `cargo audit`, `dotnet list package --vulnerable --include-transitive`) | Zero high/critical unwaived |
| CHK-DEP-03 | DEP-03 | `syft dir:. -o cyclonedx-json=sbom.cdx.json` and validate with `cyclonedx validate` | File generated, valid, lists all runtime dependencies |
| CHK-DEP-04 | DEP-04 | `trivy fs --scanners license .` or ecosystem license tool | No forbidden or conflicting licenses |
| CHK-DEP-05 | DEP-05 | Parse workflows: every `uses:` pinned to a 40-char commit SHA; tool installs pinned | No floating tags |

### 2.5 Build integrity (BLD) — maps to SLSA Build track

| Check | Req | Command | PASS when |
|---|---|---|---|
| CHK-BLD-01 | BLD-01 | Release workflow triggers on tag only, runs on a hosted clean runner, no local upload of binaries | True |
| CHK-BLD-02 | BLD-02 | Generate with `actions/attest-build-provenance` (GitHub) or GitLab's provenance feature. Verify: `gh attestation verify "$F" --repo OWNER/REPO` | Verification exit 0 for every artifact |
| CHK-BLD-03 | BLD-03 | `Get-FileHash $F -Algorithm SHA256` for all artifacts, write `SHA256SUMS.txt`, then re-verify by recomputing | File present, hashes match recomputation |
| CHK-BLD-04 | BLD-04 | Build twice on separate clean runners from the same commit; hash the **unsigned** artifacts | Hashes identical, otherwise list differing files with cause |

### 2.6 Installer hygiene (PKG) — run in a disposable VM or Windows Sandbox

| Check | Req | Command / method | PASS when |
|---|---|---|---|
| CHK-PKG-01 | PKG-01 | `msiexec /i pkg.msi /qn /l*v install.log` (exe: documented silent switch); read `$LASTEXITCODE` | 0 or 3010 |
| CHK-PKG-02 | PKG-02 | Snapshot before install (file tree of `C:\Program Files`, `ProgramData`, `%LOCALAPPDATA%`, `HKLM\SOFTWARE`, `HKCU\SOFTWARE`, services, scheduled tasks, firewall rules). Install, uninstall (`msiexec /x pkg.msi /qn`), snapshot again, diff | Diff empty except declared user data |
| CHK-PKG-03 | PKG-03 | Compare the file list installed vs. the declared component list; capture outbound connections during install (`netsh trace` or Sysmon event 3) | Only declared files; no undeclared network endpoints |
| CHK-PKG-04 | PKG-04 | `icacls "C:\Program Files\<Vendor>" /t` and `Get-Acl` on service registry keys | No `BUILTIN\Users`, `Everyone`, or `Authenticated Users` with Write/Modify/Full |
| CHK-PKG-05 | PKG-05 | `Get-CimInstance Win32_Service \| Where-Object { $_.PathName -and $_.PathName -notmatch '^"' -and $_.PathName -match ' ' }` filtered to our service; check `StartName` | No unquoted spaced paths; account is least-privilege or justified |
| CHK-PKG-06 | PKG-06 | `msival2.exe pkg.msi darice.cub` (Windows SDK) or Orca validation | No ICE errors |
| CHK-PKG-07 | PKG-07 | Inspect manifest `requestedExecutionLevel` and MSI `InstallPrivileges` | Elevation matches documented need |
| CHK-PKG-08 | PKG-08 | Install version N, upgrade to N+1, verify, uninstall | All steps exit 0, app functional after upgrade |
| CHK-PKG-09 | PKG-09 | Review updater code and test with a tampered update file | Tampered update is rejected; TLS ≥ 1.2 enforced |

### 2.7 Runtime (RUN)

| Check | Req | Command / method | PASS when |
|---|---|---|---|
| CHK-RUN-01 | RUN-01 | `gitleaks` on built artifacts: `gitleaks detect --no-git --source <extracted-payload>` plus string scan | No credentials found |
| CHK-RUN-02 | RUN-02 | Static: search for disabled cert validation (`ServerCertificateValidationCallback`, `verify=False`, `InsecureSkipVerify`, `CURLOPT_SSL_VERIFYPEER 0`). Dynamic: `nmap --script ssl-enum-ciphers` on any listening port | No bypass patterns; TLS 1.0/1.1 absent |
| CHK-RUN-03 | RUN-03 | Run the app through main flows with debug logging off and on; grep logs for tokens, passwords, personal data patterns | None found |
| CHK-RUN-04 | RUN-04 | `icacls` on created config/temp paths | Only the owning user/SYSTEM can write |
| CHK-RUN-05 | RUN-05 | Launch and exercise the app as a standard (non-admin) user | Works, or elevation reason documented |

### 2.8 Malware and reputation (MAL)

| Check | Req | Command / method | PASS when |
|---|---|---|---|
| CHK-MAL-01 | MAL-01 | `& "$env:ProgramFiles\Windows Defender\MpCmdRun.exe" -Scan -ScanType 3 -File "$F" -DisableRemediation` | Exit 0, no threats |
| CHK-MAL-02 | MAL-02 | Download the release on a clean Windows VM with SmartScreen on; screenshot the prompt and the Properties → Digital Signatures tab | `MANUAL`: reviewer attaches screenshots |
| CHK-MAL-03 | MAL-03 | If CHK-MAL-01 fails or users report flags, submit at Microsoft's security intelligence submission portal | `MANUAL`: submission ID recorded |

Do not upload unreleased or private builds to public scanning sites (e.g. VirusTotal) because uploaded files become visible to others. Use it only for public releases.

### 2.9 Distribution (DIST)

| Check | Req | Command | PASS when |
|---|---|---|---|
| CHK-DIST-01 | DIST-01 | `Invoke-WebRequest -Method Head <download-url>` and confirm scheme is `https` with valid cert | True for every published URL |
| CHK-DIST-02 | DIST-02 | Parse release notes for SHA-256 lines and verification instructions; compare listed hashes against actual downloads | All match |
| CHK-DIST-03 | DIST-03 | File exists: `docs/security/VERIFY.md` covering signature tab, signer name, `Get-FileHash`, and `gh attestation verify` | Present with all four topics |

### 2.10 External (EXT) — always `MANUAL`

CHK-EXT-01 to CHK-EXT-05 only record whether a certificate or report **has been issued**: issuer, reference number, date, scope, and a link to the document in `security/evidence/external/`. No document = `MANUAL (not obtained)`. Never auto-pass.

---

## 3. Pass rules

- A requirement is `PASS` only if every check mapped to it is `PASS` (or `N/A` with a recorded reason).
- Release gate: all applicable Tier 1 = `PASS`.
- Tier 2 `FAIL` is allowed only with an entry in `security/waivers.md` (owner, reason, expiry date).
- `NOT RUN` counts as `FAIL` for gating.

---

## 4. Standards verdict (computed by the script)

The report must compute, from the checks above, a verdict per standard. A standard is shown as **"Evidence complete"** only when every check mapped to it is PASS. Otherwise show **"Partial (x of y)"** or **"Not met"**.

| Standard | Mapped checks |
|---|---|
| Microsoft Authenticode | CHK-SIGN-01, 02, 03, 06 |
| CA/B Code Signing BR (key and cert rules) | CHK-SIGN-03, 04, 07 |
| RFC 3161 timestamping | CHK-SIGN-02 |
| Microsoft SDL (binary hardening) | CHK-BIN-01 to 05 |
| NIST SSDF (SP 800-218) | CHK-SDEV-01 to 06, CHK-DEP-01 to 05, CHK-BLD-01 to 04 |
| SLSA Build L2 | CHK-BLD-01, 02, 03, CHK-SIGN-05 |
| CWE Top 25 coverage | CHK-SDEV-02 |
| SBOM (CycloneDX) | CHK-DEP-03 |
| Installer hygiene baseline | CHK-PKG-01 to 09 |
| Malware / reputation baseline | CHK-MAL-01, 02 |
| ISO/IEC 15408 / IC3S, STQC, CERT-In | CHK-EXT-01 to 03, always manual |

Use the exact phrase "evidence complete", not "certified" or "compliant". Only EXT items can ever say "certified", and only with an issued document.

---

## 5. SECURITY-REPORT.md format (generated)

```
# Security Report — <product> <version>
Generated: <UTC timestamp> | Commit: <sha> | Runner: <id>

## Result
Claim level: L0 | L1 | L2 | L3
Tier 1: <passed>/<applicable>   Tier 2: <passed>/<applicable>   Manual pending: <n>

## Standards verdict
| Standard | Verdict | Checks |
...

## Check results
| ID | Tier | Status | Evidence file | Notes |
...

## Failures and required actions
<each FAIL with the command output excerpt and the fix>

## Waivers in effect
<id, owner, reason, expires>

## Artifacts and hashes
<name, SHA-256, signer, timestamp>
```

---

## 6. Implementation notes for Antigravity

- Keep the script modular: one function per check, each returning `{id, status, evidence, notes}`.
- Never swallow errors: an exception inside a check is `FAIL` with the message captured.
- Tools to install in CI (pin versions): Windows SDK (`signtool`, `msival2`), BinSkim, Syft, OSV-Scanner, Gitleaks, Semgrep, Python `pefile`, CycloneDX CLI, `gh`.
- Also add to `AGENTS.md`: "Before any release change, run `scripts/security-check.ps1 -Tier all` and update `security/` evidence. Never mark a check PASS by editing the report by hand."
- Do not ask for or store signing keys or tokens in chat. Ask the maintainer to configure them as CI environment secrets.
