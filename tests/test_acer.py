"""Unit, mocked, and live Chromium tests for AcerAdapter."""

from __future__ import annotations

import logging
import os
import unittest
from typing import Any, Callable, Dict, List, Optional

from core.config_loader import get_vendor_config, load_config
from core.models import (
    START_DATE_MISSING_MSG,
    STATUS_CAPTCHA_SKIPPED,
    STATUS_ERROR,
    STATUS_INVALID_SERIAL_FORMAT,
    STATUS_MANUAL_CHECK_NEEDED,
    STATUS_NOT_FOUND,
    STATUS_OK,
    STATUS_PRODUCT_ID_NOT_AVAILABLE,
    CaptchaAction,
)
from vendors.acer import (
    AcerAdapter,
    DEFAULT_ACER_SELECTORS,
    extract_acer_apn_warranty_result,
    extract_acer_warranty_from_dom,
    extract_acer_warranty_info,
    parse_acer_apn_html_table,
    resolve_acer_config,
)


class _FakeLocator:
    def __init__(self, items: Optional[List[Dict[str, Any]]] = None) -> None:
        self._items = items or []

    @property
    def first(self) -> "_FakeLocator":
        return _FakeLocator(self._items[:1])

    def count(self) -> int:
        return len(self._items)

    def nth(self, idx: int) -> "_FakeLocator":
        return _FakeLocator([self._items[idx]] if 0 <= idx < len(self._items) else [])

    def is_visible(self) -> bool:
        return bool(self._items and self._items[0].get("visible", True))

    def inner_text(self) -> str:
        return str(self._items[0].get("text", "")) if self._items else ""


class _FakeResponse:
    def __init__(self, status: int = 200) -> None:
        self.status = status


class _FakePage:
    def __init__(self, evaluator: Optional[Callable[[Dict[str, Any], "_FakePage"], Dict[str, Any]]] = None):
        self.url = ""
        self._title = "Support | Acer India"
        self._body_text = "Enter your Serial Number, SNID or Part Number"
        self._locators: Dict[str, _FakeLocator] = {}
        self._evaluator = evaluator
        self.nav_status = 200
        self.brought_to_front = False

    def goto(self, url: str, wait_until: str = "domcontentloaded", timeout: int = 30000) -> _FakeResponse:
        self.url = url
        return _FakeResponse(self.nav_status)

    def locator(self, selector: str) -> _FakeLocator:
        return self._locators.get(selector, _FakeLocator([]))

    def title(self) -> str:
        return self._title

    def bring_to_front(self) -> None:
        self.brought_to_front = True

    def evaluate(self, script: str, arg: Optional[Dict[str, Any]] = None) -> Any:
        if "document.body" in script and arg is None:
            return self._body_text
        if self._evaluator is not None:
            return self._evaluator(arg or {}, self)
        return {}


