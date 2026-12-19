# Security Report — Bulk Warranty Checker 0.1.0
Generated: 2026-12-19T12:27:59Z | Commit: 4213ae9 | Runner: local/NTSHO0006875

## Result
Claim level: L0
Tier 1: 6/26   Tier 2: 5/19   Manual pending: 9

## Standards verdict
| Standard | Verdict | Checks |
|---|---|---|
| Microsoft Authenticode | Not met | CHK-SIGN-01, CHK-SIGN-02, CHK-SIGN-03, CHK-SIGN-06 |
| CA/B Code Signing BR (key and cert rules) | Not met | CHK-SIGN-03, CHK-SIGN-04, CHK-SIGN-07 |
| RFC 3161 timestamping | Not met | CHK-SIGN-02 |
| Microsoft SDL (binary hardening) | Partial (3 of 5) | CHK-BIN-01, CHK-BIN-02, CHK-BIN-03, CHK-BIN-04, CHK-BIN-05 |
| NIST SSDF (SP 800-218) | Partial (4 of 15) | CHK-SDEV-01, CHK-SDEV-02, CHK-SDEV-03, CHK-SDEV-04, CHK-SDEV-05, CHK-SDEV-06, CHK-DEP-01, CHK-DEP-02, CHK-DEP-03, CHK-DEP-04, CHK-DEP-05, CHK-BLD-01, CHK-BLD-02, CHK-BLD-03, CHK-BLD-04 |
| SLSA Build L2 | Partial (2 of 4) | CHK-BLD-01, CHK-BLD-02, CHK-BLD-03, CHK-SIGN-05 |
| CWE Top 25 coverage | Not met | CHK-SDEV-02 |
| SBOM (CycloneDX) | Not met | CHK-DEP-03 |
| Installer hygiene baseline | Partial (1 of 7) | CHK-PKG-01, CHK-PKG-02, CHK-PKG-03, CHK-PKG-04, CHK-PKG-05, CHK-PKG-06, CHK-PKG-07, CHK-PKG-08, CHK-PKG-09 |
| Malware / reputation baseline | Not met | CHK-MAL-01, CHK-MAL-02 |
| ISO/IEC 15408 / IC3S, STQC, CERT-In | Not met (always manual; 0 of 3 obtained) | CHK-EXT-01, CHK-EXT-02, CHK-EXT-03 |

