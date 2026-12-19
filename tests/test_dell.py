"""Unit, mocked, and live Chromium tests for Dell warranty lookup adapter."""

from __future__ import annotations

import logging
import os
import time
import unittest
from typing import Any, Callable, Dict, List, Optional

from core.config_loader import get_vendor_config, load_config
from core.models import (
    CaptchaAction,
    START_DATE_MISSING_MSG,
    STATUS_CAPTCHA_SKIPPED,
    STATUS_ERROR,
    STATUS_INVALID_SERIAL_FORMAT,
    STATUS_MANUAL_CHECK_NEEDED,
    STATUS_NOT_FOUND,
    STATUS_OK,
    STATUS_PRODUCT_ID_NOT_AVAILABLE,
)
from vendors.dell import (
    DEFAULT_DELL_API_ENDPOINTS,
    DEFAULT_DELL_DATE_FORMAT,
    DEFAULT_DELL_SELECTORS,
    DEFAULT_DELL_URL,
    DellAdapter,
    extract_dell_warranty_from_dom,
    extract_dell_warranty_info,
    resolve_dell_config,
)


class _FakeLocator:
    """Minimal Playwright-compatible Locator stub for deterministic unit tests."""

    def __init__(self, items: Optional[List[Dict[str, Any]]] = None) -> None:
        self._items = items or []

    @property
    def first(self) -> "_FakeLocator":
        return self

    def count(self) -> int:
        return len(self._items)

    def wait_for(self, state: str = "visible", timeout: int = 0) -> None:
        return None

    def is_visible(self, timeout: int = 0) -> bool:
        return bool(self._items and self._items[0].get("visible", True))

    def click(self, timeout: int = 0) -> None:
        if self._items and callable(self._items[0].get("on_click")):
            self._items[0]["on_click"]()

    def inner_text(self) -> str:
        return str(self._items[0].get("text", "")) if self._items else ""


class _FakePage:
    """Minimal Playwright Page double simulating Dell navigation, DOM, and in-page fetch()."""

    def __init__(
        self,
        evaluator: Optional[Callable[[Dict[str, Any], "_FakePage"], Dict[str, Any]]] = None,
    ) -> None:
        self.url = ""
        self._title = "Support Services & Warranty | Dell India"
        self._body_text = "Find Your Support Services Status Enter a Dell Service Tag"
        self._locators: Dict[str, _FakeLocator] = {}
        self._evaluator = evaluator
        self.goto_calls: List[str] = []
        self.brought_to_front = False

    def goto(self, url: str, wait_until: str = "domcontentloaded", timeout: int = 30000) -> None:
        self.goto_calls.append(url)
        self.url = url

    def locator(self, selector: str) -> _FakeLocator:
        return self._locators.get(selector, _FakeLocator([]))

    def title(self) -> str:
        return self._title

    def inner_text(self, selector: str) -> str:
        if selector == "body":
            return self._body_text
        return ""

    def bring_to_front(self) -> None:
        self.brought_to_front = True

    def evaluate(self, script: str, arg: Optional[Dict[str, Any]] = None) -> Any:
        if self._evaluator is not None:
            return self._evaluator(arg or {}, self)
        return {}


