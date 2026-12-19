"""Apple Check Coverage public warranty lookup adapter with human CAPTCHA pause."""

from __future__ import annotations

from copy import deepcopy
import json
import logging
import re
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple

from core.config_loader import DEFAULT_CONFIG, _deep_merge, get_vendor_config
from core.dates import parse_date
from core.models import (
    CaptchaAction,
    LookupResult,
    START_DATE_MISSING_MSG,
    STATUS_CAPTCHA_SKIPPED,
    STATUS_ERROR,
    STATUS_INVALID_SERIAL_FORMAT,
    STATUS_MANUAL_CHECK_NEEDED,
    STATUS_NOT_FOUND,
    STATUS_OK,
)
from vendors.base import CaptchaHandler, VendorAdapter

DEFAULT_APPLE_URL = "https://checkcoverage.apple.com/"
DEFAULT_APPLE_DATE_FORMAT = "%B %d, %Y"

# Apple serials are 8-18 ASCII alphanumeric characters (checkcoverage maxlength=18).
_APPLE_SERIAL_RE = re.compile(r"^[A-Z0-9]{8,18}$")

DEFAULT_APPLE_SELECTORS: Dict[str, str] = {
    "serial_input": "#serial-number-input",
    "submit_button": "button.sign-in-button[type='submit'], button[type='submit']",
    "captcha_input": "#captcha-input",
    "captcha_image": "img.captcha-image, img.form-captcha-image",
    "captcha_error": "#captcha-input_error, .form-message-wrapper",
    "captcha_indicator": "#captcha-input, img.captcha-image, iframe[src*='captcha' i]",
    "error_message": "#serial-number-input_error, .form-message-wrapper, [role='alert']",
}

DEFAULT_APPLE_API_ENDPOINTS: Dict[str, str] = {
    "captcha": "/api/v1/captcha",
    "captcha_validate": "/api/v1/captchaValidate",
}

_DATE_EXTRACT_RE = re.compile(
    r"(\d{4}-\d{2}-\d{2}|"
    r"\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{4}|"
    r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{1,2},?\s+\d{4}|"
    r"\d{1,2}[/-]\d{1,2}[/-]\d{4})",
    re.IGNORECASE,
)

_NOT_FOUND_TEXT_MARKERS: Tuple[str, ...] = (
    "unable to verify serial number",
    "unable to display coverage details",
    "serial number is not valid",
    "please enter a valid serial number",
    "we\u2019re unable to",
    "we're unable to",
    "check your service and support coverage",
    "product that has been replaced",
)

_EXPIRED_NO_DATE_MARKERS: Tuple[str, ...] = (
    "coverage expired",
    "repairs and service coverage: expired",
    "telephone technical support: expired",
)

_PURCHASE_START_LABELS: Tuple[str, ...] = (
    "purchase date",
    "purchased on",
    "coverage start",
    "start date",
)

_COVERAGE_END_LABELS: Tuple[str, ...] = (
    "estimated expiration date",
    "expiration date",
    "coverage end",
    "end date",
    "expires",
    "valid until",
)


def _merge_non_empty(defaults: Dict[str, str], overrides: Any) -> Dict[str, str]:
    merged = dict(defaults)
    if isinstance(overrides, dict):
        for key, value in overrides.items():
            if isinstance(value, str) and value.strip():
                merged[key] = value.strip()
    return merged


