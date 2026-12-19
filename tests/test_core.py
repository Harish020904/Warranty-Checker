"""Comprehensive tests for Step 1 core modules, config, and VendorAdapter contract."""

from __future__ import annotations

import codecs
import csv
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from core.brand_detect import (
    detect_brand,
    detect_brand_with_scores,
    normalize_brand,
    retrain_brand_classifier,
)
from core.checkpoint import CheckpointManager
from core.config_loader import get_vendor_config, load_config, resolve_config_path
from core.csv_io import (
    MAX_CSV_SIZE_BYTES,
    expand_results_for_rows,
    get_unique_lookup_rows,
    load_devices_from_csv,
    validate_serial_format,
    write_results_csv,
)
from core.dates import normalize_date, parse_date
from core.logger import close_logger, get_app_dir, get_data_dir, get_logger
from core.models import (
    OUTPUT_COLUMNS,
    START_DATE_MISSING_MSG,
    STATUS_CAPTCHA_SKIPPED,
    STATUS_ERROR,
    STATUS_INVALID_SERIAL_FORMAT,
    STATUS_MANUAL_CHECK_NEEDED,
    STATUS_NOT_FOUND,
    STATUS_OK,
    STATUS_PRODUCT_ID_NOT_AVAILABLE,
    UNKNOWN_BRAND,
    VALID_STATUSES,
    CaptchaAction,
    DeviceRow,
    LookupResult,
)
from vendors import (
    AcerAdapter,
    AppleAdapter,
    CaptchaHandler,
    DellAdapter,
    HPAdapter,
    LenovoAdapter,
    VendorAdapter,
    get_adapter,
    has_adapter,
    list_registered_brands,
)


class DummyVendorAdapter(VendorAdapter):
    """Test adapter verifying the GUI-decoupled VendorAdapter contract."""

    brand = "Dell"

    def lookup(self, serial, page, config, captcha_handler=None, logger=None):
        self.log_info(logger, f"Looking up {serial}")
        if serial == "CAPTCHA1":
            action = self.request_captcha_action(serial, captcha_handler)
            if action == CaptchaAction.SKIP:
                return self.build_result(
                    serial,
                    STATUS_CAPTCHA_SKIPPED,
                    error="User skipped CAPTCHA",
                )
        if serial == "ENDONLY":
            return self.build_result(
                serial,
                STATUS_OK,
                warranty_start="",
                warranty_end="03/04/2027",
                date_hint=config.get("date_format") or "MDY",
            )
        return self.build_result(
            serial,
            STATUS_OK,
            warranty_start="2024-01-15",
            warranty_end="2027-01-14",
        )


class TestDates(unittest.TestCase):
    def test_supported_formats_to_dd_mm_yyyy(self) -> None:
        self.assertEqual(normalize_date("2025-03-15"), "15-03-2025")
        self.assertEqual(normalize_date("15-03-2025"), "15-03-2025")
        self.assertEqual(normalize_date("15/03/2025"), "15-03-2025")
        self.assertEqual(normalize_date("03/25/2025"), "25-03-2025")
        self.assertEqual(normalize_date("03/04/2025", date_hint="MM/DD/YYYY"), "04-03-2025")
        self.assertEqual(normalize_date("03/04/2025", date_hint="DD/MM/YYYY"), "03-04-2025")
        self.assertEqual(normalize_date("5 Mar 2025"), "05-03-2025")
        self.assertEqual(normalize_date("Mar 5, 2025"), "05-03-2025")
        self.assertEqual(normalize_date("December 31, 2026"), "31-12-2026")
        self.assertEqual(normalize_date("2026-07-09T14:30:00Z"), "09-07-2026")
        self.assertEqual(normalize_date("2026-07-09T14:30:00.500+05:30"), "09-07-2026")

    def test_blank_and_unparseable_never_guess(self) -> None:
        for bad in ("", "   ", None, "N/A", "-", "March 2025", "2025", "31-02-2025", "2025-15-03", "TBD"):
            self.assertEqual(normalize_date(bad), "")
            self.assertIsNone(parse_date(bad))


