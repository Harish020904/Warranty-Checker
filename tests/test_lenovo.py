"""Unit/mock and live Playwright+Chromium tests for LenovoAdapter."""

from __future__ import annotations

import logging
import os
import time
import unittest
from typing import Any, Callable, Dict, List, Optional

from core.config_loader import get_vendor_config, load_config
from core.models import (
    START_DATE_MISSING_MSG,
    STATUS_CAPTCHA_SKIPPED,
    STATUS_ERROR,
    STATUS_INVALID_SERIAL_FORMAT,
    STATUS_NOT_FOUND,
    STATUS_OK,
    STATUS_PRODUCT_ID_NOT_AVAILABLE,
    CaptchaAction,
)
from vendors.lenovo import (
    DEFAULT_LENOVO_SELECTORS,
    LenovoAdapter,
    extract_dates_from_ds_warranties,
    extract_dates_from_ibase,
    extract_dates_from_warranty_cells,
    resolve_lenovo_config,
)


class _FakeLocator:
    """Minimal Playwright Locator stub for unit tests."""

    def __init__(self, items: Optional[List[Dict[str, Any]]] = None, on_click=None, on_press=None):
        self._items = items or []
        self._on_click = on_click
        self._on_press = on_press

    @property
    def first(self) -> "_FakeLocator":
        return _FakeLocator(self._items[:1], on_click=self._on_click, on_press=self._on_press)

    def count(self) -> int:
        return len(self._items)

    def nth(self, idx: int) -> "_FakeLocator":
        item = [self._items[idx]] if 0 <= idx < len(self._items) else []
        return _FakeLocator(item, on_click=self._on_click, on_press=self._on_press)

    def is_visible(self) -> bool:
        return bool(self._items and self._items[0].get("visible", True))

    def is_disabled(self) -> bool:
        return bool(self._items and self._items[0].get("disabled", False))

    def inner_text(self) -> str:
        return str(self._items[0].get("text", "")) if self._items else ""

    def input_value(self) -> str:
        return str(self._items[0].get("value", "")) if self._items else ""

    def click(self, timeout: Optional[int] = None) -> None:
        if self._on_click:
            self._on_click()

    def fill(self, value: str) -> None:
        if self._items:
            self._items[0]["value"] = value

    def press_sequentially(self, value: str, delay: int = 0) -> None:
        if self._items:
            hook = self._items[0].get("type_hook")
            self._items[0]["value"] = hook(value) if hook else value

    def press(self, key: str) -> None:
        if self._on_press:
            self._on_press(key)

    def evaluate(self, script: str, arg: Any = None) -> Any:
        return None


class _FakeResponse:
    def __init__(self, url: str, status: int = 200, json_data: Any = None):
        self.url = url
        self.status = status
        self._json_data = json_data

    def json(self) -> Any:
        return self._json_data