def resolve_apple_config(config: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Merge user/global config with verified Apple Check Coverage defaults."""
    raw = config or {}
    if isinstance(raw.get("vendors"), dict):
        base = get_vendor_config(_deep_merge(DEFAULT_CONFIG, raw), "Apple")
    else:
        base = get_vendor_config(DEFAULT_CONFIG, "Apple")
        for key, value in raw.items():
            if key in ("selectors", "api_endpoints", "timeouts"):
                continue
            if value not in (None, ""):
                base[key] = deepcopy(value)
        if isinstance(raw.get("timeouts"), dict):
            base["timeouts"] = _deep_merge(base.get("timeouts", {}), raw["timeouts"])

    raw_apple = raw.get("vendors", {}).get("Apple", {}) if isinstance(raw.get("vendors"), dict) else raw
    base["url"] = str(base.get("url") or "").strip() or DEFAULT_APPLE_URL
    base["date_format"] = str(base.get("date_format") or "").strip() or DEFAULT_APPLE_DATE_FORMAT
    base["selectors"] = _merge_non_empty(
        DEFAULT_APPLE_SELECTORS,
        raw_apple.get("selectors") if isinstance(raw_apple, dict) else None,
    )
    base["api_endpoints"] = _merge_non_empty(
        DEFAULT_APPLE_API_ENDPOINTS,
        raw_apple.get("api_endpoints") if isinstance(raw_apple, dict) else None,
    )
    return base


def _parse_apple_date(value: Any, date_hint: Optional[str]) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    if not text:
        return ""
    parsed = parse_date(text, date_hint=date_hint)
    if parsed is None and date_hint:
        parsed = parse_date(text, date_hint=None)
    return parsed.strftime("%d-%m-%Y") if parsed is not None else ""


def _contains_any(text: str, markers: Iterable[str]) -> bool:
    lowered = (text or "").lower()
    return any(marker in lowered for marker in markers)


def extract_apple_coverage_from_text(
    body_text: str,
    url: str,
    serial: str,
    date_hint: Optional[str] = DEFAULT_APPLE_DATE_FORMAT,
) -> Optional[LookupResult]:
    """Extract warranty start/end or explicit not-found/manual status from Apple coverage page text."""
    text = (body_text or "").strip()
    lowered = text.lower()
    url_lower = (url or "").lower()

    if "/error" in url_lower or _contains_any(lowered, _NOT_FOUND_TEXT_MARKERS):
        msg = "Unable to verify Apple serial number"
        if "replaced" in lowered:
            msg = "Apple reports serial number belongs to a replaced product"
        elif "not valid" in lowered or "valid serial" in lowered:
            msg = "Apple rejected serial number as invalid"
        return LookupResult(
            serial_number=serial,
            brand="Apple",
            status=STATUS_NOT_FOUND,
            error=msg,
        )

    lines = [line.strip() for line in text.splitlines() if line.strip()]
    starts: List[str] = []
    ends: List[str] = []

    for idx, line in enumerate(lines):
        low = line.lower()
        window = line if _DATE_EXTRACT_RE.search(line) else (
            f"{line} {lines[idx + 1]}" if idx + 1 < len(lines) else line
        )
        m = _DATE_EXTRACT_RE.search(window)
        if not m:
            continue
        norm_dt = _parse_apple_date(m.group(1), date_hint)
        if not norm_dt:
            continue
        if any(lbl in low for lbl in _COVERAGE_END_LABELS):
            ends.append(norm_dt)
        elif any(lbl in low for lbl in _PURCHASE_START_LABELS):
            starts.append(norm_dt)

    if ends:
        start_val = starts[0] if starts else ""
        err = "" if start_val else START_DATE_MISSING_MSG
        return LookupResult(
            serial_number=serial,
            brand="Apple",
            warranty_start=start_val,
            warranty_end=ends[0],
            status=STATUS_OK,
            error=err,
        )

    if "/coverage" in url_lower and _contains_any(lowered, _EXPIRED_NO_DATE_MARKERS):
        return LookupResult(
            serial_number=serial,
            brand="Apple",
            status=STATUS_MANUAL_CHECK_NEEDED,
            error="Apple shows coverage expired without exact date",
        )

    if "/coverage" in url_lower:
        return LookupResult(
            serial_number=serial,
            brand="Apple",
            status=STATUS_MANUAL_CHECK_NEEDED,
            error="Apple coverage page did not expose exact warranty dates",
        )

    return None


class AppleAdapter(VendorAdapter):
    """Warranty lookup adapter for Apple Check Coverage (`checkcoverage.apple.com`)."""

    brand = "Apple"

    def lookup(
        self,
        serial: str,
        page: Any,
        config: Dict[str, Any],
        captcha_handler: Optional[CaptchaHandler] = None,
        logger: Optional[logging.Logger] = None,
    ) -> LookupResult:
        norm_serial = (serial or "").strip().upper()
        if not norm_serial or not _APPLE_SERIAL_RE.match(norm_serial):
            return self.build_result(
                norm_serial,
                STATUS_INVALID_SERIAL_FORMAT,
                error="Apple serial must be 8-18 alphanumeric characters",
            )

        cfg = resolve_apple_config(config)
        max_retries = max(0, int(cfg.get("max_retries", 2)))
        date_hint = cfg.get("date_format") or DEFAULT_APPLE_DATE_FORMAT
        last_error = "Apple lookup failed"

        for attempt in range(max_retries + 1):
            if attempt > 0:
                backoff = min(8.0, float(2 * attempt))
                self.log_warning(
                    logger,
                    f"Apple lookup retry {attempt}/{max_retries} for {norm_serial} after: {last_error}",
                )
                time.sleep(backoff)

            try:
                outcome = self._lookup_once(
                    serial=norm_serial,
                    page=page,
                    cfg=cfg,
                    date_hint=date_hint,
                    captcha_handler=captcha_handler,
                    logger=logger,
                )
                if outcome.status != STATUS_ERROR:
                    return outcome
                last_error = outcome.error or "Transient Apple lookup error"
            except Exception as exc:
                last_error = str(exc) or exc.__class__.__name__
                self.log_warning(
                    logger,
                    f"Apple attempt {attempt + 1}/{max_retries + 1} failed for {norm_serial}: {last_error}",
                )

        return self.build_result(
            norm_serial,
            STATUS_ERROR,
            error=f"Apple lookup failed after {max_retries + 1} attempt(s): {last_error}",
        )

    def _lookup_once(
        self,
        serial: str,
        page: Any,
        cfg: Dict[str, Any],
        date_hint: Optional[str],
        captcha_handler: Optional[CaptchaHandler],
        logger: Optional[logging.Logger],
    ) -> LookupResult:
        selectors = cfg["selectors"]
        endpoints = cfg["api_endpoints"]
        timeouts = cfg["timeouts"]
        page_load_ms = int(timeouts.get("page_load_ms", 30000))
        selector_ms = int(timeouts.get("selector_ms", 15000))
        response_ms = int(timeouts.get("response_ms", 20000))

        captured: Dict[str, Any] = {
            "captcha_validate": None,
            "block_status": None,
        }

        def on_response(resp: Any) -> None:
            url = str(getattr(resp, "url", "") or "")
            status = getattr(resp, "status", None)
            if "apple.com" not in url:
                return
            if status in (403, 429):
                captured["block_status"] = status
                return
            if endpoints["captcha_validate"] in url:
                try:
                    captured["captcha_validate"] = resp.json()
                except Exception:
                    pass

        page.on("response", on_response)
        try:
            self.log_info(logger, f"Apple: navigating to {cfg['url']} for {serial}")
            page.goto(cfg["url"], wait_until="domcontentloaded", timeout=page_load_ms)

            page.wait_for_selector(selectors["serial_input"], timeout=selector_ms)
            serial_inp = page.locator(selectors["serial_input"]).first
            serial_inp.click()
            serial_inp.fill("")
            serial_inp.press_sequentially(serial, delay=20)

            # Wait briefly for async /api/v1/captcha image/input to render if required.
            cap_sel = selectors.get("captcha_indicator", "#captcha-input")
            try:
                page.wait_for_selector(cap_sel, timeout=min(8000, selector_ms))
            except Exception:
                pass
            page.wait_for_timeout(200)

            for captcha_round in range(3):
                # Check if serial validation immediately failed before CAPTCHA submission
                if self._has_visible_error(page, selectors.get("error_message", "")) and not self._is_visible(
                    page, selectors.get("captcha_input", "#captcha-input")
                ):
                    body_text = self._safe_body_text(page)
                    parsed_err = extract_apple_coverage_from_text(
                        body_text, getattr(page, "url", ""), serial=serial, date_hint=date_hint
                    )
                    if parsed_err is not None:
                        return parsed_err

                # Apple Check Coverage shows an interactive image CAPTCHA on every anonymous check.
                if self._is_visible(page, selectors.get("captcha_indicator", "#captcha-input")):
                    try:
                        page.locator(selectors.get("captcha_input", "#captcha-input")).first.evaluate(
                            "el => el.scrollIntoView({block: 'center', inline: 'nearest'})"
                        )
                    except Exception:
                        pass
                    try:
                        page.bring_to_front()
                    except Exception:
                        pass

                    prompt = (
                        "Enter the CAPTCHA code on Apple Check Coverage in Chromium and click Submit "
                        "(or type the code in Chromium and click Continue here)."
                    )
                    if captcha_round > 0:
                        prompt = "Previous CAPTCHA was rejected or expired. Enter the new CAPTCHA in Chromium, then click Continue."
                    action = self.request_captcha_action(serial, captcha_handler, message=prompt)
                    if action == CaptchaAction.SKIP:
                        return self.build_result(
                            serial,
                            STATUS_CAPTCHA_SKIPPED,
                            error="Apple CAPTCHA skipped by user",
                        )

                    # If user typed CAPTCHA without clicking Submit themselves, submit now.
                    if self._is_visible(page, selectors.get("captcha_input", "#captcha-input")):
                        cap_val = ""
                        try:
                            cap_val = (
                                page.locator(selectors.get("captcha_input", "#captcha-input")).first.input_value() or ""
                            ).strip()
                        except Exception:
                            cap_val = ""
                        submit_btn = page.locator(selectors["submit_button"]).first
                        if cap_val and submit_btn.count() > 0 and submit_btn.is_visible() and not submit_btn.is_disabled():
                            captured["captcha_validate"] = None
                            submit_btn.click()

                # Wait for navigation to /coverage or /error, or inline CAPTCHA retry
                deadline = time.monotonic() + (response_ms / 1000.0)
                inline_retry = False
                while time.monotonic() < deadline:
                    if captured["block_status"] in (403, 429):
                        return self.build_result(
                            serial,
                            STATUS_ERROR,
                            error=f"Apple returned HTTP {captured['block_status']}",
                        )

                    cv = captured.get("captcha_validate")
                    if isinstance(cv, dict) and isinstance(cv.get("error"), dict):
                        err_obj = cv["error"]
                        if str(err_obj.get("type") or "").upper() == "INLINE":
                            inline_retry = True
                            captured["captcha_validate"] = None
                            break

                    if self._is_visible(page, selectors.get("captcha_error", "#captcha-input_error")):
                        err_txt = self._safe_locator_text(page, selectors.get("captcha_error", "#captcha-input_error"))
                        if "code" in err_txt.lower() or "captcha" in err_txt.lower() or "match" in err_txt.lower():
                            inline_retry = True
                            break

                    cur_url = getattr(page, "url", "") or ""
                    body_text = self._safe_body_text(page)
                    parsed = extract_apple_coverage_from_text(
                        body_text, cur_url, serial=serial, date_hint=date_hint
                    )
                    if parsed is not None:
                        return parsed

                    page.wait_for_timeout(300)

                if inline_retry:
                    continue
                break

            return self.build_result(
                serial,
                STATUS_MANUAL_CHECK_NEEDED,
                error="Apple coverage did not complete after CAPTCHA step",
            )
        finally:
            try:
                page.remove_listener("response", on_response)
            except Exception:
                pass

    @staticmethod
    def _is_visible(page: Any, selector: str) -> bool:
        if not selector:
            return False
        try:
            loc = page.locator(selector)
            for idx in range(loc.count()):
                if loc.nth(idx).is_visible():
                    return True
        except Exception:
            pass
        return False

    @staticmethod
    def _has_visible_error(page: Any, selector: str) -> bool:
        return AppleAdapter._is_visible(page, selector)

    @staticmethod
    def _safe_locator_text(page: Any, selector: str) -> str:
        try:
            loc = page.locator(selector).first
            if loc.count() > 0:
                return (loc.inner_text() or "").strip()
        except Exception:
            pass
        return ""

    @staticmethod
    def _safe_body_text(page: Any) -> str:
        try:
            return str(
                page.evaluate("() => document.body ? document.body.innerText : ''") or ""
            )
        except Exception:
            return ""
