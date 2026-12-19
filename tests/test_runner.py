"""Tests for UI-agnostic WarrantyRunner, checkpoint resume, circuit-breaker, and Tkinter UI."""

from __future__ import annotations

import ast
import codecs
import csv
from pathlib import Path
import tempfile
import threading
import tkinter as tk
import unittest
from unittest.mock import patch

from core.checkpoint import CheckpointManager
from core.config_loader import DEFAULT_CONFIG
from core.logger import close_logger, get_logger
from core.models import (
    OUTPUT_COLUMNS,
    STATUS_CAPTCHA_SKIPPED,
    STATUS_ERROR,
    STATUS_INVALID_SERIAL_FORMAT,
    STATUS_MANUAL_CHECK_NEEDED,
    STATUS_NOT_FOUND,
    STATUS_OK,
    CaptchaAction,
    LookupResult,
)
from runner.runner import (
    PlaywrightChromiumSession,
    RunControl,
    WarrantyRunner,
    _normalize_browser_channel,
    build_default_output_path,
    configure_playwright_browsers_path,
)
from ui.app import WarrantyCheckerApp
from vendors.base import VendorAdapter


class _FakeSession:
    """Tracks page reuse per vendor and clean shutdown without opening Chromium."""

    def __init__(self) -> None:
        self.pages: dict[str, object] = {}
        self.closed = False

    def get_page(self, brand: str) -> object:
        if brand not in self.pages:
            self.pages[brand] = object()
        return self.pages[brand]

    def close(self) -> None:
        self.closed = True


class _StubAdapter(VendorAdapter):
    def __init__(self, brand: str, fn) -> None:
        self.brand = brand
        self._fn = fn

    def lookup(self, serial, page, config, captcha_handler=None, logger=None):
        return self._fn(serial, page, config, captcha_handler, logger)