class TestAcerParsingHelpers(unittest.TestCase):
    def test_extract_valid_end_date_only_sets_missing_start_message(self) -> None:
        res = extract_acer_warranty_info(
            qw_payload={"warrantyInfo": {"country": "US", "warrantyExpireDate": "2023-11-05", "reveal": "Y"}},
            find_payload={"url": "/Swift_SF14-11T/downloads"},
            serial="NXEF2SI001123456789012",
        )
        assert res is not None
        self.assertEqual(res.status, STATUS_OK)
        self.assertEqual(res.warranty_start, "")
        self.assertEqual(res.warranty_end, "05-11-2023")
        self.assertEqual(res.error, START_DATE_MISSING_MSG)

    def test_extract_reveal_n_returns_manual_check_needed(self) -> None:
        res = extract_acer_warranty_info(
            qw_payload={"warrantyInfo": {"warrantyExpireDate": "2026-05-01", "reveal": "N"}},
            find_payload=None,
            serial="NXEF2SI001123456789012",
        )
        assert res is not None
        self.assertEqual(res.status, STATUS_MANUAL_CHECK_NEEDED)
        self.assertEqual(res.warranty_end, "")

    def test_extract_null_warranty_with_model_url_requests_snid(self) -> None:
        res = extract_acer_warranty_info(
            qw_payload={"warrantyInfo": None},
            find_payload={"url": "/Aspire_A515-56/downloads"},
            serial="NXEF2SI001123456789012",
        )
        assert res is not None
        self.assertEqual(res.status, STATUS_PRODUCT_ID_NOT_AVAILABLE)
        self.assertIn("SNID", res.error)

    def test_extract_null_warranty_without_model_is_not_found(self) -> None:
        res = extract_acer_warranty_info(
            qw_payload={"warrantyInfo": None},
            find_payload={"$id": "1", "url": ""},
            serial="NKV5AA0034471244579900",
        )
        assert res is not None
        self.assertEqual(res.status, STATUS_NOT_FOUND)

    def test_dom_fallback_and_config_merge(self) -> None:
        res = extract_acer_warranty_from_dom(
            warranty_text="Warranty Expiration Date: 2027-08-19",
            error_text="",
            serial="NXEF2SI001123456789012",
        )
        assert res is not None
        self.assertEqual(res.status, STATUS_OK)
        self.assertEqual(res.warranty_end, "19-08-2027")
        self.assertEqual(res.error, START_DATE_MISSING_MSG)

        merged = resolve_acer_config({"vendors": {"Acer": {"url": "", "selectors": {"serial_input": ""}}}})
        self.assertEqual(merged["url"], "https://apn.acer.co.in/Acer/WarrantyValidation")
        self.assertTrue(merged["selectors"]["serial_input"])

    def test_apn_html_table_parsing_start_and_end_dates_and_not_found(self) -> None:
        html_ok = """
        <div class="card-box" id="cbd"><table><tbody>
          <tr><th>Product Serial Number</th><td>UD30HSI0DZ6080C7790700</td></tr>
          <tr><th>Product Model</th><td>Veriton S2</td></tr>
          <tr><th>Installation Date</th><td>23/02/2026</td></tr>
          <tr><th>Warranty Expiry Date</th><td>22/03/2029</td></tr>
        </tbody></table></div>
        """
        table = parse_acer_apn_html_table(html_ok)
        self.assertEqual(table["Product Model"], "Veriton S2")

        res_ok = extract_acer_apn_warranty_result(html_ok, serial="UD30HSI0DZ6080C7790700")
        assert res_ok is not None
        self.assertEqual(res_ok.status, STATUS_OK)
        self.assertEqual(res_ok.warranty_start, "23-02-2026")
        self.assertEqual(res_ok.warranty_end, "22-03-2029")
        self.assertEqual(res_ok.error, "")

        res_missing = extract_acer_apn_warranty_result('"Incorrect Serial Number."', serial="NONEXISTENT")
        assert res_missing is not None
        self.assertEqual(res_missing.status, STATUS_NOT_FOUND)
        self.assertIn("Incorrect Serial Number", res_missing.error)


