# Contributing to Bulk Warranty Checker

Thank you for helping improve Bulk Warranty Checker. Before opening a pull request:

1. **Review Product Intent & Security Gate:** Read [docs/PRODUCT_INTENT.md](docs/PRODUCT_INTENT.md) and [AGENTS.md](AGENTS.md) so changes match architectural boundaries and non-goals.
2. **Preserve Layer Isolation:** Keep `core/`, `vendors/`, and `runner/` completely free of `tkinter` or GUI imports (enforced by AST tests in `tests/test_runner.py`).
3. **Use Hash-Pinned Dependencies:** Install via `python -m pip install --require-hashes -r requirements-dev.txt` (never add unpinned dependencies without hashes).
4. **Run Tests & Verification:**
   ```powershell
   $env:SKIP_LIVE_VENDOR_TESTS="1"
   python -m unittest discover -s tests -v
   ```
   Before any release or installer change, update `VERSION`, `core/__init__.py`, and `CHANGELOG.md` following Semantic Versioning (`MAJOR.MINOR.PATCH`, tag `vMAJOR.MINOR.PATCH`), and run:
   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\security-check.ps1 -Version "0.1.0" -ArtifactDir "releases" -Tier "all"
   ```
5. **Update Documentation in the Same Task:** Update matching docs under `docs/`, `README.md`, `.env.example`, and `CHANGELOG.md` whenever behavior, commands, environment variables, or dependencies change.
6. **Never Commit Secrets or Build Outputs:** Never commit `.env`, `.pfx`/`.p12`/private keys, runtime `.log` files, `warranty_checkpoint.json`, `build/`, `dist/`, or `releases/` artifacts.
