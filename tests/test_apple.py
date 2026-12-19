"""Unit, mocked, and live Chromium tests for AppleAdapter."""

from __future__ import annotations

import os
import unittest
from typing import Any, Callable, Dict, List, Optional

from core.config_loader import get_vendor_config, load_config
from core.models import (
    START_DATE_MISSING_MSG,
    STATUS_CAPTCHA_SKIPPED,
    STATUS_INVALID_SERIAL_FORMAT,
    STATUS_MANUAL_CHECK_NEEDED,
    STATUS_NOT_FOUND,
    STATUS_OK,
    CaptchaAction,
)
from vendors.apple import (
    AppleAdapter,
    DEFAULT_APPLE_SELECTORS,
    extract_apple_coverage_from_text,
    resolve_apple_config,
)


class _FakeLocator:
    def __init__(self, items: Optional[List[Dict[str, Any]]] = None, on_click=None) -> None:
        self._items = items or []
        self._on_click = on_click

    @property
    def first(self) -> "_FakeLocator":
        return _FakeLocator(self._items[:1], on_click=self._on_click)

    def count(self) -> int:
        return len(self._items)

    def nth(self, idx: int) -> "_FakeLocator":
        return _FakeLocator([self._items[idx]] if 0 <= idx < len(self._items) else [], on_click=self._on_click)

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
            self._items[0]["value"] = value

    def evaluate(self, script: str, arg: Any = None) -> Any:
        return None


class _FakeResponse:
    def __init__(self, url: str, status: int = 200, json_data: Any = None) -> None:
        self.url = url
        self.status = status
        self._json_data = json_data

    def json(self) -> Any:
        return self._json_data


class _FakePage:
    def __init__(self, on_submit: Optional[Callable[["_FakePage"], None]] = None) -> None:
        self.url = "https://checkcoverage.apple.com/?locale=en_IN"
        self._body_text = "Or, enter a serial number"
        self._listeners: Dict[str, List[Callable[[Any], None]]] = {}
        self._locators: Dict[str, _FakeLocator] = {}
        self._on_submit = on_submit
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
            DEFAULT_APPLE_SELECTORS["serial_input"]: _FakeLocator([{"visible": True, "value": ""}]),
            DEFAULT_APPLE_SELECTORS["captcha_input"]: _FakeLocator([{"visible": True, "value": ""}]),
            DEFAULT_APPLE_SELECTORS["captcha_indicator"]: _FakeLocator([{"visible": True}]),
            DEFAULT_APPLE_SELECTORS["submit_button"]: _FakeLocator(
                [{"visible": True, "disabled": False}],
                on_click=lambda: self._on_submit(self) if self._on_submit else None,
            ),
        }

    def wait_for_selector(self, selector: str, timeout: int = 15000) -> None:
        return None

    def wait_for_timeout(self, ms: int) -> None:
        return None

    def bring_to_front(self) -> None:
        self.brought_to_front = True

    def locator(self, selector: str) -> _FakeLocator:
        return self._locators.get(selector, _FakeLocator([]))

    def evaluate(self, script: str, arg: Any = None) -> Any:
        if "document.body" in script:
            return self._body_text
        return None


class TestAppleParsingHelpers(unittest.TestCase):
    def test_extract_end_date_only_sets_missing_start_message(self) -> None:
        body = (
            "MacBook Pro (14-inch)\n"
            "Serial Number: C02CG123MD6R\n"
            "Valid Purchase Date\n"
            "Repairs and Service Coverage: Active\n"
            "Estimated Expiration Date: December 31, 2026\n"
        )
        res = extract_apple_coverage_from_text(
            body, "https://checkcoverage.apple.com/coverage?locale=en_IN", serial="C02CG123MD6R"
        )
        assert res is not None
        self.assertEqual(res.status, STATUS_OK)
        self.assertEqual(res.warranty_start, "")
        self.assertEqual(res.warranty_end, "31-12-2026")
        self.assertEqual(res.error, START_DATE_MISSING_MSG)

    def test_extract_expired_without_date_returns_manual_check_needed(self) -> None:
        body = "MacBook Air\nRepairs and Service Coverage: Expired\n"
        res = extract_apple_coverage_from_text(
            body, "https://checkcoverage.apple.com/coverage?locale=en_IN", serial="C02CG123MD6R"
        )
        assert res is not None
        self.assertEqual(res.status, STATUS_MANUAL_CHECK_NEEDED)

    def test_extract_error_route_is_not_found(self) -> None:
        res = extract_apple_coverage_from_text(
            "Unable to verify serial number. Please try again.",
            "https://checkcoverage.apple.com/error?errorCode=INVALID&locale=en_IN",
            serial="C02CG123MD6R",
        )
        assert res is not None
        self.assertEqual(res.status, STATUS_NOT_FOUND)

    def test_config_merge_preserves_defaults(self) -> None:
        cfg = resolve_apple_config({"vendors": {"Apple": {"url": "", "selectors": {"serial_input": ""}}}})
        self.assertEqual(cfg["url"], "https://checkcoverage.apple.com/")
        self.assertEqual(cfg["selectors"]["serial_input"], "#serial-number-input")