class TestAcerAdapterMockedFlows(unittest.TestCase):
    def setUp(self) -> None:
        self.adapter = AcerAdapter()
        self.cfg = {"max_retries": 0}
        self.legacy_cfg = {
            "url": "https://www.acer.com/in-en/support",
            "date_format": "%Y-%m-%d",
            "max_retries": 0,
        }

    def test_invalid_serial_rejected_locally(self) -> None:
        res = self.adapter.lookup("SC/19-20/064906", _FakePage(), self.cfg)
        self.assertEqual(res.status, STATUS_INVALID_SERIAL_FORMAT)

    def test_apn_mocked_ok_and_not_found_and_page_reuse(self) -> None:
        goto_urls: List[str] = []

        class _ApnFakePage(_FakePage):
            def goto(self, url: str, wait_until: str = "domcontentloaded", timeout: int = 30000) -> _FakeResponse:
                goto_urls.append(url)
                return super().goto(url, wait_until=wait_until, timeout=timeout)

        def apn_eval(args: Dict[str, Any], _p: _FakePage) -> Dict[str, Any]:
            if args.get("serial") == "UD30HSI0DZ6080C7790700":
                return {
                    "apnStatus": 200,
                    "apnText": (
                        "<table><tr><th>Product Serial Number</th><td>UD30HSI0DZ6080C7790700</td></tr>"
                        "<tr><th>Installation Date</th><td>23/02/2026</td></tr>"
                        "<tr><th>Warranty Expiry Date</th><td>22/03/2029</td></tr></table>"
                    ),
                    "apnErr": "",
                }
            return {"apnStatus": 200, "apnText": '"Incorrect Serial Number."', "apnErr": ""}

        page = _ApnFakePage(apn_eval)
        res1 = self.adapter.lookup("UD30HSI0DZ6080C7790700", page, self.cfg)
        res2 = self.adapter.lookup("NKV5AA0034471244579900", page, self.cfg)
        self.assertEqual(len(goto_urls), 1)
        self.assertEqual(res1.status, STATUS_OK)
        self.assertEqual(res1.warranty_start, "23-02-2026")
        self.assertEqual(res1.warranty_end, "22-03-2029")
        self.assertEqual(res2.status, STATUS_NOT_FOUND)

    def test_captcha_skip_and_continue(self) -> None:
        page_skip = _FakePage()
        page_skip._locators[DEFAULT_ACER_SELECTORS["captcha_indicator"]] = _FakeLocator([{"visible": True}])
        res_skip = self.adapter.lookup(
            "NXEF2SI001123456789012",
            page_skip,
            self.legacy_cfg,
            captcha_handler=lambda _b, _s, _m: CaptchaAction.SKIP,
        )
        self.assertTrue(page_skip.brought_to_front)
        self.assertEqual(res_skip.status, STATUS_CAPTCHA_SKIPPED)

        page_cont = _FakePage(
            lambda args, p: {
                "findStatus": 200,
                "findJson": {"url": "/Swift/downloads"},
                "qwStatus": 200,
                "qwJson": {"warrantyInfo": {"warrantyExpireDate": "2027-01-15", "reveal": "Y"}},
            }
        )
        page_cont._locators[DEFAULT_ACER_SELECTORS["captcha_indicator"]] = _FakeLocator([{"visible": True}])

        def cont_clear(_b: str, _s: str, _m: str) -> CaptchaAction:
            page_cont._locators.pop(DEFAULT_ACER_SELECTORS["captcha_indicator"], None)
            return CaptchaAction.CONTINUE

        res_cont = self.adapter.lookup(
            "NXEF2SI001123456789012", page_cont, self.legacy_cfg, captcha_handler=cont_clear
        )
        self.assertEqual(res_cont.status, STATUS_OK)
        self.assertEqual(res_cont.warranty_end, "15-01-2027")

    def test_http2_network_error_retries_and_returns_error(self) -> None:
        calls = {"n": 0}

        def fail_eval(_args: Dict[str, Any], _p: _FakePage) -> Dict[str, Any]:
            calls["n"] += 1
            return {"findErr": "TypeError: Failed to fetch", "qwErr": "TypeError: Failed to fetch"}

        res = self.adapter.lookup(
            "NXEF2SI001123456789012",
            _FakePage(fail_eval),
            {**self.legacy_cfg, "max_retries": 1},
        )
        self.assertEqual(calls["n"], 2)
        self.assertEqual(res.status, STATUS_ERROR)
        self.assertIn("Failed to fetch", res.error)

    def test_failed_qw_does_not_mask_as_product_id_not_available(self) -> None:
        def partial_fail(_args: Dict[str, Any], _p: _FakePage) -> Dict[str, Any]:
            return {
                "findStatus": 200,
                "findJson": {"url": "/Aspire_A515-56/downloads"},
                "qwStatus": None,
                "qwErr": "TypeError: Failed to fetch",
            }

        res = self.adapter.lookup("UD30HSI040520016020700", _FakePage(partial_fail), self.legacy_cfg)
        self.assertEqual(res.status, STATUS_ERROR)
        self.assertIn("Failed to fetch", res.error)

    def test_goto_http2_reset_caps_retries_and_strips_call_log(self) -> None:
        class _ResetPage(_FakePage):
            def __init__(self) -> None:
                super().__init__()
                self.goto_calls = 0

            def goto(self, url: str, wait_until: str = "domcontentloaded", timeout: int = 30000) -> _FakeResponse:
                self.goto_calls += 1
                raise RuntimeError(
                    "Page.goto: net::ERR_HTTP2_PROTOCOL_ERROR at https://www.acer.com/in-en/support\n"
                    "Call log:\n  - navigating to \"https://www.acer.com/in-en/support\""
                )

        page = _ResetPage()
        res = self.adapter.lookup("UD30HSI040520016090700", page, {**self.legacy_cfg, "max_retries": 2})
        self.assertEqual(page.goto_calls, 2)
        self.assertEqual(res.status, STATUS_ERROR)
        self.assertIn("ERR_HTTP2_PROTOCOL_ERROR", res.error)
        self.assertNotIn("Call log:", res.error)


@unittest.skipIf(os.environ.get("SKIP_LIVE_VENDOR_TESTS") == "1", "Live vendor tests skipped by env")
class TestAcerAdapterLiveChromium(unittest.TestCase):
    """Live Chromium test against Acer APN WarrantyValidation public page."""

    def test_live_apn_valid_and_not_found(self) -> None:
        from playwright.sync_api import sync_playwright

        cfg = get_vendor_config(load_config(), "Acer")
        adapter = AcerAdapter()
        logger = logging.getLogger("test_acer_live")
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=False)
            context = browser.new_context(viewport={"width": 1366, "height": 850})
            page = context.new_page()
            try:
                res_ok = adapter.lookup("UD30HSI0DZ6080C7790700", page, cfg, logger=logger)
                self.assertEqual(res_ok.brand, "Acer")
                self.assertEqual(res_ok.status, STATUS_OK)
                self.assertEqual(res_ok.warranty_start, "23-02-2026")
                self.assertEqual(res_ok.warranty_end, "22-03-2029")
                self.assertEqual(res_ok.error, "")

                res_nf = adapter.lookup("NKV5AA0034471244579900", page, cfg, logger=logger)
                self.assertEqual(res_nf.brand, "Acer")
                self.assertEqual(res_nf.status, STATUS_NOT_FOUND)
                self.assertEqual(res_nf.warranty_start, "")
                self.assertEqual(res_nf.warranty_end, "")
            finally:
                browser.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