class _FakePage:
    """Controllable Playwright Page stub driving real LenovoAdapter.lookup branches."""

    def __init__(self, scenario_fn: Callable[["_FakePage"], None]):
        self.url = "about:blank"
        self._title = "Lenovo Warranty Check | Device Warranty Lookup | Lenovo Support IN"
        self._body_text = "Search By Serial Number"
        self._listeners: Dict[str, List[Callable[[Any], None]]] = {}
        self._locators: Dict[str, _FakeLocator] = {}
        self._ds_warranties: Any = None
        self._cells: List[Dict[str, Any]] = []
        self._basic_text = ""
        self._scenario_fn = scenario_fn
        self.brought_to_front = False

    def on(self, event: str, handler: Callable[[Any], None]) -> None:
        self._listeners.setdefault(event, []).append(handler)

    def remove_listener(self, event: str, handler: Callable[[Any], None]) -> None:
        if event in self._listeners and handler in self._listeners[event]:
            self._listeners[event].remove(handler)

    def emit_response(self, resp: _FakeResponse) -> None:
        for fn in list(self._listeners.get("response", [])):
            fn(resp)

    def goto(self, url: str, wait_until: str = "domcontentloaded", timeout: int = 30000) -> None:
        self.url = url.rstrip("/") + "#/" if url.endswith("warranty-lookup") else url
        self._locators = {
            DEFAULT_LENOVO_SELECTORS["serial_input_wrapper"]: _FakeLocator([{"visible": True}]),
            DEFAULT_LENOVO_SELECTORS["serial_input"]: _FakeLocator(
                [{"visible": True}],
                on_press=lambda _key: self._scenario_fn(self),
            ),
            DEFAULT_LENOVO_SELECTORS["submit_button"]: _FakeLocator(
                [{"visible": True, "disabled": False}],
                on_click=lambda: self._scenario_fn(self),
            ),
        }

    def title(self) -> str:
        return self._title

    def bring_to_front(self) -> None:
        self.brought_to_front = True

    def wait_for_selector(self, selector: str, timeout: int = 15000) -> None:
        return None

    def wait_for_load_state(self, state: str = "load", timeout: int = 5000) -> None:
        return None

    def wait_for_timeout(self, ms: int) -> None:
        return None

    def locator(self, selector: str) -> _FakeLocator:
        return self._locators.get(selector, _FakeLocator([]))

    def evaluate(self, script: str, arg: Any = None) -> Any:
        if "document.body ? document.body.innerText" in script:
            return self._body_text
        if "window.ds_warranties || null" in script:
            return self._ds_warranties
        if "window.ds_warranties &&" in script:
            return bool(self._ds_warranties or self._cells)
        if "document.querySelectorAll(cellSelector)" in script:
            return self._cells
        if "not entitled" in script:
            return "not entitled" in self._basic_text.lower() or "end date" in self._basic_text.lower()
        if "el.innerText" in script:
            return self._basic_text
        return None


class TestLenovoParsingHelpers(unittest.TestCase):
    def test_extract_dates_from_ibase_prefers_machine_and_longest_end(self) -> None:
        sample = {
            "code": 0,
            "data": {
                "machineInfo": {"serial": "PG01GTB2", "baseStartDate": "2019-01-30"},
                "baseWarranties": [
                    {
                        "category": "MACHINE",
                        "startDate": "2019-01-30",
                        "endDate": "2022-01-29",
                    },
                    {
                        "category": "COMPONENT",
                        "startDate": "2019-01-30",
                        "endDate": "2020-01-29",
                    },
                ],
                "upgradeWarranties": [
                    {
                        "category": "MACHINE",
                        "startDate": "2019-01-30",
                        "endDate": "2024-01-29",
                    }
                ],
                "currentWarranty": {
                    "category": "MACHINE",
                    "startDate": "2019-01-30",
                    "endDate": "2024-01-29",
                },
            },
        }
        self.assertEqual(extract_dates_from_ibase(sample), ("2019-01-30", "2024-01-29"))

    def test_extract_dates_from_ds_warranties_and_epoch_fallback(self) -> None:
        ds_sample = {
            "BaseWarranties": [],
            "UpmaWarranties": [],
            "BaseUpmaWarranties": [{"End": "2024-01-29"}],
        }
        self.assertEqual(extract_dates_from_ds_warranties(ds_sample), ("", "2024-01-29"))

        epoch_sample = {
            "EntireWarrantyPeriod": {"Start": 1548806400000, "End": 1706486400000}
        }
        self.assertEqual(extract_dates_from_ds_warranties(epoch_sample), ("2019-01-30", "2024-01-29"))

    def test_extract_dates_from_warranty_cells_ignores_battery_when_machine_present(self) -> None:
        cells = [
            {"title": "1Y On-site NBD + Premier Support", "props": {"Start Date": "2019-01-30", "End Date": "2020-01-29"}},
            {"title": "5Y On-site, 9X5", "props": {"Start Date": "2019-01-30", "End Date": "2024-01-29"}},
            {"title": "1YR Battery (On-site Warranty)", "props": {"Start Date": "2019-01-30", "End Date": "2020-01-29"}},
        ]
        self.assertEqual(extract_dates_from_warranty_cells(cells), ("2019-01-30", "2024-01-29"))

    def test_resolve_lenovo_config_ignores_empty_strings(self) -> None:
        cfg = resolve_lenovo_config(
            {
                "vendors": {
                    "Lenovo": {
                        "url": "",
                        "date_format": "",
                        "selectors": {"serial_input": "", "submit_button": ""},
                    }
                }
            }
        )
        self.assertEqual(cfg["url"], "https://pcsupport.lenovo.com/in/en/warranty-lookup")
        self.assertEqual(cfg["selectors"]["serial_input"], DEFAULT_LENOVO_SELECTORS["serial_input"])
        self.assertIn("get_ibase_info", cfg["api_endpoints"])

    def test_resolve_lenovo_config_rejects_non_https_urls(self) -> None:
        for bad_url in ("http://pcsupport.lenovo.com/in/en/warranty-lookup", "ftp://lenovo.com", "//evil.com"):
            with self.assertRaises(ValueError):
                resolve_lenovo_config({"url": bad_url})
            with self.assertRaises(ValueError):
                resolve_lenovo_config({"vendors": {"Lenovo": {"url": bad_url}}})

        for bad_ep in ("http://pcsupport.lenovo.com/api/v4/mse/getproducts", "//evil.com/api"):
            with self.assertRaises(ValueError):
                resolve_lenovo_config({"api_endpoints": {"get_products": bad_ep}})
            with self.assertRaises(ValueError):
                LenovoAdapter._locale_and_endpoint_url(
                    "https://pcsupport.lenovo.com/in/en/warranty-lookup",
                    bad_ep,
                )