class TestBrandDetectAndNormalize(unittest.TestCase):
    def test_normalize_brand_suffixes(self) -> None:
        self.assertEqual(normalize_brand("DELL INDIA PVT. LTD"), ("Dell", True))
        self.assertEqual(normalize_brand("Dell India Pvt. Ltd."), ("Dell", True))
        self.assertEqual(normalize_brand("HEWLETT-PACKARD"), ("HP", True))
        self.assertEqual(normalize_brand("HEWLETT PACKARD INDIA PRIVATE LIMITED"), ("HP", True))
        self.assertEqual(normalize_brand("HP INC."), ("HP", True))
        self.assertEqual(normalize_brand("LENOVO (INDIA) CORP."), ("Lenovo", True))
        self.assertEqual(normalize_brand("ACER TECHNOLOGIES CO."), ("Acer", True))
        self.assertEqual(normalize_brand("APPLE INC"), ("Apple", True))
        self.assertEqual(normalize_brand(""), ("", False))
        self.assertEqual(normalize_brand("N/A"), ("", False))
        self.assertEqual(normalize_brand("ASUS INDIA PVT. LTD"), ("ASUS", False))

    def test_detect_brand_heuristics(self) -> None:
        # Acer 20+ chars
        self.assertEqual(detect_brand("NXEF2SI001123456789012"), "Acer")
        self.assertEqual(detect_brand("UMABC123456789012345"), "Acer")
        # Dell 7 chars
        self.assertEqual(detect_brand("8X4K2P1"), "Dell")
        self.assertEqual(detect_brand("H123456"), "Dell")
        # Lenovo 8 chars
        self.assertEqual(detect_brand("PG050BBP"), "Lenovo")
        self.assertEqual(detect_brand("MP2999DM"), "Lenovo")
        self.assertEqual(detect_brand("PF1A2B3C"), "Lenovo")
        self.assertEqual(detect_brand("YL998877"), "Lenovo")
        # HP 10 chars (including 1N1/4CE/INA plant codes & low-letter-count variants)
        self.assertEqual(detect_brand("CND1234567"), "HP")
        self.assertEqual(detect_brand("5CG9876543"), "HP")
        self.assertEqual(detect_brand("MXL1122334"), "HP")
        self.assertEqual(detect_brand("CZC4455667"), "HP")
        self.assertEqual(detect_brand("CNF1234567"), "HP")
        self.assertEqual(detect_brand("1N13310617"), "HP")
        self.assertEqual(detect_brand("1N13380D44"), "HP")
        self.assertEqual(detect_brand("1N124608N2"), "HP")
        self.assertEqual(detect_brand("4CE422BH43"), "HP")
        self.assertEqual(detect_brand("INA729WJ7T"), "HP")
        self.assertEqual(detect_brand("X9Z422BH43"), "HP")  # unseen HP CCYWWSSSSS prefix
        # Apple 10-12 chars excluding HP/Lenovo/ambiguous cases
        self.assertEqual(detect_brand("C02CG123MD6R"), "Apple")
        self.assertEqual(detect_brand("K4T2P9X7L1"), "Apple")
        # Ambiguous / unknown cases -> UNKNOWN
        self.assertEqual(detect_brand("1234567890"), UNKNOWN_BRAND)
        self.assertEqual(detect_brand("ABCDEFGHIJ"), UNKNOWN_BRAND)
        self.assertEqual(detect_brand("ABOI123456"), UNKNOWN_BRAND)
        self.assertEqual(detect_brand("CNZ1234567"), UNKNOWN_BRAND)
        self.assertEqual(detect_brand("A123456789"), UNKNOWN_BRAND)
        self.assertEqual(detect_brand("1S20U90012"), UNKNOWN_BRAND)
        self.assertEqual(detect_brand("SVR006WQV"), UNKNOWN_BRAND)
        self.assertEqual(detect_brand("XY123456"), UNKNOWN_BRAND)
        self.assertEqual(detect_brand("UNKNOWN"), UNKNOWN_BRAND)

    def test_per_vendor_trained_classifier_scores_and_retrain(self) -> None:
        brand, scores = detect_brand_with_scores("1N13380D44")
        self.assertEqual(brand, "HP")
        self.assertGreater(scores["HP"], float("-inf"))
        self.assertEqual(scores["Apple"], float("-inf"))

        # Retraining one vendor adds its training features without breaking other vendors
        custom_clf = retrain_brand_classifier(
            {"HP": ["1N13310617", "4CE422BH43"], "Dell": ["16RJZL2", "BSTZ623"]}
        )
        b_hp, _ = detect_brand_with_scores("1N13310617", classifier=custom_clf)
        b_dell, _ = detect_brand_with_scores("16RJZL2", classifier=custom_clf)
        self.assertEqual(b_hp, "HP")
        self.assertEqual(b_dell, "Dell")


