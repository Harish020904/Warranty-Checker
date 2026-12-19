# State & Storage Architecture

Bulk Warranty Checker uses local filesystem storage rather than an external database.

## 1. Runtime Data Directory Resolution (`core/logger.py`)

`get_data_dir()` selects where `warranty_checker.log`, `warranty_checkpoint.json`, and optional per-user `config\vendors.json` overrides live:

1. If `WARRANTY_CHECKER_DATA_DIR` is set, use that directory.
2. Otherwise inspect `get_app_dir()` (the folder containing `WarrantyChecker.exe` when frozen, or CWD from source):
   - If `get_app_dir()` is **outside** `%ProgramFiles%`, `%ProgramFiles(x86)%`, `%ProgramW6432%` **and** passes an actual temp-file write probe (`_is_dir_writable()`), keep data next to `WarrantyChecker.exe` (**Portable Mode**).
   - If installed under `Program Files` or read-only, redirect runtime data to `%LOCALAPPDATA%\Bulk Warranty Checker\` (**Standard-User Installed Mode**).

## 2. Checkpoint Persistence (`core/checkpoint.py`)

- **File:** `warranty_checkpoint.json` (UTF-8 JSON).
- **Root schema:**
  - `version`: integer (`1`).
  - `sources`: map keyed by `os.path.normcase(str(Path(source_csv).resolve()))` so multiple CSV batches never collide.
- **Per-source schema:**
  - `updated_at`: UTC ISO-8601 timestamp.
  - `results`: map keyed by `<CanonicalBrand>::<SERIAL>` (`Dell::ZZZZZZZ`), storing `serial_number`, `brand`, `warranty_start`, `warranty_end`, `status`, `error`, `saved_at`.
- **Resumption semantics:** Completed keys in `COMPLETED_STATUSES` (`OK`, `NOT FOUND`, `INVALID SERIAL FORMAT`, `PRODUCT ID NOT AVAILABLE`, `CAPTCHA SKIPPED`, `MANUAL CHECK NEEDED`) are skipped on resume; **`ERROR`** rows are automatically retried.
- **Crash-safe atomic write:** `CheckpointManager.save()` writes to a temporary file via `tempfile.mkstemp(..., dir=path.parent)` and commits via `os.replace()`.

## 3. CSV Output Expansion (`core/csv_io.py`)

Duplicate serial rows and comma-split cells in the input CSV are deduplicated once per lookup (`get_unique_lookup_rows`), then expanded back to preserve every original input row in `<input_stem>_warranty_results.csv`.