class TestDellParsingHelpers(unittest.TestCase):
    """Tests for config resolution and Dell JSON / DOM extraction helpers."""

    def test_resolve_dell_config_ignores_empty_strings(self) -> None:
        raw_cfg = load_config()
        resolved = resolve_dell_config(raw_cfg)
        self.assertEqual(resolved["url"], DEFAULT_DELL_URL)
        self.assertEqual(resolved["date_format"], DEFAULT_DELL_DATE_FORMAT)
        self.assertEqual(resolved["selectors"]["serial_input"], DEFAULT_DELL_SELECTORS["serial_input"])
        self.assertEqual(resolved["selectors"]["submit_button"], DEFAULT_DELL_SELECTORS["submit_button"])
        self.assertEqual(resolved["api_endpoints"]["af"], DEFAULT_DELL_API_ENDPOINTS["af"])
        self.assertEqual(
            resolved["api_endpoints"]["contractservices_api"],
            DEFAULT_DELL_API_ENDPOINTS["contractservices_api"],
        )

        # Empty url and placeholder strings fall back cleanly while preserving non-empty URL overrides
        resolved_override = resolve_dell_config(
            {"url": "https://www.dell.com/support/home/en-in", "date_format": "", "selectors": {"serial_input": ""}}
        )
        self.assertEqual(resolved_override["url"], "https://www.dell.com/support/home/en-in")
        self.assertEqual(resolved_override["date_format"], DEFAULT_DELL_DATE_FORMAT)
        self.assertEqual(resolved_override["selectors"]["serial_input"], DEFAULT_DELL_SELECTORS["serial_input"])

        resolved_empty = resolve_dell_config({"url": "  ", "date_format": "", "selectors": {"serial_input": ""}})
        self.assertEqual(resolved_empty["url"], DEFAULT_DELL_URL)
        self.assertEqual(resolved_empty["date_format"], DEFAULT_DELL_DATE_FORMAT)
        self.assertEqual(resolved_empty["selectors"]["serial_input"], DEFAULT_DELL_SELECTORS["serial_input"])

    def test_resolve_dell_config_rejects_non_https_urls(self) -> None:
        for bad_url in ("http://www.dell.com/support", "ftp://www.dell.com/support", "//evil.com/dell"):
            with self.assertRaises(ValueError):
                resolve_dell_config({"url": bad_url})
            with self.assertRaises(ValueError):
                resolve_dell_config({"vendors": {"Dell": {"url": bad_url}}})

        for bad_ep in ("http://www.dell.com/af", "ftp://evil.com/af", "//evil.com/af"):
            with self.assertRaises(ValueError):
                resolve_dell_config({"api_endpoints": {"af": bad_ep}})

    def test_extract_valid_start_and_end_dates(self) -> None:
        cs_payload = {
            "onSupport": True,
            "warrantyDisplayName": "ProSupport Plus",
            "warrantyStartDate": "October 30, 2023",
            "warrantyEndDate": "October 31, 2028",
            "isIssueWithAsset": False,
            "warrantyResponseCode": "200",
        }
        res = extract_dell_warranty_info(
            cs_payload=cs_payload,
            af_payload={"af": 0, "ea": "U0R4..."},
            serial="0000000",
        )
        self.assertEqual(res.status, STATUS_OK)
        self.assertEqual(res.warranty_start, "30-10-2023")
        self.assertEqual(res.warranty_end, "31-10-2028")
        self.assertEqual(res.error, "")

    def test_extract_end_date_only_sets_missing_start_message(self) -> None:
        cs_payload = {
            "onSupport": True,
            "warrantyStartDate": None,
            "warrantyEndDate": "October 31, 2028",
            "isIssueWithAsset": False,
            "warrantyResponseCode": "200",
        }
        res = extract_dell_warranty_info(cs_payload=cs_payload, af_payload={"af": 0}, serial="TST1234")
        self.assertEqual(res.status, STATUS_OK)
        self.assertEqual(res.warranty_start, "")
        self.assertEqual(res.warranty_end, "31-10-2028")
        self.assertEqual(res.error, START_DATE_MISSING_MSG)

    def test_extract_not_found_and_peripheral_unavailable(self) -> None:
        res_204 = extract_dell_warranty_info(
            cs_payload={"warrantyResponseCode": "204", "warrantyResponseErrorMessage": "Invalid asset."},
            af_payload={"af": -1, "ea": "UUsx..."},
            serial="NONEX99",
        )
        self.assertEqual(res_204.status, STATUS_NOT_FOUND)
        self.assertIn("Invalid asset", res_204.error)

        res_af_only = extract_dell_warranty_info(cs_payload=None, af_payload={"af": -1}, serial="NONEX99")
        self.assertEqual(res_af_only.status, STATUS_NOT_FOUND)

        res_dock = extract_dell_warranty_info(
            cs_payload={
                "onSupport": False,
                "supportServicesText": "Support Services and Warranty",
                "isIssueWithAsset": True,
                "supportServicesHeading": "Your Support Service details are unavailable",
                "warrantyStartDate": None,
                "warrantyEndDate": None,
                "warrantyResponseCode": "200",
            },
            af_payload={"af": 0},
            serial="ABCD123",
        )
        self.assertEqual(res_dock.status, STATUS_NOT_FOUND)
        self.assertEqual(res_dock.error, "Your Support Service details are unavailable")

    def test_extract_emc_auth_and_product_id_paths(self) -> None:
        res_emc = extract_dell_warranty_info(
            cs_payload={
                "onSupport": False,
                "supportServicesText": "Contract Status",
                "isIssueWithAsset": True,
                "supportServicesHeading": "Your Support Service details are unavailable",
                "warrantyResponseCode": "200",
            },
            af_payload={"af": 1, "ea": "blNx..."},
            serial="INVALID",
        )
        self.assertEqual(res_emc.status, STATUS_MANUAL_CHECK_NEEDED)

        res_pid = extract_dell_warranty_info(
            cs_payload={
                "warrantyResponseCode": "400",
                "warrantyResponseErrorMessage": "Enter Product ID to continue",
            },
            af_payload={"af": 0},
            serial="MULTI01",
        )
        self.assertEqual(res_pid.status, STATUS_PRODUCT_ID_NOT_AVAILABLE)

    def test_extract_dell_warranty_from_dom_fallback(self) -> None:
        res_single = extract_dell_warranty_from_dom("Ending on October 31, 2028", serial="0000000")
        self.assertIsNotNone(res_single)
        assert res_single is not None
        self.assertEqual(res_single.status, STATUS_OK)
        self.assertEqual(res_single.warranty_start, "")
        self.assertEqual(res_single.warranty_end, "31-10-2028")
        self.assertEqual(res_single.error, START_DATE_MISSING_MSG)