class TestModelsAndAdapter(unittest.TestCase):
    def test_allowed_statuses_and_start_date_missing_rule(self) -> None:
        self.assertEqual(
            VALID_STATUSES,
            {
                "OK",
                "PRODUCT ID NOT AVAILABLE",
                "NOT FOUND",
                "INVALID SERIAL FORMAT",
                "CAPTCHA SKIPPED",
                "MANUAL CHECK NEEDED",
                "ERROR",
            },
        )
        with self.assertRaises(ValueError):
            LookupResult(serial_number="ABC1234", brand="Dell", status="SUCCESS")

        end_only = LookupResult(
            serial_number="C02CG123MD6R",
            brand="Apple",
            warranty_start="",
            warranty_end="2026-12-31",
            status=STATUS_OK,
        )
        self.assertEqual(end_only.warranty_start, "")
        self.assertEqual(end_only.warranty_end, "31-12-2026")
        self.assertEqual(end_only.error, START_DATE_MISSING_MSG)

        # Non-OK status never keeps dates
        not_found = LookupResult(
            serial_number="ABC1234",
            brand="Dell",
            warranty_start="2024-01-01",
            warranty_end="2027-01-01",
            status=STATUS_NOT_FOUND,
            error="Not found",
        )
        self.assertEqual(not_found.warranty_start, "")
        self.assertEqual(not_found.warranty_end, "")

    def test_vendor_adapter_abstract_and_captcha_flow(self) -> None:
        with self.assertRaises(TypeError):
            VendorAdapter()  # type: ignore[abstract]

        adapter = DummyVendorAdapter()
        skip_handler: CaptchaHandler = lambda brand, serial, msg: CaptchaAction.SKIP
        cont_handler: CaptchaHandler = lambda brand, serial, msg: CaptchaAction.CONTINUE

        res_skip = adapter.lookup("CAPTCHA1", page=None, config={}, captcha_handler=skip_handler)
        self.assertEqual(res_skip.status, STATUS_CAPTCHA_SKIPPED)

        res_cont = adapter.lookup("CAPTCHA1", page=None, config={}, captcha_handler=cont_handler)
        self.assertEqual(res_cont.status, STATUS_OK)

        res_end = adapter.lookup("ENDONLY", page=None, config={"date_format": "MM/DD/YYYY"})
        self.assertEqual(res_end.warranty_start, "")
        self.assertEqual(res_end.warranty_end, "04-03-2027")
        self.assertEqual(res_end.error, START_DATE_MISSING_MSG)

    def test_vendor_registry_contract(self) -> None:
        registered = list_registered_brands()
        self.assertEqual(registered, ("Dell", "Lenovo", "HP", "Acer", "Apple"))

        self.assertTrue(has_adapter("Dell"))
        self.assertTrue(has_adapter("DELL INDIA PVT. LTD"))
        self.assertTrue(has_adapter("lenovo"))
        self.assertTrue(has_adapter("HP"))
        self.assertTrue(has_adapter("HEWLETT-PACKARD"))
        self.assertTrue(has_adapter("Acer"))
        self.assertTrue(has_adapter("APPLE INC"))
        self.assertFalse(has_adapter("ASUS"))
        self.assertFalse(has_adapter(""))

        dell_adapter = get_adapter("Dell")
        self.assertIsInstance(dell_adapter, DellAdapter)
        self.assertIsInstance(dell_adapter, VendorAdapter)

        lenovo_adapter = get_adapter("LENOVO INDIA PVT LTD")
        self.assertIsInstance(lenovo_adapter, LenovoAdapter)

        hp_adapter = get_adapter("HP INC.")
        self.assertIsInstance(hp_adapter, HPAdapter)
        self.assertIsInstance(hp_adapter, VendorAdapter)

        self.assertIsInstance(get_adapter("ACER TECHNOLOGIES CO."), AcerAdapter)
        self.assertIsInstance(get_adapter("Apple"), AppleAdapter)

        with self.assertRaises(ValueError):
            get_adapter("")
        with self.assertRaises(KeyError):
            get_adapter("ASUS")


