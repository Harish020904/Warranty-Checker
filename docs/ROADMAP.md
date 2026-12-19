# Roadmap & Open Decisions

## Near-Term Security Milestones (`L0 -> L1/L2`)

1. **Maintainer Identity & Signing Custody (`SIGN-01..07`, `SDEV-04`, `DEP-04`, `DIST-01..02`):**
   - Configure legal publisher name (`CN`/`O`) in `security/config.json`, add repository `LICENSE`, add private vulnerability contact in `SECURITY.md`, and complete tagged GitHub Releases (`v0.1.0`).
   - Integrate cloud/HSM code signing with RFC 3161 timestamping in `.github/workflows/security.yml` under protected `release` environment.
2. **CI Scanner & SBOM Execution (`CHK-BIN-04`, `SDEV-01..03`, `DEP-02..04`, `BLD-02`):**
   - Enable branch protection & protected `release` environment on GitHub (`Harish020904/Warranty-Checker`), run `gitleaks`, `semgrep`, `pip-audit`, `osv-scanner`, `syft`, `trivy`, and `binskim` on hosted runners, and verify published release checksums via `gh attestation verify`.
3. **Clean Windows 11 VM & Defender Evidence (`CHK-PKG-01..08`, `MAL-01..02`, `RUN-03..05`):**
   - Run `msival2.exe` / `darice.cub` ICE validation, clean Windows 11 VM snapshot install/upgrade (`N -> N+1`)/uninstall diffs, standard-user execution capture, `WinDefend` scan (`CHK-MAL-01`), and SmartScreen screenshots (`CHK-MAL-02`).

## Product Validation & Future Enhancements

- **Real Fleet Serial Validation:** Populate `tests/my_serials.csv` with additional live serials across all 5 vendors (especially solved Apple CAPTCHA flow and multi-region Acer units) to refine `core/serial_classifier.py`.
- **Optional Localhost Web UI:** Build a local web frontend backed directly by `runner/runner.py` (`WarrantyRunner`), keeping zero vendor/lookup duplication as specified in [PRODUCT_INTENT.md](PRODUCT_INTENT.md).