class TestLenovoAdapterMockedFlows(unittest.TestCase):
    def setUp(self) -> None:
        self.adapter = LenovoAdapter()
        self.cfg = {"max_retries": 0, "timeouts": {"response_ms": 2000}}

    def test_valid_start_and_end_from_ibase(self) -> None:
        def scenario(p: _FakePage) -> None:
            p.url = "https://pcsupport.lenovo.com/in/en/products/laptops/thinkpad/20lt/pg01gtb2/warranty"
            p.emit_response(
                _FakeResponse(
                    "https://pcsupport.lenovo.com/in/en/api/v4/upsell/redport/getIbaseInfo",
                    200,
                    {
                        "code": 0,
                        "data": {
                            "baseWarranties": [{"category": "MACHINE", "startDate": "2019-01-30", "endDate": "2022-01-29"}],
                            "upgradeWarranties": [{"category": "MACHINE", "startDate": "2019-01-30", "endDate": "2024-01-29"}],
                        },
                    },
                )
            )

        res = self.adapter.lookup("pg01gtb2", _FakePage(scenario), self.cfg)
        self.assertEqual(res.status, STATUS_OK)
        self.assertEqual(res.serial_number, "PG01GTB2")
        self.assertEqual(res.brand, "Lenovo")
        self.assertEqual(res.warranty_start, "30-01-2019")
        self.assertEqual(res.warranty_end, "29-01-2024")
        self.assertEqual(res.error, "")

    def test_end_date_only_sets_missing_start_message(self) -> None:
        def scenario(p: _FakePage) -> None:
            p.url = "https://pcsupport.lenovo.com/in/en/products/laptops/thinkpad/20lt/mp123456/warranty"
            p.emit_response(
                _FakeResponse(
                    "https://pcsupport.lenovo.com/in/en/api/v4/upsell/redport/getIbaseInfo",
                    200,
                    {
                        "code": 0,
                        "data": {
                            "baseWarranties": [{"category": "MACHINE", "startDate": "", "endDate": "2027-08-15"}],
                        },
                    },
                )
            )

        res = self.adapter.lookup("MP123456", _FakePage(scenario), self.cfg)
        self.assertEqual(res.status, STATUS_OK)
        self.assertEqual(res.warranty_start, "")
        self.assertEqual(res.warranty_end, "15-08-2027")
        self.assertEqual(res.error, START_DATE_MISSING_MSG)

    def test_not_found_inline_and_basic_lookup(self) -> None:
        def inline_scenario(p: _FakePage) -> None:
            p._locators[DEFAULT_LENOVO_SELECTORS["error_message"]] = _FakeLocator(
                [{"visible": True, "text": "Sorry, no products were found that match that query."}]
            )
            p.emit_response(
                _FakeResponse("https://pcsupport.lenovo.com/in/en/api/v4/mse/getproducts?productId=PG000000", 200, [])
            )

        res1 = self.adapter.lookup("PG000000", _FakePage(inline_scenario), self.cfg)
        self.assertEqual(res1.status, STATUS_NOT_FOUND)
        self.assertEqual(res1.warranty_start, "")
        self.assertEqual(res1.warranty_end, "")

        def basic_scenario(p: _FakePage) -> None:
            p.url = "https://pcsupport.lenovo.com/in/en/basicwarrantylookup?sn=INVALID1"
            p._basic_text = "Product Information\nSerial Number\nINVALID1\nStatus\nNot Entitled"
            p.emit_response(
                _FakeResponse(
                    "https://pcsupport.lenovo.com/in/en/api/v4/warranty/getwarrantyandrepair?productid=INVALID1.ibase",
                    200,
                    {"Warranty": {"Status": False, "BaseWarranties": [], "UpmaWarranties": []}},
                )
            )

        res2 = self.adapter.lookup("INVALID1", _FakePage(basic_scenario), self.cfg)
        self.assertEqual(res2.status, STATUS_NOT_FOUND)

    def test_multiple_machine_types_returns_product_id_not_available(self) -> None:
        def multi_mt_scenario(p: _FakePage) -> None:
            p.emit_response(
                _FakeResponse(
                    "https://pcsupport.lenovo.com/in/en/api/v4/mse/getproducts?productId=PF123456",
                    200,
                    [
                        {"Id": "PATH/A/PF123456", "Name": "Model A", "Type": "Product.MachineType"},
                        {"Id": "PATH/B/PF123456", "Name": "Model B", "Type": "Product.MachineType"},
                    ],
                )
            )

        res = self.adapter.lookup("PF123456", _FakePage(multi_mt_scenario), self.cfg)
        self.assertEqual(res.status, STATUS_PRODUCT_ID_NOT_AVAILABLE)

    def test_short_serial_format_rejected_by_lenovo(self) -> None:
        def short_scenario(p: _FakePage) -> None:
            p._locators[DEFAULT_LENOVO_SELECTORS["error_message"]] = _FakeLocator(
                [{"visible": True, "text": "Format is incorrect - Need help finding your serial number?"}]
            )

        page = _FakePage(short_scenario)
        orig_goto = page.goto

        def goto_with_disabled_submit(url: str, **kwargs: Any) -> None:
            orig_goto(url, **kwargs)
            page._locators[DEFAULT_LENOVO_SELECTORS["submit_button"]] = _FakeLocator(
                [{"visible": True, "disabled": True}]
            )

        page.goto = goto_with_disabled_submit  # type: ignore[method-assign]
        res = self.adapter.lookup("20LT", page, self.cfg)
        self.assertEqual(res.status, STATUS_INVALID_SERIAL_FORMAT)

    def test_ds_warranties_and_dom_cell_fallbacks(self) -> None:
        def ds_scenario(p: _FakePage) -> None:
            p.url = "https://pcsupport.lenovo.com/in/en/products/laptops/thinkpad/20lt/pf111111/warranty"
            p._ds_warranties = {
                "BaseWarranties": [{"Category": "MACHINE", "Start": "2022-03-10", "End": "2025-03-09"}]
            }

        res_ds = self.adapter.lookup("PF111111", _FakePage(ds_scenario), self.cfg)
        self.assertEqual(res_ds.status, STATUS_OK)
        self.assertEqual(res_ds.warranty_start, "10-03-2022")
        self.assertEqual(res_ds.warranty_end, "09-03-2025")

        def dom_scenario(p: _FakePage) -> None:
            p.url = "https://pcsupport.lenovo.com/in/en/products/laptops/thinkpad/20lt/pf222222/warranty"
            p._cells = [
                {"title": "3Y On-site", "props": {"Start Date": "2021-06-01", "End Date": "2024-05-31"}}
            ]

        res_dom = self.adapter.lookup("PF222222", _FakePage(dom_scenario), self.cfg)
        self.assertEqual(res_dom.status, STATUS_OK)
        self.assertEqual(res_dom.warranty_start, "01-06-2021")
        self.assertEqual(res_dom.warranty_end, "31-05-2024")

    def test_captcha_skip_and_continue_flows(self) -> None:
        def captcha_page_scenario(p: _FakePage) -> None:
            p._body_text = "Verify you are human to continue"

        page_skip = _FakePage(lambda p: None)
        page_skip._body_text = "Verify you are human to continue"
        res_skip = self.adapter.lookup(
            "PG01GTB2",
            page_skip,
            self.cfg,
            captcha_handler=lambda brand, serial, msg: CaptchaAction.SKIP,
        )
        self.assertEqual(res_skip.status, STATUS_CAPTCHA_SKIPPED)
        self.assertTrue(page_skip.brought_to_front)

        # Continue flow: initial challenge clears when user solves it before submitting
        def continue_scenario(p: _FakePage) -> None:
            p.url = "https://pcsupport.lenovo.com/in/en/products/laptops/thinkpad/20lt/pg01gtb2/warranty"
            p._body_text = "Warranty & Services"
            p.emit_response(
                _FakeResponse(
                    "https://pcsupport.lenovo.com/in/en/api/v4/upsell/redport/getIbaseInfo",
                    200,
                    {"code": 0, "data": {"baseWarranties": [{"category": "MACHINE", "startDate": "2023-05-01", "endDate": "2026-04-30"}]}},
                )
            )

        page_cont = _FakePage(continue_scenario)
        page_cont._body_text = "Verify you are human"

        def solve_on_continue(brand: str, serial: str, msg: str) -> CaptchaAction:
            page_cont._body_text = "Search By Serial Number"
            return CaptchaAction.CONTINUE

        res_cont = self.adapter.lookup("PG01GTB2", page_cont, self.cfg, captcha_handler=solve_on_continue)
        self.assertEqual(res_cont.status, STATUS_OK)
        self.assertEqual(res_cont.warranty_start, "01-05-2023")
        self.assertEqual(res_cont.warranty_end, "30-04-2026")

    def test_mid_lookup_captcha_resets_deadline_and_resubmits(self) -> None:
        # Case 1: Challenge happens after submit on warranty-lookup#/ (products=None) and
        # user takes 0.15s (> response_ms=50ms) to solve; CONTINUE must reset deadline and re-submit.
        submit_calls = {"count": 0}

        def mid_challenge_scenario(p: _FakePage) -> None:
            submit_calls["count"] += 1
            if submit_calls["count"] == 1:
                p.emit_response(
                    _FakeResponse(
                        "https://pcsupport.lenovo.com/in/en/api/v4/mse/getproducts?productId=PG01GTB2",
                        403,
                        None,
                    )
                )
                p._body_text = "Verify you are human"
                return
            p.url = "https://pcsupport.lenovo.com/in/en/products/laptops/thinkpad/20lt/pg01gtb2/warranty"
            p._body_text = "Warranty & Services"
            p.emit_response(
                _FakeResponse(
                    "https://pcsupport.lenovo.com/in/en/api/v4/upsell/redport/getIbaseInfo",
                    200,
                    {"code": 0, "data": {"baseWarranties": [{"category": "MACHINE", "startDate": "2024-02-01", "endDate": "2027-01-31"}]}},
                )
            )

        page_slow = _FakePage(mid_challenge_scenario)

        def slow_solve(brand: str, serial: str, msg: str) -> CaptchaAction:
            time.sleep(0.15)
            page_slow._body_text = "Search By Serial Number"
            return CaptchaAction.CONTINUE

        res_slow = self.adapter.lookup(
            "PG01GTB2",
            page_slow,
            {"max_retries": 0, "timeouts": {"response_ms": 50}},
            captcha_handler=slow_solve,
        )
        self.assertEqual(submit_calls["count"], 2)
        self.assertEqual(res_slow.status, STATUS_OK)
        self.assertEqual(res_slow.warranty_start, "01-02-2024")
        self.assertEqual(res_slow.warranty_end, "31-01-2027")

        # Case 2: Challenge clears directly to product page during slow (> response_ms) solve
        def direct_product_after_captcha(p: _FakePage) -> None:
            p.emit_response(
                _FakeResponse(
                    "https://pcsupport.lenovo.com/in/en/api/v4/mse/getproducts?productId=R90MNVU1",
                    429,
                    None,
                )
            )
            p._body_text = "Verify you are human"

        page_direct = _FakePage(direct_product_after_captcha)

        def slow_solve_nav(brand: str, serial: str, msg: str) -> CaptchaAction:
            time.sleep(0.15)
            page_direct._body_text = "Warranty & Services"
            page_direct.url = "https://pcsupport.lenovo.com/in/en/products/laptops/thinkpad/20fr/r90mnvu1/warranty"
            page_direct.emit_response(
                _FakeResponse(
                    "https://pcsupport.lenovo.com/in/en/api/v4/upsell/redport/getIbaseInfo",
                    200,
                    {"code": 0, "data": {"baseWarranties": [{"category": "MACHINE", "startDate": "2020-06-15", "endDate": "2023-06-14"}]}},
                )
            )
            return CaptchaAction.CONTINUE

        res_direct = self.adapter.lookup(
            "R90MNVU1",
            page_direct,
            {"max_retries": 0, "timeouts": {"response_ms": 50}},
            captcha_handler=slow_solve_nav,
        )
        self.assertEqual(res_direct.status, STATUS_OK)
        self.assertEqual(res_direct.warranty_start, "15-06-2020")
        self.assertEqual(res_direct.warranty_end, "14-06-2023")

    def test_timeout_returns_error(self) -> None:
        res = self.adapter.lookup(
            "PG01GTB2",
            _FakePage(lambda p: None),
            {"max_retries": 0, "timeouts": {"response_ms": 100}},
        )
        self.assertEqual(res.status, STATUS_ERROR)

    def test_non_https_config_returns_error_without_navigation(self) -> None:
        goto_calls: List[str] = []
        page = _FakePage(lambda p: None)
        orig_goto = page.goto

        def track_goto(url: str, **kwargs: Any) -> None:
            goto_calls.append(url)
            orig_goto(url, **kwargs)

        page.goto = track_goto  # type: ignore[method-assign]
        res_url = self.adapter.lookup(
            "PG01GTB2",
            page,
            {"url": "http://pcsupport.lenovo.com/in/en/warranty-lookup"},
        )
        self.assertEqual(res_url.status, STATUS_ERROR)
        self.assertIn("https://", res_url.error)
        self.assertEqual(goto_calls, [])

        res_ep = self.adapter.lookup(
            "PG01GTB2",
            page,
            {"api_endpoints": {"get_products": "http://evil.example/api"}},
        )
        self.assertEqual(res_ep.status, STATUS_ERROR)
        self.assertIn("https://", res_ep.error)
        self.assertEqual(goto_calls, [])

    def test_truncated_hydration_input_is_retried_before_submit(self) -> None:
        attempts = {"typed": 0, "submitted_val": ""}

        def type_hook(value: str) -> str:
            attempts["typed"] += 1
            if attempts["typed"] == 1:
                return value[:6]  # simulate SPA hydration dropping trailing characters
            return value

        def scenario(p: _FakePage) -> None:
            attempts["submitted_val"] = p.locator(DEFAULT_LENOVO_SELECTORS["serial_input"]).first.input_value()
            p._locators[DEFAULT_LENOVO_SELECTORS["error_message"]] = _FakeLocator(
                [{"visible": True, "text": "Sorry, no products were found that match that query."}]
            )
            p.emit_response(
                _FakeResponse("https://pcsupport.lenovo.com/in/en/api/v4/mse/getproducts?productId=PG000000", 200, [])
            )

        page = _FakePage(scenario)
        orig_goto = page.goto

        def goto_with_hydration_drop(url: str, **kwargs: Any) -> None:
            orig_goto(url, **kwargs)
            page._locators[DEFAULT_LENOVO_SELECTORS["serial_input"]] = _FakeLocator(
                [{"visible": True, "type_hook": type_hook}],
                on_press=lambda _k: scenario(page),
            )

        page.goto = goto_with_hydration_drop  # type: ignore[method-assign]
        res = self.adapter.lookup("PG000000", page, self.cfg)
        self.assertEqual(attempts["typed"], 2)
        self.assertEqual(attempts["submitted_val"], "PG000000")
        self.assertEqual(res.status, STATUS_NOT_FOUND)