## Check results
| ID | Tier | Status | Evidence file | Notes |
|---|---|---|---|---|
| CHK-SIGN-01 | 1 | FAIL | security/config.json | releases/BulkWarrantyChecker-0.1.0.msi: Authenticode Status=NotSigned; releases/BulkWarrantyChecker-0.1.0-Setup.exe: Authenticode Status=NotSigned; dist/WarrantyChecker/WarrantyChecker.exe: Authenticode Status=NotSigned |
| CHK-SIGN-02 | 1 | FAIL | - | releases/BulkWarrantyChecker-0.1.0.msi: no RFC 3161 TimeStamperCertificate (NotSigned); releases/BulkWarrantyChecker-0.1.0-Setup.exe: no RFC 3161 TimeStamperCertificate (NotSigned); dist/WarrantyChecker/WarrantyChecker.exe: no RFC 3161 TimeStamperCertificate (NotSigned) |
| CHK-SIGN-03 | 1 | FAIL | security/config.json | security/config.json publisher is 'UNKNOWN' (legal publisher name not configured); releases/BulkWarrantyChecker-0.1.0.msi: no SignerCertificate (NotSigned); releases/BulkWarrantyChecker-0.1.0-Setup.exe: no SignerCertificate (NotSigned); dist/WarrantyChecker/WarrantyChecker.exe: no SignerCertificate (NotSigned) |
| CHK-SIGN-04 | 1 | MANUAL | .github/workflows/security.yml | No .pfx/.p12/PRIVATE KEY in repo or workflows; release signing HSM/cloud custody is placeholder/TBD and requires custody proof |
| CHK-SIGN-05 | 1 | PASS | .github/workflows/security.yml | Job 'sign-and-release' is tag-gated, depends on [tests, secrets-and-sast, dependency-and-sbom, build-and-verify], and targets environment 'release' |
| CHK-SIGN-06 | 1 | FAIL | - | releases/BulkWarrantyChecker-0.1.0.msi: installer signature Status=NotSigned; releases/BulkWarrantyChecker-0.1.0-Setup.exe: installer signature Status=NotSigned; Unsigned 1st-party inner PEs: dist/WarrantyChecker/WarrantyChecker.exe; 19 inner _internal/ PEs are unsigned/invalid |
| CHK-SIGN-07 | 2 | FAIL | - | releases/BulkWarrantyChecker-0.1.0.msi: unsigned (no SignerCertificate); releases/BulkWarrantyChecker-0.1.0-Setup.exe: unsigned (no SignerCertificate); dist/WarrantyChecker/WarrantyChecker.exe: unsigned (no SignerCertificate) |
| CHK-BIN-01 | 1 | PASS | security/evidence/0.1.0/pe-check.json | All native PEs have DYNAMIC_BASE, NX_COMPAT, and x64 HIGH_ENTROPY_VA (1st-party 2/2 PASS, 3rd-party 46/46 PASS) |
| CHK-BIN-02 | 1 | FAIL | security/evidence/0.1.0/pe-check.json | Missing GUARD_CF: 1st-party 1/2 PASS (1 FAIL); 3rd-party 19/46 PASS (27 FAIL). Sample: releases/BulkWarrantyChecker-0.1.0-Setup.exe (first_party/x86), dist/WarrantyChecker/_internal/_asyncio.pyd (third_party/x64), dist/WarrantyChecker/_internal/_bz2.pyd (third_party/x64), dist/WarrantyChecker/_internal/_ctypes.pyd (third_party/x64), dist/WarrantyChecker/_internal/_decimal.pyd (third_party/x64), dist/WarrantyChecker/_internal/_hashlib.pyd (third_party/x64) |
| CHK-BIN-03 | 1 | PASS | security/evidence/0.1.0/pe-check.json | 0 W^X sections across 48 PE files |
| CHK-BIN-04 | 2 | NOT RUN | - | binskim not installed in PATH or standard directories |
| CHK-BIN-05 | 2 | PASS | security/evidence/0.1.0/pe-check.json | 0 personal/build-machine C:\Users\ path leaks across 48 PE files |
| CHK-SDEV-01 | 1 | NOT RUN | - | gitleaks not installed in PATH or standard directories |
| CHK-SDEV-02 | 1 | NOT RUN | - | semgrep not installed in PATH or standard directories |
| CHK-SDEV-03 | 2 | NOT RUN | - | gh CLI not installed in PATH or standard directories |
| CHK-SDEV-04 | 2 | FAIL | SECURITY.md | private security contact channel is TBD/UNKNOWN or missing |
| CHK-SDEV-05 | 2 | PASS | docs/security/THREAT_MODEL.md | All 4 required threat model headings present (Assets, Trust Boundaries, Threats, Mitigations) |
| CHK-SDEV-06 | 2 | MANUAL | security/waivers.md | Pending manual reviewer sign-off for external input validation (CSV, vendors.json, CLI args, env vars, vendor responses) |
| CHK-DEP-01 | 1 | PASS | requirements.txt | pip install --dry-run --ignore-installed --require-hashes succeeded for requirements.txt + requirements-dev.txt |
| CHK-DEP-02 | 1 | NOT RUN | - | Missing vulnerability scanner(s): osv-scanner, pip-audit |
| CHK-DEP-03 | 1 | NOT RUN | - | Missing SBOM tool(s): syft, cyclonedx |
| CHK-DEP-04 | 2 | NOT RUN | - | trivy not installed in PATH or standard directories (also note: repo LICENSE file missing / product license is 'UNKNOWN') |
| CHK-DEP-05 | 2 | PASS | .github/workflows/security.yml | All 18 workflow uses: references are pinned to 40-char commit SHAs |
| CHK-BLD-01 | 1 | FAIL | .github/workflows/security.yml | Workflow rules verified, but current run/artifacts are local (not a CI tagged build on refs/tags/*) |
| CHK-BLD-02 | 1 | NOT RUN | - | gh CLI not installed for attestation verification |
| CHK-BLD-03 | 1 | PASS | security/evidence/0.1.0/SHA256SUMS.txt | Generated and re-verified SHA-256 for 4 artifact(s) |
| CHK-BLD-04 | 2 | NOT RUN | - | Dual clean-runner unsigned build hash manifests (repro-build-1.sha256, repro-build-2.sha256) not present |
| CHK-PKG-01 | 1 | NOT RUN | - | Clean VM/Sandbox silent install evidence not present at security/evidence/0.1.0/pkg-vm/install.log (local dev-host installer/qa_logs exist, but clean VM/Sandbox evidence is required) |
| CHK-PKG-02 | 1 | NOT RUN | - | Clean VM/Sandbox pre/post-uninstall snapshot diff not present at security/evidence/0.1.0/pkg-vm/uninstall-diff.txt |
| CHK-PKG-03 | 1 | NOT RUN | - | Installer file-manifest diff & outbound network capture not present at security/evidence/0.1.0/pkg-vm/install-network-and-files.txt |
| CHK-PKG-04 | 1 | NOT RUN | - | App not currently installed at 'C:\Program Files\Bulk Warranty Checker' and no clean-VM icacls capture present |
| CHK-PKG-05 | 1 | N/A | security/product-facts.md | Bulk Warranty Checker installs no Windows service, kernel driver, or scheduled task. |
| CHK-PKG-06 | 2 | NOT RUN | - | msival2.exe / darice.cub (Windows SDK) not installed |
| CHK-PKG-07 | 2 | PASS | security/evidence/0.1.0/pe-check.json | App runs asInvoker; MSI (perMachine) & Setup.exe (PrivilegesRequired=admin) elevate only for Program Files install |
| CHK-PKG-08 | 2 | NOT RUN | - | Upgrade N -> N+1 test evidence not present at security/evidence/0.1.0/pkg-vm/upgrade-n-to-n1.log |
| CHK-PKG-09 | 2 | N/A | security/product-facts.md | Bulk Warranty Checker has no auto-update mechanism in the application or installers. |
| CHK-RUN-01 | 1 | NOT RUN | - | gitleaks not installed to scan extracted build payload |
| CHK-RUN-02 | 1 | PASS | - | Static TLS validation scan clean (0 cert-bypass or http:// fallbacks across 29 files). Dynamic nmap ssl-enum-ciphers N/A (app opens 0 inbound listening ports per product-facts.md) |
| CHK-RUN-03 | 2 | NOT RUN | - | No runtime warranty_checker.log found (run app main flows with debug logging off and on, then capture logs) |
| CHK-RUN-04 | 2 | NOT RUN | - | Per-user runtime data directory 'C:\Users\Administrator\AppData\Local\Bulk Warranty Checker' does not exist yet |
| CHK-RUN-05 | 2 | NOT RUN | - | Standard (non-admin) user runtime execution test not recorded at security/evidence/0.1.0/run-05-standard-user.json |
| CHK-MAL-01 | 1 | NOT RUN | security/evidence/0.1.0/defender-scan.log | MpCmdRun.exe failed with hr=0x80004005 (WinDefend service is Stopped; Defender scanning disabled on host) |
| CHK-MAL-02 | 2 | MANUAL | - | Pending clean Windows VM download test with SmartScreen enabled and Digital Signatures screenshot |
| CHK-MAL-03 | 2 | MANUAL | security/waivers.md | Conditional manual portal submission if CHK-MAL-01 or users report Defender/SmartScreen false-positive flags |
| CHK-DIST-01 | 1 | FAIL | - | Exception: The remote server returned an error: (404) Not Found. |
| CHK-DIST-02 | 1 | FAIL | - | Exception: The request was aborted: The connection was closed unexpectedly. |
| CHK-DIST-03 | 2 | PASS | docs/security/VERIFY.md | All 4 verification topics present (Digital Signatures tab, signer name, Get-FileHash, gh attestation verify) |
| CHK-EXT-01 | 3 | MANUAL | - | MANUAL (not obtained): no issued Common Criteria (ISO/IEC 15408) / IC3S certificate/report in security/evidence/external/ |
| CHK-EXT-02 | 3 | MANUAL | - | MANUAL (not obtained): no issued STQC (MeitY) certificate/report in security/evidence/external/ |
| CHK-EXT-03 | 3 | MANUAL | - | MANUAL (not obtained): no issued CERT-In empanelled VAPT certificate/report in security/evidence/external/ |
| CHK-EXT-04 | 3 | MANUAL | - | MANUAL (not obtained): no issued Independent penetration test certificate/report in security/evidence/external/ |
| CHK-EXT-05 | 3 | MANUAL | - | MANUAL (not obtained): no issued Microsoft Store / WACK certification certificate/report in security/evidence/external/ |

## Failures and required actions
- **CHK-SIGN-01** (`SIGN-01`, Tier 1, **FAIL**): releases/BulkWarrantyChecker-0.1.0.msi: Authenticode Status=NotSigned; releases/BulkWarrantyChecker-0.1.0-Setup.exe: Authenticode Status=NotSigned; dist/WarrantyChecker/WarrantyChecker.exe: Authenticode Status=NotSigned *Fix:* Resolve gap described in output and re-run.
- **CHK-SIGN-02** (`SIGN-02`, Tier 1, **FAIL**): releases/BulkWarrantyChecker-0.1.0.msi: no RFC 3161 TimeStamperCertificate (NotSigned); releases/BulkWarrantyChecker-0.1.0-Setup.exe: no RFC 3161 TimeStamperCertificate (NotSigned); dist/WarrantyChecker/WarrantyChecker.exe: no RFC 3161 TimeStamperCertificate (NotSigned) *Fix:* Resolve gap described in output and re-run.
- **CHK-SIGN-03** (`SIGN-03`, Tier 1, **FAIL**): security/config.json publisher is 'UNKNOWN' (legal publisher name not configured); releases/BulkWarrantyChecker-0.1.0.msi: no SignerCertificate (NotSigned); releases/BulkWarrantyChecker-0.1.0-Setup.exe: no SignerCertificate (NotSigned); dist/WarrantyChecker/WarrantyChecker.exe: no SignerCertificate (NotSigned) *Fix:* Resolve gap described in output and re-run.
- **CHK-SIGN-06** (`SIGN-06`, Tier 1, **FAIL**): releases/BulkWarrantyChecker-0.1.0.msi: installer signature Status=NotSigned; releases/BulkWarrantyChecker-0.1.0-Setup.exe: installer signature Status=NotSigned; Unsigned 1st-party inner PEs: dist/WarrantyChecker/WarrantyChecker.exe; 19 inner _internal/ PEs are unsigned/invalid *Fix:* Resolve gap described in output and re-run.
- **CHK-SIGN-07** (`SIGN-07`, Tier 2, **FAIL**): releases/BulkWarrantyChecker-0.1.0.msi: unsigned (no SignerCertificate); releases/BulkWarrantyChecker-0.1.0-Setup.exe: unsigned (no SignerCertificate); dist/WarrantyChecker/WarrantyChecker.exe: unsigned (no SignerCertificate) *Fix:* Resolve gap described in output and re-run.
- **CHK-BIN-02** (`BIN-02`, Tier 1, **FAIL**): Missing GUARD_CF: 1st-party 1/2 PASS (1 FAIL); 3rd-party 19/46 PASS (27 FAIL). Sample: releases/BulkWarrantyChecker-0.1.0-Setup.exe (first_party/x86), dist/WarrantyChecker/_internal/_asyncio.pyd (third_party/x64), dist/WarrantyChecker/_internal/_bz2.pyd (third_party/x64), dist/WarrantyChecker/_internal/_ctypes.pyd (third_party/x64), dist/WarrantyChecker/_internal/_decimal.pyd (third_party/x64), dist/WarrantyChecker/_internal/_hashlib.pyd (third_party/x64) *Fix:* Resolve gap described in output and re-run.
- **CHK-BIN-04** (`BIN-04`, Tier 2, **NOT RUN**): binskim not installed in PATH or standard directories *Fix:* Install required tool / supply required evidence and re-run.
- **CHK-SDEV-01** (`SDEV-01`, Tier 1, **NOT RUN**): gitleaks not installed in PATH or standard directories *Fix:* Install required tool / supply required evidence and re-run.
- **CHK-SDEV-02** (`SDEV-02`, Tier 1, **NOT RUN**): semgrep not installed in PATH or standard directories *Fix:* Install required tool / supply required evidence and re-run.
- **CHK-SDEV-03** (`SDEV-03`, Tier 2, **NOT RUN**): gh CLI not installed in PATH or standard directories *Fix:* Install required tool / supply required evidence and re-run.
- **CHK-SDEV-04** (`SDEV-04`, Tier 2, **FAIL**): private security contact channel is TBD/UNKNOWN or missing *Fix:* Resolve gap described in output and re-run.
- **CHK-DEP-02** (`DEP-02`, Tier 1, **NOT RUN**): Missing vulnerability scanner(s): osv-scanner, pip-audit *Fix:* Install required tool / supply required evidence and re-run.
- **CHK-DEP-03** (`DEP-03`, Tier 1, **NOT RUN**): Missing SBOM tool(s): syft, cyclonedx *Fix:* Install required tool / supply required evidence and re-run.
- **CHK-DEP-04** (`DEP-04`, Tier 2, **NOT RUN**): trivy not installed in PATH or standard directories (also note: repo LICENSE file missing / product license is 'UNKNOWN') *Fix:* Install required tool / supply required evidence and re-run.
- **CHK-BLD-01** (`BLD-01`, Tier 1, **FAIL**): Workflow rules verified, but current run/artifacts are local (not a CI tagged build on refs/tags/*) *Fix:* Resolve gap described in output and re-run.
- **CHK-BLD-02** (`BLD-02`, Tier 1, **NOT RUN**): gh CLI not installed for attestation verification *Fix:* Install required tool / supply required evidence and re-run.
- **CHK-BLD-04** (`BLD-04`, Tier 2, **NOT RUN**): Dual clean-runner unsigned build hash manifests (repro-build-1.sha256, repro-build-2.sha256) not present *Fix:* Install required tool / supply required evidence and re-run.
- **CHK-PKG-01** (`PKG-01`, Tier 1, **NOT RUN**): Clean VM/Sandbox silent install evidence not present at security/evidence/0.1.0/pkg-vm/install.log (local dev-host installer/qa_logs exist, but clean VM/Sandbox evidence is required) *Fix:* Install required tool / supply required evidence and re-run.
- **CHK-PKG-02** (`PKG-02`, Tier 1, **NOT RUN**): Clean VM/Sandbox pre/post-uninstall snapshot diff not present at security/evidence/0.1.0/pkg-vm/uninstall-diff.txt *Fix:* Install required tool / supply required evidence and re-run.
- **CHK-PKG-03** (`PKG-03`, Tier 1, **NOT RUN**): Installer file-manifest diff & outbound network capture not present at security/evidence/0.1.0/pkg-vm/install-network-and-files.txt *Fix:* Install required tool / supply required evidence and re-run.
- **CHK-PKG-04** (`PKG-04`, Tier 1, **NOT RUN**): App not currently installed at 'C:\Program Files\Bulk Warranty Checker' and no clean-VM icacls capture present *Fix:* Install required tool / supply required evidence and re-run.
- **CHK-PKG-06** (`PKG-06`, Tier 2, **NOT RUN**): msival2.exe / darice.cub (Windows SDK) not installed *Fix:* Install required tool / supply required evidence and re-run.
- **CHK-PKG-08** (`PKG-08`, Tier 2, **NOT RUN**): Upgrade N -> N+1 test evidence not present at security/evidence/0.1.0/pkg-vm/upgrade-n-to-n1.log *Fix:* Install required tool / supply required evidence and re-run.
- **CHK-RUN-01** (`RUN-01`, Tier 1, **NOT RUN**): gitleaks not installed to scan extracted build payload *Fix:* Install required tool / supply required evidence and re-run.
- **CHK-RUN-03** (`RUN-03`, Tier 2, **NOT RUN**): No runtime warranty_checker.log found (run app main flows with debug logging off and on, then capture logs) *Fix:* Install required tool / supply required evidence and re-run.
- **CHK-RUN-04** (`RUN-04`, Tier 2, **NOT RUN**): Per-user runtime data directory 'C:\Users\Administrator\AppData\Local\Bulk Warranty Checker' does not exist yet *Fix:* Install required tool / supply required evidence and re-run.
- **CHK-RUN-05** (`RUN-05`, Tier 2, **NOT RUN**): Standard (non-admin) user runtime execution test not recorded at security/evidence/0.1.0/run-05-standard-user.json *Fix:* Install required tool / supply required evidence and re-run.
- **CHK-MAL-01** (`MAL-01`, Tier 1, **NOT RUN**): MpCmdRun.exe failed with hr=0x80004005 (WinDefend service is Stopped; Defender scanning disabled on host) *Fix:* Install required tool / supply required evidence and re-run.
- **CHK-DIST-01** (`DIST-01`, Tier 1, **FAIL**): Exception: The remote server returned an error: (404) Not Found. *Fix:* Resolve gap described in output and re-run.
- **CHK-DIST-02** (`DIST-02`, Tier 1, **FAIL**): Exception: The request was aborted: The connection was closed unexpectedly. *Fix:* Resolve gap described in output and re-run.

## Waivers in effect
None.

## Artifacts and hashes
| Name | SHA-256 | Signer | Timestamp |
|---|---|---|---|
| releases/BulkWarrantyChecker-0.1.0.msi | `06855c8a7db8b3a5df1c96e1487a6b9f3c609e43655c449762507529615669b0` | NotSigned (NotSigned) | None |
| releases/BulkWarrantyChecker-0.1.0-Setup.exe | `0f27692d28ec2b08f5398f546c23879c163ad811aeab2459f34b28d861f25b0c` | NotSigned (NotSigned) | None |
| releases/BulkWarrantyChecker-0.1.0-Portable.zip | `57bb83d8918260455db68f6cabfbd07436c7da864097c20c23ece9a71739898b` | N/A (archive) | N/A |
| dist/WarrantyChecker/WarrantyChecker.exe | `67fc05ffdc7cf92a4cc4c1848cad9c3ab416e315131dc82d1c7781c0438776ff` | NotSigned (NotSigned) | None |