class TestCsvIoAndDeduplication(unittest.TestCase):
    def test_messy_csv_cleaning_splitting_and_dedup_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            input_csv = tmp_dir / "devices.csv"
            output_csv = tmp_dir / "results.csv"

            rows = [
                ["Index", "  Serial Number  ", "Brand"],
                ["", "", ""],
                ["1", "  h123456  ", "DELL INDIA PVT. LTD"],
                ["2", "MP2999DM,SVR006WQV", ""],
                ["3", "SC/19-20/064906", "Dell"],
                ["4", "H123456", "Dell"],
                ["5", "XY123456", ""],
                ["6", "7654321", "ASUS INDIA PVT. LTD"],
                ["7", "   ", "HP"],
                ["8", "CND1234567", "HEWLETT-PACKARD"],
            ]
            with input_csv.open("w", encoding="utf-8", newline="") as f:
                csv.writer(f).writerows(rows)

            devices = load_devices_from_csv(input_csv)
            # Row 1 blank skipped, row 7 blank serial skipped, row 2 split into 2 => 8 rows
            self.assertEqual(len(devices), 8)

            self.assertEqual(devices[0].serial_number, "H123456")
            self.assertEqual(devices[0].brand, "Dell")
            self.assertTrue(devices[0].needs_lookup)

            # Comma-split MP2999DM,SVR006WQV
            self.assertEqual(devices[1].serial_number, "MP2999DM")
            self.assertEqual(devices[1].brand, "Lenovo")
            self.assertTrue(devices[1].needs_lookup)

            self.assertEqual(devices[2].serial_number, "SVR006WQV")
            self.assertEqual(devices[2].brand, UNKNOWN_BRAND)
            self.assertEqual(devices[2].precheck_status, STATUS_MANUAL_CHECK_NEEDED)
            self.assertFalse(devices[2].needs_lookup)

            # SC/19-20/064906 -> INVALID SERIAL FORMAT
            self.assertEqual(devices[3].serial_number, "SC/19-20/064906")
            self.assertEqual(devices[3].precheck_status, STATUS_INVALID_SERIAL_FORMAT)
            self.assertFalse(devices[3].needs_lookup)

            # Duplicate H123456
            self.assertEqual(devices[4].serial_number, "H123456")
            self.assertEqual(devices[4].brand, "Dell")

            # Ambiguous XY123456 -> UNKNOWN + MANUAL CHECK NEEDED
            self.assertEqual(devices[5].brand, UNKNOWN_BRAND)
            self.assertEqual(devices[5].precheck_status, STATUS_MANUAL_CHECK_NEEDED)

            # Unsupported brand ASUS -> MANUAL CHECK NEEDED
            self.assertEqual(devices[6].brand, "ASUS")
            self.assertEqual(devices[6].precheck_status, STATUS_MANUAL_CHECK_NEEDED)

            # HEWLETT-PACKARD -> HP
            self.assertEqual(devices[7].brand, "HP")
            self.assertTrue(devices[7].needs_lookup)

            # Deduplication: H123456 appears twice, so unique lookups = 3 (H123456, MP2999DM, CND1234567)
            unique = get_unique_lookup_rows(devices)
            self.assertEqual(
                [(d.brand, d.serial_number) for d in unique],
                [("Dell", "H123456"), ("Lenovo", "MP2999DM"), ("HP", "CND1234567")],
            )

            # Simulate vendor lookups once per unique serial
            lookup_map = {
                unique[0].lookup_key: LookupResult(
                    serial_number="H123456",
                    brand="Dell",
                    warranty_start="2023-05-01",
                    warranty_end="2026-04-30",
                    status=STATUS_OK,
                ),
                unique[1].lookup_key: LookupResult(
                    serial_number="MP2999DM",
                    brand="Lenovo",
                    warranty_start="",
                    warranty_end="15 Aug 2026",
                    status=STATUS_OK,
                ),
                unique[2].lookup_key: LookupResult(
                    serial_number="CND1234567",
                    brand="HP",
                    status=STATUS_PRODUCT_ID_NOT_AVAILABLE,
                    error="HP requires Product ID",
                ),
            }

            final_results = expand_results_for_rows(devices, lookup_map)
            self.assertEqual(len(final_results), 8)
            # Duplicate H123456 rows both received the copied lookup result
            self.assertEqual(final_results[0].warranty_start, "01-05-2023")
            self.assertEqual(final_results[4].warranty_start, "01-05-2023")
            self.assertEqual(final_results[4].warranty_end, "30-04-2026")
            self.assertEqual(final_results[1].error, START_DATE_MISSING_MSG)
            self.assertEqual(final_results[3].status, STATUS_INVALID_SERIAL_FORMAT)
            self.assertEqual(final_results[5].status, STATUS_MANUAL_CHECK_NEEDED)
            self.assertEqual(final_results[7].status, STATUS_PRODUCT_ID_NOT_AVAILABLE)

            write_results_csv(output_csv, final_results)
            raw_bytes = output_csv.read_bytes()
            self.assertTrue(raw_bytes.startswith(codecs.BOM_UTF8))

            with output_csv.open("r", encoding="utf-8-sig", newline="") as f:
                reader = csv.reader(f)
                header = next(reader)
                written_rows = list(reader)
            self.assertEqual(tuple(header), OUTPUT_COLUMNS)
            self.assertEqual(len(written_rows), 8)
            self.assertEqual(written_rows[0], ["H123456", "Dell", "01-05-2023", "30-04-2026", "OK", ""])
            self.assertEqual(written_rows[4], ["H123456", "Dell", "01-05-2023", "30-04-2026", "OK", ""])
            self.assertEqual(written_rows[1][5], START_DATE_MISSING_MSG)

    def test_csv_without_brand_column_and_index_rows_and_cp1252(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)

            # 1) Headerless index + serial (like "1,SN123")
            no_header_csv = tmp_dir / "index_serial.csv"
            no_header_csv.write_text("1,8X4K2P1,\n2,PG050BBP,\n", encoding="utf-8")
            devices = load_devices_from_csv(no_header_csv)
            self.assertEqual(len(devices), 2)
            self.assertEqual((devices[0].serial_number, devices[0].brand), ("8X4K2P1", "Dell"))
            self.assertEqual((devices[1].serial_number, devices[1].brand), ("PG050BBP", "Lenovo"))

            # 2) Unnamed index column + Serial Number header, cp1252 encoded
            cp1252_csv = tmp_dir / "cp1252.csv"
            content = ",Serial Number\n1,CND1234567\n2,C02CG123MD6R\n3,NXEF2SI001123456789012\n"
            # Include a cp1252-only byte in a blank/extra column to exercise cp1252 fallback
            cp1252_bytes = (",Serial Number,Note\n1,CND1234567,caf\xe9\n2,C02CG123MD6R,ok\n").encode("cp1252")
            cp1252_csv.write_bytes(cp1252_bytes)
            devices2 = load_devices_from_csv(cp1252_csv)
            self.assertEqual(len(devices2), 2)
            self.assertEqual(devices2[0].brand, "HP")
            self.assertEqual(devices2[1].brand, "Apple")

            # 3) Serial validation rejects slashes, backslashes, spaces, hyphens, implausible lengths
            for bad_sn in ("SC/19-20/064906", "AB\\12345", "AB 12345", "TAG-001", "123", "A" * 35):
                ok, _ = validate_serial_format(bad_sn)
                self.assertFalse(ok, f"Expected invalid format for {bad_sn!r}")

    def test_supplied_brand_overrides_heuristics(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "override.csv"
            # 8-char serial overridden as Dell
            csv_path.write_text("Serial Number,Brand\nCUSTOM88,Dell\n", encoding="utf-8")
            devices = load_devices_from_csv(csv_path)
            self.assertEqual(len(devices), 1)
            self.assertEqual(devices[0].brand, "Dell")
            self.assertTrue(devices[0].needs_lookup)

    def test_single_column_headerless_and_empty_csv(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            single_csv = tmp_dir / "single.csv"
            single_csv.write_text("H123456\nPG050BBP\n", encoding="utf-8")
            devices = load_devices_from_csv(single_csv)
            self.assertEqual([(d.serial_number, d.brand) for d in devices], [("H123456", "Dell"), ("PG050BBP", "Lenovo")])

            empty_csv = tmp_dir / "empty.csv"
            empty_csv.write_text("", encoding="utf-8")
            self.assertEqual(load_devices_from_csv(empty_csv), [])

            out_empty = tmp_dir / "out_empty.csv"
            write_results_csv(out_empty, [])
            self.assertTrue(out_empty.read_bytes().startswith(codecs.BOM_UTF8))
            self.assertEqual(
                out_empty.read_text(encoding="utf-8-sig").strip(),
                ",".join(OUTPUT_COLUMNS),
            )

    def test_load_devices_from_csv_enforces_size_limit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            big_csv = Path(tmp) / "oversized.csv"
            big_csv.write_text("Serial Number\nH123456\n", encoding="utf-8")

            with patch("core.csv_io.MAX_CSV_SIZE_BYTES", 10):
                with self.assertRaises(ValueError):
                    load_devices_from_csv(big_csv)

            fake_stat = type("StatResult", (), {"st_size": MAX_CSV_SIZE_BYTES + 1})()
            with patch.object(Path, "stat", return_value=fake_stat):
                with self.assertRaises(ValueError):
                    load_devices_from_csv(big_csv)

    def test_write_results_csv_neutralizes_formula_injection_on_brand_and_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_csv = Path(tmp) / "formula_safe.csv"
            # Bypass LookupResult.__post_init__ strip for \t and \r edge-case coverage via subclass/mutation
            tab_err = LookupResult(serial_number="H123456", brand="Dell", status=STATUS_ERROR, error="placeholder")
            tab_err.error = "\t=1+1"
            cr_err = LookupResult(serial_number="H123457", brand="Dell", status=STATUS_ERROR, error="placeholder")
            cr_err.error = "\r=1+1"

            rows = [
                LookupResult(
                    serial_number="H123458",
                    brand="=CMD|'/C calc'!A0",
                    status=STATUS_MANUAL_CHECK_NEEDED,
                    error="+SUM(1,1)",
                ),
                LookupResult(
                    serial_number="H123459",
                    brand="-evil",
                    status=STATUS_ERROR,
                    error="@HYPERLINK(\"https://example.com\")",
                ),
                tab_err,
                cr_err,
                LookupResult(
                    serial_number="H123460",
                    brand="Dell",
                    warranty_start="2024-01-15",
                    warranty_end="2027-01-14",
                    status=STATUS_OK,
                    error="",
                ),
            ]

            write_results_csv(out_csv, rows)
            with out_csv.open("r", encoding="utf-8-sig", newline="") as f:
                reader = csv.reader(f)
                next(reader)
                written = list(reader)

            self.assertEqual(written[0][0], "H123458")
            self.assertEqual(written[0][1], "'=CMD|'/C calc'!A0")
            self.assertEqual(written[0][5], "'+SUM(1,1)")
            self.assertEqual(written[1][1], "'-evil")
            self.assertEqual(written[1][5], "'@HYPERLINK(\"https://example.com\")")
            self.assertEqual(written[2][5], "'\t=1+1")
            self.assertEqual(written[3][5], "'\r=1+1")
            self.assertEqual(written[4], ["H123460", "Dell", "15-01-2024", "14-01-2027", "OK", ""])


class TestCheckpointLoggerAndConfig(unittest.TestCase):
    def test_checkpoint_save_resume_and_source_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            ckpt_file = tmp_dir / "warranty_checkpoint.json"
            src_a = tmp_dir / "batch_a.csv"
            src_b = tmp_dir / "batch_b.csv"

            mgr1 = CheckpointManager(checkpoint_path=ckpt_file)
            res1 = LookupResult(
                serial_number="H123456",
                brand="Dell",
                warranty_start="2024-02-01",
                warranty_end="2027-01-31",
                status=STATUS_OK,
            )
            res2 = LookupResult(
                serial_number="PG050BBP",
                brand="Lenovo",
                status=STATUS_NOT_FOUND,
                error="Serial not found",
            )
            mgr1.save_result(src_a, res1)
            mgr1.save_result(src_a, res2)

            # Simulate restart by instantiating a new CheckpointManager
            mgr2 = CheckpointManager(checkpoint_path=ckpt_file)
            restored_a = mgr2.get_results(src_a)
            self.assertEqual(len(restored_a), 2)
            got1 = mgr2.get_result(src_a, "H123456", "Dell")
            self.assertIsNotNone(got1)
            assert got1 is not None
            self.assertEqual(got1.warranty_start, "01-02-2024")
            self.assertEqual(got1.warranty_end, "31-01-2027")
            self.assertEqual(got1.status, STATUS_OK)

            # Separate input source has no cross-contamination
            self.assertEqual(mgr2.get_results(src_b), {})

            mgr2.clear_source(src_a)
            mgr3 = CheckpointManager(checkpoint_path=ckpt_file)
            self.assertEqual(mgr3.get_results(src_a), {})

    def test_frozen_app_dir_and_logger(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            fake_exe = tmp_dir / "WarrantyChecker.exe"
            with patch.object(sys, "frozen", True, create=True), patch.object(
                sys, "executable", str(fake_exe)
            ):
                self.assertEqual(get_app_dir(), tmp_dir.resolve())

            logger = get_logger(name="test_wc_logger", base_dir=tmp_dir)
            try:
                logger.info("Sample log entry")
            finally:
                close_logger(logger)

            log_file = tmp_dir / "warranty_checker.log"
            self.assertTrue(log_file.exists())
            text = log_file.read_text(encoding="utf-8")
            self.assertIn("Sample log entry", text)

    def test_data_dir_portable_vs_program_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            portable_dir = tmp_dir / "portable"
            portable_dir.mkdir()
            pf_dir = tmp_dir / "ProgramFiles"
            pf_app = pf_dir / "Bulk Warranty Checker"
            pf_app.mkdir(parents=True)
            local_app = tmp_dir / "LocalAppData"

            with patch.dict(
                os.environ,
                {
                    "WARRANTY_CHECKER_DATA_DIR": "",
                    "ProgramFiles": str(pf_dir),
                    "LOCALAPPDATA": str(local_app),
                },
                clear=False,
            ):
                # Portable writable folder keeps data alongside the app.
                with patch("core.logger.get_app_dir", return_value=portable_dir):
                    self.assertEqual(get_data_dir(), portable_dir)

                # Program Files install routes writable files to LocalAppData.
                with patch("core.logger.get_app_dir", return_value=pf_app):
                    self.assertEqual(get_data_dir(), local_app / "Bulk Warranty Checker")

                # Explicit read-only install directory also falls back to LocalAppData.
                with patch("core.logger.get_app_dir", return_value=portable_dir), patch(
                    "core.logger._is_dir_writable", return_value=False
                ):
                    self.assertEqual(get_data_dir(), local_app / "Bulk Warranty Checker")

    def test_resolve_config_path_prefers_user_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            app_dir = tmp_dir / "app"
            data_dir = tmp_dir / "data"
            (app_dir / "config").mkdir(parents=True)
            (data_dir / "config").mkdir(parents=True)
            app_cfg = app_dir / "config" / "vendors.json"
            user_cfg = data_dir / "config" / "vendors.json"
            app_cfg.write_text('{"min_delay_sec": 3}', encoding="utf-8")

            with patch("core.config_loader.get_app_dir", return_value=app_dir), patch(
                "core.config_loader.get_data_dir", return_value=data_dir
            ):
                self.assertEqual(resolve_config_path(), app_cfg)
                user_cfg.write_text('{"min_delay_sec": 5}', encoding="utf-8")
                self.assertEqual(resolve_config_path(), user_cfg)

    def test_semver_version_consistency(self) -> None:
        import core
        import re

        repo_root = Path(__file__).resolve().parent.parent
        version_text = (repo_root / "VERSION").read_text(encoding="utf-8").strip()
        self.assertRegex(version_text, r"^\d+\.\d+\.\d+$")
        self.assertEqual(core.__version__, version_text)
        sec_cfg = json.loads((repo_root / "security" / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(sec_cfg["version"], version_text)

    def test_load_config_and_vendor_defaults(self) -> None:
        repo_config_path = Path(__file__).resolve().parent.parent / "config" / "vendors.json"
        self.assertTrue(repo_config_path.exists())

        cfg = load_config(repo_config_path)
        self.assertEqual(cfg["min_delay_sec"], 3)
        self.assertEqual(cfg["max_delay_sec"], 8)
        self.assertEqual(cfg["max_retries"], 2)
        self.assertEqual(cfg["consecutive_failure_limit"], 4)
        self.assertIn("timeouts", cfg)

        for brand in ("Dell", "Lenovo", "HP", "Acer", "Apple"):
            vc = get_vendor_config(cfg, brand)
            self.assertTrue(vc["url"].startswith("https://"))
            self.assertEqual(vc["min_delay_sec"], 3)
            self.assertEqual(vc["max_delay_sec"], 8)
            self.assertEqual(vc["max_retries"], 2)
            self.assertEqual(vc["consecutive_failure_limit"], 4)
            self.assertIn("selectors", vc)

        dell_cfg = get_vendor_config(cfg, "Dell")
        self.assertEqual(dell_cfg["url"], "https://www.dell.com/support/contractservices/en-in/")
        self.assertEqual(dell_cfg["date_format"], "%B %d, %Y")
        self.assertEqual(dell_cfg["selectors"]["serial_input"], "#homemfe-dropdown-input")
        self.assertIn("contractservices_api", dell_cfg["api_endpoints"])

        lenovo_cfg = get_vendor_config(cfg, "Lenovo")
        self.assertEqual(lenovo_cfg["url"], "https://pcsupport.lenovo.com/in/en/warranty-lookup")
        self.assertEqual(
            lenovo_cfg["selectors"]["serial_input"],
            ".three_link_search_input input.button-placeholder__input",
        )
        self.assertIn("get_ibase_info", lenovo_cfg["api_endpoints"])

        hp_cfg = get_vendor_config(cfg, "HP")
        self.assertEqual(hp_cfg["url"], "https://support.hp.com/in-en/check-warranty")
        self.assertEqual(hp_cfg["date_format"], "%B %d, %Y")
        self.assertEqual(hp_cfg["selectors"]["serial_input"], "#inputtextpfinder")
        self.assertIn("warranty_specs", hp_cfg["api_endpoints"])

        acer_cfg = get_vendor_config(cfg, "Acer")
        self.assertEqual(acer_cfg["url"], "https://apn.acer.co.in/Acer/WarrantyValidation")
        self.assertIn("#serialno", acer_cfg["selectors"]["serial_input"])
        self.assertIn("warranty_validation_details", acer_cfg["api_endpoints"])

        apple_cfg = get_vendor_config(cfg, "Apple")
        self.assertEqual(apple_cfg["url"], "https://checkcoverage.apple.com/")
        self.assertEqual(apple_cfg["selectors"]["serial_input"], "#serial-number-input")
        self.assertIn("captcha_validate", apple_cfg["api_endpoints"])

        with tempfile.TemporaryDirectory() as tmp:
            bad_cfg = Path(tmp) / "bad_vendors.json"
            bad_cfg.write_text(json.dumps({"min_delay_sec": 10, "max_delay_sec": 3}), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_config(bad_cfg)

            for bad_url in ("http://www.dell.com/support", "ftp://www.dell.com/", "javascript:alert(1)", "//evil.com"):
                http_cfg = Path(tmp) / "http_vendor.json"
                http_cfg.write_text(json.dumps({"vendors": {"Dell": {"url": bad_url}}}), encoding="utf-8")
                with self.assertRaises(ValueError):
                    load_config(http_cfg)

            for bad_ep in ("http://www.dell.com/af", "//evil.com/af", "javascript:alert(1)"):
                ep_cfg = Path(tmp) / "http_ep.json"
                ep_cfg.write_text(
                    json.dumps({"vendors": {"Dell": {"api_endpoints": {"af": bad_ep}}}}),
                    encoding="utf-8",
                )
                with self.assertRaises(ValueError):
                    load_config(ep_cfg)

            with self.assertRaises(ValueError):
                get_vendor_config({"vendors": {"Lenovo": {"url": "http://pcsupport.lenovo.com/"}}}, "Lenovo")
            with self.assertRaises(ValueError):
                get_vendor_config(
                    {"vendors": {"Lenovo": {"api_endpoints": {"get_products": "http://evil.example/api"}}}},
                    "Lenovo",
                )

    def test_main_safe_dll_directory_hardening(self) -> None:
        import ctypes
        import main as app_main

        called_flags = []

        class FakeKernel32:
            def SetDefaultDllDirectories(self, flags: int) -> int:
                called_flags.append(flags)
                return 1

        fake_windll = type("FakeWinDll", (), {"kernel32": FakeKernel32()})()
        with patch.object(sys, "platform", "win32"), patch.object(
            ctypes, "windll", fake_windll, create=True
        ), patch("main.run_app") as mock_run_app, patch.object(sys, "argv", ["WarrantyChecker.exe"]):
            rc = app_main.main()
            self.assertEqual(rc, 0)
            self.assertEqual(called_flags, [0x00001000])
            mock_run_app.assert_called_once()

        class RaisingKernel32:
            def SetDefaultDllDirectories(self, flags: int) -> int:
                raise OSError("not supported")

        with patch.object(sys, "platform", "win32"), patch.object(
            ctypes, "windll", type("FakeWinDll", (), {"kernel32": RaisingKernel32()})(), create=True
        ):
            self.assertFalse(app_main._configure_safe_dll_directories())

        with patch.object(sys, "platform", "linux"):
            self.assertFalse(app_main._configure_safe_dll_directories())

    def test_my_serials_template_csv_parses_cleanly(self) -> None:
        template_csv = Path(__file__).resolve().parent / "my_serials.csv"
        self.assertTrue(template_csv.exists())
        devices = load_devices_from_csv(template_csv)
        self.assertEqual(len(devices), 10)
        self.assertEqual(
            [d.brand for d in devices],
            ["Dell", "Dell", "Lenovo", "Lenovo", "HP", "HP", "Acer", "Acer", "Apple", "Apple"],
        )


if __name__ == "__main__":
    unittest.main()