class TestAppleAdapterMockedFlows(unittest.TestCase):
    def setUp(self) -> None:
        self.adapter = AppleAdapter()
        self.cfg = {"max_retries": 0, "timeouts": {"response_ms": 1000}}

    def test_invalid_serial_rejected_locally(self) -> None:
        res = self.adapter.lookup("SC/19-20/064906", _FakePage(), self.cfg)
        self.assertEqual(res.status, STATUS_INVALID_SERIAL_FORMAT)

    def test_captcha_skip_returns_captcha_skipped(self) -> None:
        page = _FakePage()
        res = self.adapter.lookup(
            "C02CG123MD6R",
            page,
            self.cfg,
            captcha_handler=lambda _b, _s, _m: CaptchaAction.SKIP,
        )
        self.assertTrue(page.brought_to_front)
        self.assertEqual(res.status, STATUS_CAPTCHA_SKIPPED)

    def test_captcha_continue_submits_and_parses_coverage(self) -> None:
        def on_submit(p: _FakePage) -> None:
            p.url = "https://checkcoverage.apple.com/coverage?locale=en_IN"
            p._body_text = "Estimated Expiration Date: November 15, 2027"
            p._locators.pop(DEFAULT_APPLE_SELECTORS["captcha_indicator"], None)

        page = _FakePage(on_submit=on_submit)

        def user_solves(_b: str, _s: str, _m: str) -> CaptchaAction:
            page._locators[DEFAULT_APPLE_SELECTORS["captcha_input"]].first._items[0]["value"] = "ABCD"
            return CaptchaAction.CONTINUE

        res = self.adapter.lookup("C02CG123MD6R", page, self.cfg, captcha_handler=user_solves)
        self.assertEqual(res.status, STATUS_OK)
        self.assertEqual(res.warranty_start, "")
        self.assertEqual(res.warranty_end, "15-11-2027")
        self.assertEqual(res.error, START_DATE_MISSING_MSG)

    def test_inline_captcha_retry_then_not_found(self) -> None:
        rounds = {"n": 0}

        def on_submit(p: _FakePage) -> None:
            rounds["n"] += 1
            if rounds["n"] == 1:
                p.emit_response(
                    _FakeResponse(
                        "https://checkcoverage.apple.com/api/v1/captchaValidate?locale=en_IN",
                        400,
                        {"error": {"type": "INLINE", "message": "Invalid code"}},
                    )
                )
            else:
                p.url = "https://checkcoverage.apple.com/error?locale=en_IN"
                p._body_text = "Unable to verify serial number. Please try again."

        page = _FakePage(on_submit=on_submit)

        def user_solves(_b: str, _s: str, _m: str) -> CaptchaAction:
            page._locators[DEFAULT_APPLE_SELECTORS["captcha_input"]].first._items[0]["value"] = "XY12"
            return CaptchaAction.CONTINUE

        res = self.adapter.lookup("C02CG123MD6R", page, self.cfg, captcha_handler=user_solves)
        self.assertEqual(rounds["n"], 2)
        self.assertEqual(res.status, STATUS_NOT_FOUND)


@unittest.skipIf(os.environ.get("SKIP_LIVE_VENDOR_TESTS") == "1", "Live vendor tests skipped by env")
class TestAppleAdapterLiveChromium(unittest.TestCase):
    """Live Chromium verification of form fill + CAPTCHA pause + Skip (never auto-solves CAPTCHA)."""

    def test_live_form_loads_fills_serial_and_triggers_captcha_handler(self) -> None:
        from playwright.sync_api import sync_playwright

        cfg = get_vendor_config(load_config(), "Apple")
        adapter = AppleAdapter()
        prompted: List[str] = []

        def skip_handler(brand: str, serial: str, msg: str) -> CaptchaAction:
            prompted.append(f"{brand}:{serial}:{msg}")
            return CaptchaAction.SKIP

        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=False)
            context = browser.new_context(viewport={"width": 1366, "height": 850})
            page = context.new_page()
            try:
                res = adapter.lookup("C02CG123MD6R", page, cfg, captcha_handler=skip_handler)
                self.assertEqual(len(prompted), 1)
                self.assertEqual(res.brand, "Apple")
                self.assertEqual(res.status, STATUS_CAPTCHA_SKIPPED)
                self.assertEqual(
                    page.locator("#serial-number-input").first.input_value(),
                    "C02CG123MD6R",
                )
            finally:
                browser.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