class TestRunnerIsolationAndOrchestration(unittest.TestCase):
    def test_runner_core_vendors_have_no_tkinter_imports(self) -> None:
        repo_root = Path(__file__).resolve().parent.parent
        for folder in ("core", "vendors", "runner"):
            for py_file in (repo_root / folder).glob("*.py"):
                tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
                for node in ast.walk(tree):
                    if isinstance(node, ast.Import):
                        for alias in node.names:
                            self.assertFalse(
                                alias.name.startswith("tkinter"),
                                f"{py_file} imports GUI module {alias.name}",
                            )
                    elif isinstance(node, ast.ImportFrom) and node.module:
                        self.assertFalse(
                            node.module.startswith("tkinter"),
                            f"{py_file} imports GUI module {node.module}",
                        )

    def test_dedup_messy_csv_delay_and_bom_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            input_csv = tmp_dir / "fleet.csv"
            with input_csv.open("w", encoding="utf-8", newline="") as f:
                w = csv.writer(f)
                w.writerow(["Index", "Serial Number", "Brand"])
                w.writerow(["1", "ABC1234", "DELL INDIA PVT. LTD"])
                w.writerow(["2", "MP2999DM,SVR006WQV", ""])
                w.writerow(["3", "SC/19-20/064906", ""])
                w.writerow(["4", "ABC1234", "Dell"])  # duplicate

            ckpt = CheckpointManager(base_dir=tmp_dir)
            logger = get_logger(name="test_runner_dedup", base_dir=tmp_dir)
            session = _FakeSession()
            calls: list[tuple[str, str, int]] = []
            events = []

            def dell_fn(serial, page, config, captcha_handler, _log):
                calls.append(("Dell", serial, id(page)))
                return LookupResult(
                    serial_number=serial,
                    brand="Dell",
                    warranty_start="2023-01-01",
                    warranty_end="2026-01-01",
                    status=STATUS_OK,
                )

            def lenovo_fn(serial, page, config, captcha_handler, _log):
                calls.append(("Lenovo", serial, id(page)))
                return LookupResult(
                    serial_number=serial,
                    brand="Lenovo",
                    warranty_start="",
                    warranty_end="2027-03-04",
                    status=STATUS_OK,
                )

            adapters = {
                "Dell": _StubAdapter("Dell", dell_fn),
                "Lenovo": _StubAdapter("Lenovo", lenovo_fn),
            }

            cfg = dict(DEFAULT_CONFIG)
            cfg["min_delay_sec"] = 0
            cfg["max_delay_sec"] = 0

            runner = WarrantyRunner(
                config=cfg,
                checkpoint_manager=ckpt,
                logger=logger,
                progress_callback=events.append,
                session_factory=lambda _c, _l: session,
            )

            try:
                with patch("runner.runner.has_adapter", side_effect=lambda b: b in adapters), patch(
                    "runner.runner.get_adapter", side_effect=lambda b: adapters[b]
                ):
                    summary = runner.run(input_csv=input_csv, output_dir=tmp_dir)
            finally:
                close_logger(logger)

            self.assertTrue(session.closed)
            # Only 2 unique lookups performed despite 5 expanded output rows
            self.assertEqual([(c[0], c[1]) for c in calls], [("Dell", "ABC1234"), ("Lenovo", "MP2999DM")])
            self.assertEqual(summary.total_rows, 5)
            self.assertEqual(summary.unique_lookups, 2)
            self.assertEqual(summary.output_csv, build_default_output_path(input_csv, tmp_dir))
            self.assertTrue(summary.output_csv.read_bytes().startswith(codecs.BOM_UTF8))

            with summary.output_csv.open("r", encoding="utf-8-sig", newline="") as f:
                rows = list(csv.reader(f))
            self.assertEqual(tuple(rows[0]), OUTPUT_COLUMNS)
            self.assertEqual(len(rows), 6)  # header + 5 data rows
            self.assertEqual(rows[1], ["ABC1234", "Dell", "01-01-2023", "01-01-2026", "OK", ""])
            self.assertEqual(rows[2], ["MP2999DM", "Lenovo", "", "04-03-2027", "OK", "start date not shown by vendor"])
            self.assertEqual(rows[3][4], STATUS_MANUAL_CHECK_NEEDED)
            self.assertEqual(rows[4][4], STATUS_INVALID_SERIAL_FORMAT)
            self.assertEqual(rows[5], ["ABC1234", "Dell", "01-01-2023", "01-01-2026", "OK", ""])

    def test_stop_and_resume_skips_completed_and_retries_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            input_csv = tmp_dir / "resume_test.csv"
            with input_csv.open("w", encoding="utf-8", newline="") as f:
                w = csv.writer(f)
                w.writerow(["Serial Number", "Brand"])
                w.writerow(["TAG0001", "Dell"])
                w.writerow(["TAG0002", "Dell"])
                w.writerow(["TAG0003", "Dell"])

            ckpt = CheckpointManager(base_dir=tmp_dir)
            ctrl = RunControl()
            seen_first: list[str] = []

            def adapter_first(serial, page, config, captcha_handler, _log):
                seen_first.append(serial)
                if serial == "TAG0001":
                    return LookupResult(
                        serial_number=serial,
                        brand="Dell",
                        warranty_start="2024-01-01",
                        warranty_end="2027-01-01",
                        status=STATUS_OK,
                    )
                # Simulate transient error on TAG0002 then user clicks Stop
                ctrl.stop()
                return LookupResult(
                    serial_number=serial,
                    brand="Dell",
                    status=STATUS_ERROR,
                    error="Transient 503",
                )

            cfg = dict(DEFAULT_CONFIG)
            cfg["min_delay_sec"] = 0
            cfg["max_delay_sec"] = 0

            runner1 = WarrantyRunner(
                config=cfg,
                checkpoint_manager=ckpt,
                session_factory=lambda _c, _l: _FakeSession(),
            )
            stub1 = _StubAdapter("Dell", adapter_first)
            with patch("runner.runner.has_adapter", return_value=True), patch(
                "runner.runner.get_adapter", return_value=stub1
            ):
                summary1 = runner1.run(input_csv=input_csv, output_dir=tmp_dir, control=ctrl)

            self.assertEqual(seen_first, ["TAG0001", "TAG0002"])
            self.assertTrue(summary1.stopped_early)
            self.assertEqual(summary1.results[0].status, STATUS_OK)
            self.assertEqual(summary1.results[1].status, STATUS_ERROR)
            self.assertEqual(summary1.results[2].status, STATUS_MANUAL_CHECK_NEEDED)

            # Second run resumes: TAG0001 skipped, TAG0002 (ERROR) and TAG0003 run!
            seen_second: list[str] = []

            def adapter_second(serial, page, config, captcha_handler, _log):
                seen_second.append(serial)
                return LookupResult(
                    serial_number=serial,
                    brand="Dell",
                    warranty_start="2024-02-01",
                    warranty_end="2027-02-01",
                    status=STATUS_OK if serial == "TAG0002" else STATUS_NOT_FOUND,
                    error="" if serial == "TAG0002" else "Not registered",
                )

            runner2 = WarrantyRunner(
                config=cfg,
                checkpoint_manager=CheckpointManager(base_dir=tmp_dir),
                session_factory=lambda _c, _l: _FakeSession(),
            )
            stub2 = _StubAdapter("Dell", adapter_second)
            with patch("runner.runner.has_adapter", return_value=True), patch(
                "runner.runner.get_adapter", return_value=stub2
            ):
                summary2 = runner2.run(input_csv=input_csv, output_dir=tmp_dir, resume=True)

            self.assertEqual(seen_second, ["TAG0002", "TAG0003"])
            self.assertFalse(summary2.stopped_early)
            self.assertEqual(summary2.resumed_count, 1)
            self.assertEqual(
                [r.status for r in summary2.results],
                [STATUS_OK, STATUS_OK, STATUS_NOT_FOUND],
            )

    def test_circuit_breaker_stops_failing_vendor_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            input_csv = tmp_dir / "cb.csv"
            with input_csv.open("w", encoding="utf-8", newline="") as f:
                w = csv.writer(f)
                w.writerow(["Serial Number", "Brand"])
                w.writerow(["DELL001", "Dell"])
                w.writerow(["DELL002", "Dell"])
                w.writerow(["DELL003", "Dell"])
                w.writerow(["LEN00001", "Lenovo"])

            ckpt = CheckpointManager(base_dir=tmp_dir)
            seen: list[str] = []

            def dell_fail(serial, page, config, captcha_handler, _log):
                seen.append(serial)
                return LookupResult(serial_number=serial, brand="Dell", status=STATUS_ERROR, error="Blocked 403")

            def lenovo_ok(serial, page, config, captcha_handler, _log):
                seen.append(serial)
                return LookupResult(
                    serial_number=serial,
                    brand="Lenovo",
                    warranty_start="2023-01-01",
                    warranty_end="2026-01-01",
                    status=STATUS_OK,
                )

            adapters = {
                "Dell": _StubAdapter("Dell", dell_fail),
                "Lenovo": _StubAdapter("Lenovo", lenovo_ok),
            }
            cfg = dict(DEFAULT_CONFIG)
            cfg["min_delay_sec"] = 0
            cfg["max_delay_sec"] = 0
            cfg["consecutive_failure_limit"] = 2

            runner = WarrantyRunner(
                config=cfg,
                checkpoint_manager=ckpt,
                session_factory=lambda _c, _l: _FakeSession(),
            )
            with patch("runner.runner.has_adapter", side_effect=lambda b: b in adapters), patch(
                "runner.runner.get_adapter", side_effect=lambda b: adapters[b]
            ):
                summary = runner.run(input_csv=input_csv, output_dir=tmp_dir)

            # DELL003 was skipped by circuit breaker; Lenovo still ran
            self.assertEqual(seen, ["DELL001", "DELL002", "LEN00001"])
            self.assertEqual(
                [r.status for r in summary.results],
                [STATUS_ERROR, STATUS_ERROR, STATUS_MANUAL_CHECK_NEEDED, STATUS_OK],
            )
            self.assertIn("2 consecutive failures", summary.results[2].error)

    def test_captcha_handler_skip_forwarding(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            input_csv = tmp_dir / "cap.csv"
            input_csv.write_text("Serial Number,Brand\nTAGCAP1,Dell\n", encoding="utf-8")

            def dell_cap(serial, page, config, captcha_handler, _log):
                action = captcha_handler("Dell", serial, "Solve puzzle")
                if action == CaptchaAction.SKIP:
                    return LookupResult(
                        serial_number=serial,
                        brand="Dell",
                        status=STATUS_CAPTCHA_SKIPPED,
                        error="Skipped by user",
                    )
                return LookupResult(serial_number=serial, brand="Dell", status=STATUS_OK, warranty_end="2026-12-31")

            cfg = dict(DEFAULT_CONFIG)
            cfg["min_delay_sec"] = 0
            cfg["max_delay_sec"] = 0
            runner = WarrantyRunner(
                config=cfg,
                checkpoint_manager=CheckpointManager(base_dir=tmp_dir),
                captcha_handler=lambda _b, _s, _m: CaptchaAction.SKIP,
                session_factory=lambda _c, _l: _FakeSession(),
            )
            with patch("runner.runner.has_adapter", return_value=True), patch(
                "runner.runner.get_adapter", return_value=_StubAdapter("Dell", dell_cap)
            ):
                summary = runner.run(input_csv=input_csv, output_dir=tmp_dir)
            self.assertEqual(summary.results[0].status, STATUS_CAPTCHA_SKIPPED)


class TestTkinterGuiSmoke(unittest.TestCase):
    def test_app_preview_and_captcha_bridge(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            csv_path = tmp_dir / "sample.csv"
            csv_path.write_text("Serial Number,Brand\n8X4K2P1,Dell\nSC/19-20/064906,\n", encoding="utf-8")

            root = tk.Tk()
            root.withdraw()
            try:
                app = WarrantyCheckerApp(
                    root=root,
                    config=DEFAULT_CONFIG,
                    checkpoint_manager=CheckpointManager(base_dir=tmp_dir),
                )
                app.csv_var.set(str(csv_path))
                app.out_dir_var.set(str(tmp_dir))
                app._refresh_preview()

                self.assertEqual(len(app.tree.get_children()), 2)
                self.assertEqual(app.counter_vars["TOTAL"].get(), "2")
                self.assertEqual(app.counter_vars[STATUS_INVALID_SERIAL_FORMAT].get(), "1")

                # Test CAPTCHA worker bridge without blocking indefinitely
                ctrl = RunControl()
                ctrl.stop()
                app._run_control = ctrl
                self.assertEqual(
                    app._worker_captcha_handler("Dell", "8X4K2P1", "Verify"),
                    CaptchaAction.SKIP,
                )
            finally:
                root.destroy()


class TestChromiumSessionConfig(unittest.TestCase):
    def test_chromium_channel_normalization_and_browsers_path(self) -> None:
        self.assertIsNone(_normalize_browser_channel(""))
        self.assertIsNone(_normalize_browser_channel("chromium"))
        self.assertIsNone(_normalize_browser_channel(None))
        self.assertEqual(_normalize_browser_channel("chrome"), "chrome")

        sess = PlaywrightChromiumSession(channel="chromium", headless=False)
        self.assertIsNone(sess._channel)

        with tempfile.TemporaryDirectory() as tmp:
            app_dir = Path(tmp)
            browsers_dir = app_dir / "ms-playwright"
            (browsers_dir / "chromium-1255").mkdir(parents=True)
            with patch("runner.runner.get_app_dir", return_value=app_dir), patch.dict(
                "os.environ", {"PLAYWRIGHT_BROWSERS_PATH": ""}, clear=False
            ):
                found = configure_playwright_browsers_path()
                self.assertEqual(found, browsers_dir)


if __name__ == "__main__":
    unittest.main(verbosity=2)