class TestDellAdapterMockedFlows(unittest.TestCase):
    """Mocked Playwright Page flow tests for DellAdapter."""

    def setUp(self) -> None:
        self.adapter = DellAdapter()
        self.cfg: Dict[str, Any] = {
            "max_retries": 1,
            "retry_backoff_sec": 0.0,
            "timeouts": {"page_load_ms": 5000, "selector_ms": 2000, "response_ms": 2000},
        }

    def test_valid_start_and_end_and_cookie_dismissal_and_session_reuse(self) -> None:
        cookie_clicked = {"count": 0}

        def eval_fn(args: Dict[str, Any], p: _FakePage) -> Dict[str, Any]:
            return {
                "afStatus": 200,
                "afJson": {"af": 0, "ea": "U0R4..."},
                "csStatus": 200,
                "csJson": {
                    "onSupport": True,
                    "warrantyStartDate": "October 30, 2023",
                    "warrantyEndDate": "October 31, 2028",
                    "warrantyResponseCode": "200",
                },
            }

        page = _FakePage(eval_fn)
        page._locators[DEFAULT_DELL_SELECTORS["cookie_accept"]] = _FakeLocator(
            [{"visible": True, "on_click": lambda: cookie_clicked.__setitem__("count", cookie_clicked["count"] + 1)}]
        )

        res1 = self.adapter.lookup("0000000", page, self.cfg)
        self.assertEqual(res1.status, STATUS_OK)
        self.assertEqual(res1.warranty_start, "30-10-2023")
        self.assertEqual(res1.warranty_end, "31-10-2028")
        self.assertEqual(res1.error, "")
        self.assertEqual(cookie_clicked["count"], 1)
        self.assertEqual(len(page.goto_calls), 1)

        # Second call on same warm session should not reload page.goto
        res2 = self.adapter.lookup("0000000", page, self.cfg)
        self.assertEqual(res2.status, STATUS_OK)
        self.assertEqual(len(page.goto_calls), 1)

    def test_end_date_only_sets_missing_start_message(self) -> None:
        page = _FakePage(
            lambda args, p: {
                "afStatus": 200,
                "afJson": {"af": 0, "ea": "TOKEN1"},
                "csStatus": 200,
                "csJson": {
                    "onSupport": True,
                    "warrantyStartDate": None,
                    "warrantyEndDate": "November 15, 2027",
                    "warrantyResponseCode": "200",
                },
            }
        )
        res = self.adapter.lookup("TAGONLY", page, self.cfg)
        self.assertEqual(res.status, STATUS_OK)
        self.assertEqual(res.warranty_start, "")
        self.assertEqual(res.warranty_end, "15-11-2027")
        self.assertEqual(res.error, START_DATE_MISSING_MSG)

    def test_not_found_when_af_minus_one_or_no_dates(self) -> None:
        page_nf = _FakePage(lambda args, p: {"afStatus": 200, "afJson": {"af": -1, "ea": "X"}})
        res_nf = self.adapter.lookup("NONEX99", page_nf, self.cfg)
        self.assertEqual(res_nf.status, STATUS_NOT_FOUND)
        self.assertEqual(res_nf.warranty_start, "")
        self.assertEqual(res_nf.warranty_end, "")

        page_dock = _FakePage(
            lambda args, p: {
                "afStatus": 200,
                "afJson": {"af": 0, "ea": "DOCK"},
                "csStatus": 200,
                "csJson": {
                    "onSupport": False,
                    "isIssueWithAsset": True,
                    "supportServicesHeading": "Your Support Service details are unavailable",
                    "warrantyResponseCode": "200",
                },
            }
        )
        res_dock = self.adapter.lookup("ABCD123", page_dock, self.cfg)
        self.assertEqual(res_dock.status, STATUS_NOT_FOUND)
        self.assertEqual(res_dock.error, "Your Support Service details are unavailable")

    def test_product_id_prompt_returns_product_id_not_available(self) -> None:
        page = _FakePage()
        page._locators[DEFAULT_DELL_SELECTORS["product_id_prompt"]] = _FakeLocator([{"visible": True}])
        res = self.adapter.lookup("EMC1234", page, self.cfg)
        self.assertEqual(res.status, STATUS_PRODUCT_ID_NOT_AVAILABLE)

    def test_invalid_serial_format_rejected_locally(self) -> None:
        res_empty = self.adapter.lookup("  ", _FakePage(), self.cfg)
        self.assertEqual(res_empty.status, STATUS_INVALID_SERIAL_FORMAT)
        res_space = self.adapter.lookup("AB 123", _FakePage(), self.cfg)
        self.assertEqual(res_space.status, STATUS_INVALID_SERIAL_FORMAT)

    def test_non_https_config_returns_error_without_navigation(self) -> None:
        page = _FakePage()
        res_url = self.adapter.lookup("0000000", page, {"url": "http://www.dell.com/support"})
        self.assertEqual(res_url.status, STATUS_ERROR)
        self.assertIn("https://", res_url.error)
        self.assertEqual(page.goto_calls, [])

        res_ep = self.adapter.lookup(
            "0000000",
            page,
            {"api_endpoints": {"af": "http://www.dell.com/af"}},
        )
        self.assertEqual(res_ep.status, STATUS_ERROR)
        self.assertIn("https://", res_ep.error)
        self.assertEqual(page.goto_calls, [])

    def test_captcha_skip_and_continue_flows(self) -> None:
        page_skip = _FakePage()
        page_skip._body_text = "Verify you are human to continue"
        res_skip = self.adapter.lookup(
            "0000000",
            page_skip,
            self.cfg,
            captcha_handler=lambda brand, serial, msg: CaptchaAction.SKIP,
        )
        self.assertEqual(res_skip.status, STATUS_CAPTCHA_SKIPPED)
        self.assertTrue(page_skip.brought_to_front)

        # Continue clears page challenge and completes lookup
        page_cont = _FakePage(
            lambda args, p: {
                "afStatus": 200,
                "afJson": {"af": 0, "ea": "U0R4..."},
                "csStatus": 200,
                "csJson": {
                    "onSupport": True,
                    "warrantyStartDate": "January 8, 2026",
                    "warrantyEndDate": "January 8, 2076",
                    "warrantyResponseCode": "200",
                },
            }
        )
        page_cont._body_text = "Verify you are human"

        def solve_challenge(brand: str, serial: str, msg: str) -> CaptchaAction:
            page_cont._body_text = "Support Services & Warranty"
            return CaptchaAction.CONTINUE

        res_cont = self.adapter.lookup("ZZZZZZZ", page_cont, self.cfg, captcha_handler=solve_challenge)
        self.assertEqual(res_cont.status, STATUS_OK)
        self.assertEqual(res_cont.warranty_start, "08-01-2026")
        self.assertEqual(res_cont.warranty_end, "08-01-2076")

        # HTTP 403 triggering interactive challenge -> CONTINUE re-evaluates within single attempt
        calls = {"n": 0}

        def eval_403_then_ok(args: Dict[str, Any], p: _FakePage) -> Dict[str, Any]:
            calls["n"] += 1
            if calls["n"] == 1:
                p._locators[DEFAULT_DELL_SELECTORS["captcha_indicator"]] = _FakeLocator([{"visible": True}])
                return {"afStatus": 403, "afText": "<TITLE>Access Denied</TITLE>"}
            return {
                "afStatus": 200,
                "afJson": {"af": 0, "ea": "U0R4..."},
                "csStatus": 200,
                "csJson": {
                    "onSupport": True,
                    "warrantyStartDate": "October 30, 2023",
                    "warrantyEndDate": "October 31, 2028",
                    "warrantyResponseCode": "200",
                },
            }

        page_403 = _FakePage(eval_403_then_ok)

        def clear_403_captcha(brand: str, serial: str, msg: str) -> CaptchaAction:
            page_403._locators[DEFAULT_DELL_SELECTORS["captcha_indicator"]] = _FakeLocator([])
            return CaptchaAction.CONTINUE

        res_403_cont = self.adapter.lookup(
            "0000000",
            page_403,
            {"max_retries": 0, "retry_backoff_sec": 0.0},
            captcha_handler=clear_403_captcha,
        )
        self.assertEqual(res_403_cont.status, STATUS_OK)
        self.assertEqual(calls["n"], 2)

    def test_persistent_http_403_retries_and_returns_error(self) -> None:
        calls = {"n": 0}

        def eval_403(args: Dict[str, Any], p: _FakePage) -> Dict[str, Any]:
            calls["n"] += 1
            return {"afStatus": 403, "afText": "Access Denied"}

        page = _FakePage(eval_403)
        res = self.adapter.lookup("0000000", page, self.cfg)
        self.assertEqual(res.status, STATUS_ERROR)
        self.assertIn("403", res.error)
        self.assertEqual(calls["n"], 2)  # initial + 1 retry

    def test_dom_fallback_when_api_returns_no_json(self) -> None:
        page = _FakePage(lambda args, p: {"afStatus": 500, "afText": "<html>Error</html>"})
        page._locators[DEFAULT_DELL_SELECTORS["warranty_status"]] = _FakeLocator(
            [{"visible": True, "text": "Ending on October 31, 2028"}]
        )
        res = self.adapter.lookup("0000000", page, {"max_retries": 0})
        self.assertEqual(res.status, STATUS_OK)
        self.assertEqual(res.warranty_start, "")
        self.assertEqual(res.warranty_end, "31-10-2028")
        self.assertEqual(res.error, START_DATE_MISSING_MSG)