@unittest.skipIf(os.environ.get("SKIP_LIVE_VENDOR_TESTS") == "1", "Live vendor tests skipped by env")
class TestLenovoAdapterLiveChromium(unittest.TestCase):
    """Live Playwright Chromium tests against Lenovo's public warranty lookup."""

    @classmethod
    def setUpClass(cls) -> None:
        from playwright.sync_api import sync_playwright

        cls._pw = sync_playwright().start()
        cls._browser = cls._pw.chromium.launch(headless=False)
        cls._context = cls._browser.new_context(viewport={"width": 1366, "height": 850})
        cls._page = cls._context.new_page()
        cls._adapter = LenovoAdapter()
        cls._config = get_vendor_config(load_config(), "Lenovo")
        cls._logger = logging.getLogger("test_lenovo_live")

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            cls._browser.close()
        finally:
            cls._pw.stop()

    def test_01_live_invalid_serial_inline_not_found(self) -> None:
        res = self._adapter.lookup("PG000000", self._page, self._config, logger=self._logger)
        self.assertEqual(res.brand, "Lenovo")
        self.assertEqual(res.status, STATUS_NOT_FOUND)
        self.assertEqual(res.warranty_start, "")
        self.assertEqual(res.warranty_end, "")
        time.sleep(3.5)

    def test_02_live_invalid_serial_basic_lookup_not_found(self) -> None:
        res = self._adapter.lookup("INVALID1", self._page, self._config, logger=self._logger)
        self.assertEqual(res.brand, "Lenovo")
        self.assertEqual(res.status, STATUS_NOT_FOUND)
        self.assertEqual(res.warranty_start, "")
        self.assertEqual(res.warranty_end, "")
        time.sleep(3.5)

    def test_03_live_public_example_pg01gtb2(self) -> None:
        res = self._adapter.lookup("PG01GTB2", self._page, self._config, logger=self._logger)
        self.assertEqual(res.brand, "Lenovo")
        self.assertEqual(res.status, STATUS_OK)
        self.assertEqual(res.warranty_start, "30-01-2019")
        self.assertEqual(res.warranty_end, "29-01-2024")
        self.assertEqual(res.error, "")
        time.sleep(3.5)

    def test_04_live_public_example_r90mnvu1(self) -> None:
        res = self._adapter.lookup("R90MNVU1", self._page, self._config, logger=self._logger)
        self.assertEqual(res.brand, "Lenovo")
        self.assertEqual(res.status, STATUS_OK)
        self.assertEqual(res.warranty_start, "27-01-2017")
        self.assertEqual(res.warranty_end, "26-01-2020")
        self.assertEqual(res.error, "")


if __name__ == "__main__":
    unittest.main(verbosity=2)
