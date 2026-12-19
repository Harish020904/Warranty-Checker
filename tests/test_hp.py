"""Unit/mock and live Playwright+Chromium tests for HPAdapter."""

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
    STATUS_MANUAL_CHECK_NEEDED,
    STATUS_NOT_FOUND,
    STATUS_OK,
    STATUS_PRODUCT_ID_NOT_AVAILABLE,
    CaptchaAction,
)
from vendors.hp import (
    DEFAULT_HP_DATE_FORMAT,
    DEFAULT_HP_SELECTORS,
    DEFAULT_HP_URL,
    HPAdapter,
    extract_hp_warranty_from_dom_items,
    extract_hp_warranty_from_specs,
    resolve_hp_config,
)


class _FakeLocator:
    """Minimal Playwright Locator stub for HPAdapter unit tests."""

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
    """Controllable Playwright Page stub driving real HPAdapter.lookup branches."""

    def __init__(self, scenario_fn: Callable[["_FakePage"], None]):
        self.url = "about:blank"
        self._title = "Official HP® Warranty Check - India | HP® Support"
        self._body_text = "Check your warranty or service status"
        self._listeners: Dict[str, List[Callable[[Any], None]]] = {}
        self._locators: Dict[str, _FakeLocator] = {}
        self._dom_items: List[Dict[str, str]] = []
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
        self.url = url
        self._locators = {
            DEFAULT_HP_SELECTORS["serial_input"]: _FakeLocator(
                [{"visible": True}],
                on_press=lambda _key: self._scenario_fn(self),
            ),
            DEFAULT_HP_SELECTORS["submit_button"]: _FakeLocator(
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
        if "querySelectorAll(sel)" in script:
            return self._dom_items
        return None


def _valid_specs_payload(
    serial: str = "HU265BM18V",
    start: str = "2015-09-03T00:00:00Z",
    end: str = "2016-09-02T00:00:00Z",
    entitlements: Optional[List[Dict[str, Any]]] = None,
    state: str = "OW",
    status_code: int = 5,
) -> Dict[str, Any]:
    return {
        "code": 200,
        "status": "OK",
        "message": "Success",
        "data": {
            "devices": [
                {
                    "productSpecs": {
                        "code": 200,
                        "status": "OK",
                        "message": "Success",
                        "data": {"serialNumber": serial},
                    },
                    "warranty": {
                        "code": 200,
                        "status": "OK",
                        "message": "Success",
                        "data": {
                            "serialNumber": serial,
                            "state": state,
                            "statusCode": status_code,
                            "warrantyStartDate": start,
                            "warrantyEndDate": end,
                            "entitlements": entitlements or [],
                        },
                    },
                }
            ]
        },
    }


class TestHPParsingHelpers(unittest.TestCase):
    def test_resolve_hp_config_ignores_empty_strings(self) -> None:
        cfg = resolve_hp_config(
            {
                "max_retries": 3,
                "timeouts": {"response_ms": 25000},
                "vendors": {
                    "HP": {
                        "url": "",
                        "date_format": "",
                        "selectors": {
                            "serial_input": "",
                            "submit_button": "button.custom",
                            "product_id_input": "",
                        },
                        "api_endpoints": {
                            "warranty_specs": " /custom/specs ",
                        },
                    }
                },
            }
        )
        self.assertEqual(cfg["url"], DEFAULT_HP_URL)
        self.assertEqual(cfg["date_format"], DEFAULT_HP_DATE_FORMAT)
        self.assertEqual(cfg["selectors"]["serial_input"], DEFAULT_HP_SELECTORS["serial_input"])
        self.assertEqual(cfg["selectors"]["submit_button"], "button.custom")
        self.assertEqual(cfg["api_endpoints"]["warranty_specs"], "/custom/specs")
        self.assertEqual(cfg["timeouts"]["response_ms"], 25000)
        self.assertEqual(cfg["max_retries"], 3)

    def test_extract_valid_start_and_end_from_specs(self) -> None:
        payload = _valid_specs_payload(
            serial="HU265BM18V",
            start="2015-09-03T00:00:00Z",
            end="2016-09-02T00:00:00Z",
        )
        res = extract_hp_warranty_from_specs(payload, serial="HU265BM18V")
        self.assertIsNotNone(res)
        assert res is not None
        self.assertEqual(res.status, STATUS_OK)
        self.assertEqual(res.warranty_start, "03-09-2015")
        self.assertEqual(res.warranty_end, "02-09-2016")
        self.assertEqual(res.error, "")

    def test_extract_end_date_only_sets_missing_start_message(self) -> None:
        payload = _valid_specs_payload(
            serial="5CG1234567",
            start="",
            end="2026-12-10T00:00:00Z",
            state="IW",
            status_code=2,
        )
        res = extract_hp_warranty_from_specs(payload, serial="5CG1234567")
        assert res is not None
        self.assertEqual(res.status, STATUS_OK)
        self.assertEqual(res.warranty_start, "")
        self.assertEqual(res.warranty_end, "10-12-2026")
        self.assertEqual(res.error, START_DATE_MISSING_MSG)

    def test_extract_entitlements_span_fallback(self) -> None:
        payload = _valid_specs_payload(
            serial="5CG1234567",
            start="",
            end="",
            entitlements=[
                {
                    "warrantyStartDate": "2022-12-11T00:00:00Z",
                    "warrantyEndDate": "2023-03-10T00:00:00Z",
                },
                {
                    "warrantyStartDate": "2022-12-11T00:00:00Z",
                    "warrantyEndDate": "2023-12-10T00:00:00Z",
                },
            ],
        )
        res = extract_hp_warranty_from_specs(payload, serial="5CG1234567")
        assert res is not None
        self.assertEqual(res.status, STATUS_OK)
        self.assertEqual(res.warranty_start, "11-12-2022")
        self.assertEqual(res.warranty_end, "10-12-2023")

    def test_extract_406_never_guesses_candidate_product_number(self) -> None:
        # Exact pattern observed on 5CG0000000 / HU265BM18V without PN:
        # warranty.data contains altProductNumber="T6E76LA" and state="MI" while productSpecs.code=406.
        payload = {
            "code": 200,
            "data": {
                "devices": [
                    {
                        "productSpecs": {
                            "code": 406,
                            "status": "NOT_ACCEPTABLE",
                            "message": "Multiple products, need PN",
                            "data": {"errorItems": ["Error from Verify API", "Multiple devices in verify response"]},
                        },
                        "warranty": {
                            "code": 200,
                            "data": {
                                "altProductNumber": "T6E76LA",
                                "productNumber": "T6E76LA",
                                "serialNumber": "5CG0000000",
                                "state": "MI",
                                "statusCode": 6,
                                "status": "Missing information",
                            },
                        },
                    }
                ]
            },
        }
        res = extract_hp_warranty_from_specs(payload, serial="5CG0000000")
        assert res is not None
        self.assertEqual(res.status, STATUS_PRODUCT_ID_NOT_AVAILABLE)
        self.assertEqual(res.warranty_start, "")
        self.assertEqual(res.warranty_end, "")

    def test_extract_204_ignores_mismatched_warranty_dates(self) -> None:
        # Exact pattern observed on HU265BM18V + wrong PN 7NM78PA:
        # warranty.data carries dates for 7NM78PA#ACJ while productSpecs.code=204.
        payload = {
            "code": 200,
            "data": {
                "devices": [
                    {
                        "productSpecs": {
                            "code": 204,
                            "status": "NO_CONTENT",
                            "message": "Device not found, PN not matching with SN",
                        },
                        "warranty": {
                            "code": 200,
                            "data": {
                                "altProductNumber": "7NM78PA#ACJ",
                                "warrantyStartDate": "2023-10-31T00:00:00Z",
                                "warrantyEndDate": "2023-10-31T00:00:00Z",
                                "state": "OW",
                                "statusCode": 5,
                            },
                        },
                    }
                ]
            },
        }
        res = extract_hp_warranty_from_specs(payload, serial="HU265BM18V")
        assert res is not None
        self.assertEqual(res.status, STATUS_NOT_FOUND)
        self.assertEqual(res.warranty_start, "")
        self.assertEqual(res.warranty_end, "")

    def test_extract_500_and_subscription_lr(self) -> None:
        err_payload = {
            "code": 200,
            "data": {
                "devices": [
                    {
                        "productSpecs": {"code": 500, "message": "Something happened..."},
                        "warranty": {"code": 200, "data": {"state": "MI", "statusCode": 6}},
                    }
                ]
            },
        }
        res_err = extract_hp_warranty_from_specs(err_payload, serial="CND0000000")
        assert res_err is not None
        self.assertEqual(res_err.status, STATUS_ERROR)

        lr_payload = _valid_specs_payload(
            serial="5CD1234567", start="", end="", state="LR", status_code=24
        )
        res_lr = extract_hp_warranty_from_specs(lr_payload, serial="5CD1234567")
        assert res_lr is not None
        self.assertEqual(res_lr.status, STATUS_MANUAL_CHECK_NEEDED)

    def test_extract_dom_fallback_items(self) -> None:
        items = [
            {"label": "Start date", "text": "December 11, 2022"},
            {"label": "End date", "text": "December 10, 2023"},
            {"label": "Start date", "text": "December 11, 2022"},
            {"label": "End date", "text": "March 10, 2023"},
        ]
        res = extract_hp_warranty_from_dom_items(items, serial="5CG0000000")
        assert res is not None
        self.assertEqual(res.status, STATUS_OK)
        self.assertEqual(res.warranty_start, "11-12-2022")
        self.assertEqual(res.warranty_end, "10-12-2023")


class TestHPAdapterMockedFlows(unittest.TestCase):
    def setUp(self) -> None:
        self.adapter = HPAdapter()
        self.cfg: Dict[str, Any] = {
            "max_retries": 0,
            "timeouts": {"page_load_ms": 5000, "selector_ms": 5000, "response_ms": 3000},
        }

    def test_invalid_serial_format_rejected_locally(self) -> None:
        page = _FakePage(lambda p: None)
        for bad in ("", "ABC", "SC/19-20/064906", "TOO LONG SERIAL 12345"):
            res = self.adapter.lookup(bad, page, self.cfg)
            self.assertEqual(res.status, STATUS_INVALID_SERIAL_FORMAT)
            self.assertEqual(res.warranty_start, "")
            self.assertEqual(res.warranty_end, "")

    def test_valid_serial_only_specs_flow(self) -> None:
        def scenario(p: _FakePage) -> None:
            p.url = "https://support.hp.com/in-en/warrantyresult/hp-laptop/1/model/2?serialnumber=5CG1234567"
            p.emit_response(
                _FakeResponse(
                    "https://support.hp.com/wcc-services/profile/devices/warranty/specs?template=WarrantyLanding",
                    200,
                    _valid_specs_payload("5CG1234567", "2022-12-11T00:00:00Z", "2023-12-10T00:00:00Z"),
                )
            )

        res = self.adapter.lookup("5CG1234567", _FakePage(scenario), self.cfg)
        self.assertEqual(res.status, STATUS_OK)
        self.assertEqual(res.warranty_start, "11-12-2022")
        self.assertEqual(res.warranty_end, "10-12-2023")
        self.assertEqual(res.error, "")

    def test_product_id_required_via_dom_prompt(self) -> None:
        def scenario(p: _FakePage) -> None:
            p._locators[DEFAULT_HP_SELECTORS["product_id_input"]] = _FakeLocator([{"visible": True}])
            p._locators[DEFAULT_HP_SELECTORS["error_message"]] = _FakeLocator(
                [
                    {
                        "visible": True,
                        "text": "This product cannot be identified using the serial number alone. Please add a product number in the field below:",
                    }
                ]
            )

        res = self.adapter.lookup("HU265BM18V", _FakePage(scenario), self.cfg)
        self.assertEqual(res.status, STATUS_PRODUCT_ID_NOT_AVAILABLE)
        self.assertEqual(res.warranty_start, "")
        self.assertEqual(res.warranty_end, "")

    def test_not_found_flow_204(self) -> None:
        def scenario(p: _FakePage) -> None:
            p.emit_response(
                _FakeResponse(
                    "https://support.hp.com/wcc-services/profile/devices/warranty/specs",
                    200,
                    {
                        "code": 200,
                        "data": {
                            "devices": [
                                {
                                    "productSpecs": {"code": 204, "status": "NO_CONTENT", "message": "Device Not Found"},
                                    "warranty": {"code": 200, "data": {"state": "UN", "statusCode": 4}},
                                }
                            ]
                        },
                    },
                )
            )

        res = self.adapter.lookup("INVALID000", _FakePage(scenario), self.cfg)
        self.assertEqual(res.status, STATUS_NOT_FOUND)

    def test_end_date_only_sets_missing_start_message(self) -> None:
        def scenario(p: _FakePage) -> None:
            p.emit_response(
                _FakeResponse(
                    "https://support.hp.com/wcc-services/profile/devices/warranty/specs",
                    200,
                    _valid_specs_payload("5CG9999999", "", "2027-01-15T00:00:00Z", state="IW", status_code=2),
                )
            )

        res = self.adapter.lookup("5CG9999999", _FakePage(scenario), self.cfg)
        self.assertEqual(res.status, STATUS_OK)
        self.assertEqual(res.warranty_start, "")
        self.assertEqual(res.warranty_end, "15-01-2027")
        self.assertEqual(res.error, START_DATE_MISSING_MSG)

    def test_captcha_skip_and_continue_flows(self) -> None:
        # 1. Visible bframe CAPTCHA + SKIP
        def skip_scenario(p: _FakePage) -> None:
            p._locators[DEFAULT_HP_SELECTORS["captcha_indicator"]] = _FakeLocator([{"visible": True}])

        p_skip = _FakePage(skip_scenario)
        res_skip = self.adapter.lookup(
            "HU265BM18V",
            p_skip,
            self.cfg,
            captcha_handler=lambda _b, _s, _m: CaptchaAction.SKIP,
        )
        self.assertTrue(p_skip.brought_to_front)
        self.assertEqual(res_skip.status, STATUS_CAPTCHA_SKIPPED)

        # 2. HTTP 403 challenge -> CONTINUE -> resolves cleanly
        calls = {"count": 0}

        def continue_scenario(p: _FakePage) -> None:
            calls["count"] += 1
            if calls["count"] == 1:
                p.emit_response(
                    _FakeResponse("https://support.hp.com/wcc-services/profile/devices/warranty/specs", 403, None)
                )
            else:
                p.emit_response(
                    _FakeResponse(
                        "https://support.hp.com/wcc-services/profile/devices/warranty/specs",
                        200,
                        _valid_specs_payload("5CG1234567", "2024-01-01T00:00:00Z", "2025-01-01T00:00:00Z"),
                    )
                )

        p_cont = _FakePage(continue_scenario)
        res_cont = self.adapter.lookup(
            "5CG1234567",
            p_cont,
            self.cfg,
            captcha_handler=lambda _b, _s, _m: CaptchaAction.CONTINUE,
        )
        self.assertTrue(p_cont.brought_to_front)
        self.assertEqual(res_cont.status, STATUS_OK)
        self.assertEqual(res_cont.warranty_start, "01-01-2024")
        self.assertEqual(res_cont.warranty_end, "01-01-2025")

    def test_mid_lookup_captcha_resets_deadline_and_resubmits(self) -> None:
        state = {"submitted": 0}

        def scenario(p: _FakePage) -> None:
            state["submitted"] += 1
            if state["submitted"] == 1:
                p._locators[DEFAULT_HP_SELECTORS["captcha_indicator"]] = _FakeLocator([{"visible": True}])
            else:
                p.emit_response(
                    _FakeResponse(
                        "https://support.hp.com/wcc-services/profile/devices/warranty/specs",
                        200,
                        _valid_specs_payload("5CG1234567", "2023-05-01T00:00:00Z", "2026-04-30T00:00:00Z"),
                    )
                )

        def slow_captcha(brand: str, serial: str, msg: str) -> CaptchaAction:
            time.sleep(0.15)  # exceeds response_ms=50ms
            page._locators.pop(DEFAULT_HP_SELECTORS["captcha_indicator"], None)
            return CaptchaAction.CONTINUE

        page = _FakePage(scenario)
        short_cfg = {"max_retries": 0, "timeouts": {"page_load_ms": 5000, "selector_ms": 5000, "response_ms": 50}}
        res = self.adapter.lookup("5CG1234567", page, short_cfg, captcha_handler=slow_captcha)
        self.assertEqual(res.status, STATUS_OK)
        self.assertEqual(res.warranty_start, "01-05-2023")
        self.assertEqual(res.warranty_end, "30-04-2026")
        self.assertEqual(state["submitted"], 2)

    def test_dom_fallback_on_warrantyresult_url(self) -> None:
        def scenario(p: _FakePage) -> None:
            p.url = "https://support.hp.com/in-en/warrantyresult/hp-245/7609934/model/7609945?serialnumber=5CG0000000"
            p._dom_items = [
                {"label": "Start date", "text": "December 11, 2022"},
                {"label": "End date", "text": "December 10, 2023"},
            ]

        res = self.adapter.lookup("5CG0000000", _FakePage(scenario), self.cfg)
        self.assertEqual(res.status, STATUS_OK)
        self.assertEqual(res.warranty_start, "11-12-2022")
        self.assertEqual(res.warranty_end, "10-12-2023")

    def test_persistent_500_retries_then_returns_error(self) -> None:
        attempts = {"count": 0}

        def scenario(p: _FakePage) -> None:
            attempts["count"] += 1
            p.emit_response(
                _FakeResponse(
                    "https://support.hp.com/wcc-services/profile/devices/warranty/specs",
                    200,
                    {
                        "code": 200,
                        "data": {
                            "devices": [
                                {
                                    "productSpecs": {"code": 500, "message": "Something happened..."},
                                    "warranty": {"code": 200, "data": {"state": "MI", "statusCode": 6}},
                                }
                            ]
                        },
                    },
                )
            )

        retry_cfg = {"max_retries": 1, "timeouts": {"page_load_ms": 5000, "selector_ms": 5000, "response_ms": 2000}}
        res = self.adapter.lookup("CND0000000", _FakePage(scenario), retry_cfg)
        self.assertEqual(attempts["count"], 2)
        self.assertEqual(res.status, STATUS_ERROR)

    def test_truncated_hydration_input_is_retried_before_submit(self) -> None:
        attempts = {"typed": 0, "submitted_val": ""}

        def type_hook(value: str) -> str:
            attempts["typed"] += 1
            return value[:4] if attempts["typed"] == 1 else value

        def scenario(p: _FakePage) -> None:
            attempts["submitted_val"] = p.locator(DEFAULT_HP_SELECTORS["serial_input"]).first.input_value()
            p.emit_response(
                _FakeResponse(
                    "https://support.hp.com/wcc-services/profile/devices/warranty/specs",
                    200,
                    {
                        "code": 200,
                        "data": {
                            "devices": [
                                {
                                    "productSpecs": {"code": 204, "status": "NO_CONTENT", "message": "Device Not Found"},
                                    "warranty": {"code": 200, "data": {"state": "UN", "statusCode": 4}},
                                }
                            ]
                        },
                    },
                )
            )

        page = _FakePage(scenario)
        orig_goto = page.goto

        def goto_with_drop(url: str, **kwargs: Any) -> None:
            orig_goto(url, **kwargs)
            page._locators[DEFAULT_HP_SELECTORS["serial_input"]] = _FakeLocator(
                [{"visible": True, "type_hook": type_hook}],
                on_press=lambda _k: scenario(page),
            )

        page.goto = goto_with_drop  # type: ignore[method-assign]
        res = self.adapter.lookup("INVALID000", page, self.cfg)
        self.assertEqual(attempts["typed"], 2)
        self.assertEqual(attempts["submitted_val"], "INVALID000")
        self.assertEqual(res.status, STATUS_NOT_FOUND)

    def test_landing_page_504_fast_fails_for_retry(self) -> None:
        navs = {"count": 0}
        waited = {"selector": False}

        def scenario(p: _FakePage) -> None:
            p.emit_response(
                _FakeResponse(
                    "https://support.hp.com/wcc-services/profile/devices/warranty/specs",
                    200,
                    _valid_specs_payload("5CG1234567", "2024-01-01T00:00:00Z", "2025-01-01T00:00:00Z"),
                )
            )

        page = _FakePage(scenario)
        orig_goto = page.goto
        orig_wait = page.wait_for_selector

        def fake_goto(url: str, **kwargs: Any) -> Any:
            navs["count"] += 1
            if navs["count"] == 1:
                return _FakeResponse(url, status=504)
            orig_goto(url, **kwargs)
            return _FakeResponse(url, status=200)

        def fake_wait(sel: str, timeout: int = 15000) -> None:
            if navs["count"] == 1:
                waited["selector"] = True
            return orig_wait(sel, timeout=timeout)

        page.goto = fake_goto  # type: ignore[method-assign]
        page.wait_for_selector = fake_wait  # type: ignore[method-assign]
        res = self.adapter.lookup("5CG1234567", page, {"max_retries": 1})
        self.assertEqual(navs["count"], 2)
        self.assertFalse(waited["selector"])
        self.assertEqual(res.status, STATUS_OK)


@unittest.skipIf(os.environ.get("SKIP_LIVE_VENDOR_TESTS") == "1", "Live vendor tests skipped by env")
class TestHPAdapterLiveChromium(unittest.TestCase):
    """Live Playwright Chromium tests against HP's public check-warranty page."""

    @classmethod
    def setUpClass(cls) -> None:
        from playwright.sync_api import sync_playwright

        cls._pw = sync_playwright().start()
        cls._browser = cls._pw.chromium.launch(headless=False)
        cls._context = cls._browser.new_context(viewport={"width": 1366, "height": 850})
        cls._page = cls._context.new_page()
        cls._adapter = HPAdapter()
        cls._config = get_vendor_config(load_config(), "HP")
        cls._logger = logging.getLogger("test_hp_live")

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            cls._browser.close()
        finally:
            cls._pw.stop()

    def test_01_live_invalid_serial_not_found(self) -> None:
        res = self._adapter.lookup("INVALID000", self._page, self._config, logger=self._logger)
        self.assertEqual(res.brand, "HP")
        self.assertEqual(res.status, STATUS_NOT_FOUND)
        self.assertEqual(res.warranty_start, "")
        self.assertEqual(res.warranty_end, "")
        time.sleep(3.5)

    def test_02_live_short_and_malformed_serials_rejected(self) -> None:
        res_short = self._adapter.lookup("ABC", self._page, self._config, logger=self._logger)
        self.assertEqual(res_short.status, STATUS_INVALID_SERIAL_FORMAT)
        res_slash = self._adapter.lookup("SC/19-20/064906", self._page, self._config, logger=self._logger)
        self.assertEqual(res_slash.status, STATUS_INVALID_SERIAL_FORMAT)

    def test_03_live_placeholder_hu265bm18v_resolves_warranty(self) -> None:
        res = self._adapter.lookup("HU265BM18V", self._page, self._config, logger=self._logger)
        self.assertEqual(res.brand, "HP")
        # HP's placeholder HU265BM18V resolves to OK (Officejet Pro 8620 as of 2026-12-17),
        # though HP has previously also returned 406 PRODUCT ID NOT AVAILABLE when multiple SKUs matched.
        self.assertIn(res.status, (STATUS_OK, STATUS_PRODUCT_ID_NOT_AVAILABLE))
        if res.status == STATUS_OK:
            self.assertRegex(res.warranty_end, r"^\d{2}-\d{2}-\d{4}$")
            if res.warranty_start:
                self.assertRegex(res.warranty_start, r"^\d{2}-\d{2}-\d{4}$")
        else:
            self.assertEqual(res.warranty_start, "")
            self.assertEqual(res.warranty_end, "")
        time.sleep(3.5)

    def test_04_live_5cg0000000_requires_product_id(self) -> None:
        res = self._adapter.lookup("5CG0000000", self._page, self._config, logger=self._logger)
        self.assertEqual(res.brand, "HP")
        self.assertEqual(res.status, STATUS_PRODUCT_ID_NOT_AVAILABLE)
        self.assertEqual(res.warranty_start, "")
        self.assertEqual(res.warranty_end, "")


if __name__ == "__main__":
    unittest.main(verbosity=2)