@unittest.skipIf(os.environ.get("SKIP_LIVE_VENDOR_TESTS") == "1", "Live vendor tests skipped by env")
class TestDellAdapterLiveChromium(unittest.TestCase):
    """Live Playwright Chromium tests against Dell India's public support/warranty lookup."""

    @classmethod
    def setUpClass(cls) -> None:
        from playwright.sync_api import sync_playwright

        cls._pw = sync_playwright().start()
        cls._browser = cls._pw.chromium.launch(headless=False)
        cls._context = cls._browser.new_context(viewport={"width": 1366, "height": 850})
        cls._page = cls._context.new_page()
        cls._adapter = DellAdapter()
        cls._config = get_vendor_config(load_config(), "Dell")
        cls._logger = logging.getLogger("test_dell_live")

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            cls._browser.close()
        finally:
            cls._pw.stop()

    def test_01_live_invalid_tag_nonex99_not_found(self) -> None:
        res = self._adapter.lookup("NONEX99", self._page, self._config, logger=self._logger)
        self.assertEqual(res.brand, "Dell")
        self.assertEqual(res.status, STATUS_NOT_FOUND)
        self.assertEqual(res.warranty_start, "")
        self.assertEqual(res.warranty_end, "")
        time.sleep(3.5)

    def test_02_live_registered_tag_0000000_valid_warranty(self) -> None:
        res = self._adapter.lookup("0000000", self._page, self._config, logger=self._logger)
        self.assertEqual(res.brand, "Dell")
        self.assertEqual(res.status, STATUS_OK)
        # Dell's public dummy tag 0000000 is reassigned periodically; verify valid dd-mm-yyyy dates.
        self.assertRegex(res.warranty_end, r"^\d{2}-\d{2}-\d{4}$")
        if res.warranty_start:
            self.assertRegex(res.warranty_start, r"^\d{2}-\d{2}-\d{4}$")
            self.assertEqual(res.error, "")
        else:
            self.assertEqual(res.error, START_DATE_MISSING_MSG)
        time.sleep(3.5)

    def test_03_live_registered_tag_zzzzzzz_valid_warranty(self) -> None:
        res = self._adapter.lookup("ZZZZZZZ", self._page, self._config, logger=self._logger)
        self.assertEqual(res.brand, "Dell")
        self.assertEqual(res.status, STATUS_OK)
        self.assertEqual(res.warranty_start, "08-01-2026")
        self.assertEqual(res.warranty_end, "08-01-2076")
        self.assertEqual(res.error, "")
        time.sleep(3.5)

    def test_04_live_help_example_abcd123_no_entitlement(self) -> None:
        res = self._adapter.lookup("ABCD123", self._page, self._config, logger=self._logger)
        self.assertEqual(res.brand, "Dell")
        self.assertEqual(res.status, STATUS_NOT_FOUND)
        self.assertEqual(res.warranty_start, "")
        self.assertEqual(res.warranty_end, "")
        self.assertIn("unavailable", res.error.lower())


if __name__ == "__main__":
    unittest.main(verbosity=2)
