"""HP Support public warranty lookup adapter using headed Playwright Chromium."""

from __future__ import annotations

from copy import deepcopy
import json
import logging
import re
import time
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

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
    STATUS_PRODUCT_ID_NOT_AVAILABLE,
)
from vendors.base import CaptchaHandler, VendorAdapter

DEFAULT_HP_URL = "https://support.hp.com/in-en/check-warranty"
DEFAULT_HP_DATE_FORMAT = "%B %d, %Y"

# Matches HP's live WARRANTY_CHECK_SERIAL_NUMBER_REGEX / MIN_LENGTH / MAX_LENGTH config.
_HP_SERIAL_FORMAT_RE = re.compile(r"^[A-Za-z0-9.-]{5,18}$")

DEFAULT_HP_SELECTORS: Dict[str, str] = {
    "serial_input": "#inputtextpfinder",
    "submit_button": "button.submitBtn, #FindMyProduct, #FindMyProductNumber",
    # HP's PN input id literally contains a space ("product-number inputtextPN"); target formcontrolname.
    "product_id_input": "input[formcontrolname='productNumber']",
    "product_id_prompt": ".field-info.errorTxt.is-invalid-field, input[formcontrolname='productNumber']",
    "error_message": ".errorTitle, .field-info.errorTxt",
    "service_unavailable_modal": ".error-modal-container, .modal-content",
    "warranty_details_root": "app-warranty-details, .details-container, app-left-panel",
    "warranty_status": "#warrantyStatus .warrantyStatus, .warrantyStatus",
    "info_item": ".info-item",
    "cookie_accept": "#onetrust-accept-btn-handler",
    "cookie_banner": "#onetrust-banner-sdk",
    # Exclude invisible reCAPTCHA anchor badge (always visible 256x60); trigger only on interactive challenge frames.
    "captcha_indicator": (
        "iframe[src*='recaptcha/enterprise/bframe' i], "
        "iframe[src*='recaptcha/api2/bframe' i], "
        "iframe[title*='recaptcha challenge' i], "
        "iframe[src*='hcaptcha' i], "
        "iframe[src*='turnstile' i], "
        ".h-captcha, "
        "#sec-if-cpt-container, "
        "#px-captcha, "
        "#challenge-running, "
        "#cf-challenge-running"
    ),
}

DEFAULT_HP_API_ENDPOINTS: Dict[str, str] = {
    "search_result": "/wcc-services/searchresult/",
    "warranty_specs": "/wcc-services/profile/devices/warranty/specs",
}

_CAPTCHA_BODY_MARKERS: Tuple[str, ...] = (
    "verify you are human",
    "pardon our interruption",
    "complete the security check",
    "you have been blocked",
    "unusual traffic from your computer",
    "are you a robot",
    "checking your browser before accessing",
    "attention required! | cloudflare",
    "access denied",
)

_CAPTCHA_TITLE_MARKERS: Tuple[str, ...] = (
    "access denied",
    "just a moment",
    "attention required",
    "security check",
    "human verification",
)

_PRODUCT_ID_TEXT_MARKERS: Tuple[str, ...] = (
    "cannot be identified using the serial number alone",
    "please add a product number",
    "multiple products, need pn",
    "multiple devices in verify response",
)

_NOT_FOUND_TEXT_MARKERS: Tuple[str, ...] = (
    "unable to match your product",
    "device not found",
    "not registered in our database",
    "not a valid hp serial number",
    "warranty unknown",
)

_FORMAT_ERROR_TEXT_MARKERS: Tuple[str, ...] = (
    "serial number entered is incorrect",
    "please enter a valid serial number",
)

_SERVICE_UNAVAILABLE_MARKERS: Tuple[str, ...] = (
    "service unavailable",
    "temporarily unavailable",
    "unable to retrieve any product information",
)


def _merge_non_empty(defaults: Dict[str, str], overrides: Any) -> Dict[str, str]:
    merged = dict(defaults)
    if isinstance(overrides, dict):
        for key, value in overrides.items():
            if isinstance(value, str) and value.strip():
                merged[key] = value.strip()
    return merged


def resolve_hp_config(config: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Build effective HP config, preserving defaults when keys are empty placeholders."""
    raw = config if isinstance(config, dict) else {}
    if "vendors" in raw and isinstance(raw.get("vendors"), dict):
        vendor_cfg = get_vendor_config(raw, "HP")
    else:
        vendor_cfg = deepcopy(raw)

    timeouts = _deep_merge(
        DEFAULT_CONFIG["timeouts"],
        vendor_cfg.get("timeouts") if isinstance(vendor_cfg.get("timeouts"), dict) else {},
    )
    url = str(vendor_cfg.get("url") or "").strip() or DEFAULT_HP_URL
    date_format = str(vendor_cfg.get("date_format") or "").strip() or DEFAULT_HP_DATE_FORMAT
    selectors = _merge_non_empty(DEFAULT_HP_SELECTORS, vendor_cfg.get("selectors"))
    api_endpoints = _merge_non_empty(DEFAULT_HP_API_ENDPOINTS, vendor_cfg.get("api_endpoints"))

    return {
        "url": url,
        "date_format": date_format,
        "selectors": selectors,
        "api_endpoints": api_endpoints,
        "timeouts": timeouts,
        "max_retries": int(vendor_cfg.get("max_retries", DEFAULT_CONFIG["max_retries"])),
    }


def _try_parse_json(payload: Any) -> Optional[Dict[str, Any]]:
    if isinstance(payload, dict):
        return payload
    if isinstance(payload, str) and payload.strip():
        try:
            loaded = json.loads(payload)
            if isinstance(loaded, dict):
                return loaded
        except ValueError:
            return None
    return None


def _parse_hp_date(value: Any, date_hint: Optional[str]) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    if not text:
        return ""
    parsed = parse_date(text, date_hint=date_hint)
    if parsed is None and date_hint:
        parsed = parse_date(text, date_hint=None)
    if parsed is None:
        return ""
    return parsed.strftime("%d-%m-%Y")


def _contains_any(text: str, markers: Iterable[str]) -> bool:
    lowered = (text or "").lower()
    return any(marker in lowered for marker in markers)


def _pick_entitlement_span(
    warranty_data: Dict[str, Any], date_hint: Optional[str]
) -> Tuple[str, str]:
    """Extract (start, end) dd-mm-yyyy from top-level warranty fields and entitlements."""
    top_start = _parse_hp_date(warranty_data.get("warrantyStartDate"), date_hint)
    top_end = _parse_hp_date(warranty_data.get("warrantyEndDate"), date_hint)

    starts = []
    ends = []
    if top_start:
        dt = parse_date(top_start)
        if dt is not None:
            starts.append((dt, top_start))
    if top_end:
        dt = parse_date(top_end)
        if dt is not None:
            ends.append((dt, top_end))

    entitlements = warranty_data.get("entitlements")
    if isinstance(entitlements, list) and (not top_start or not top_end):
        for item in entitlements:
            if not isinstance(item, dict):
                continue
            s_norm = _parse_hp_date(item.get("warrantyStartDate"), date_hint)
            e_norm = _parse_hp_date(item.get("warrantyEndDate"), date_hint)
            if s_norm:
                dt_s = parse_date(s_norm)
                if dt_s is not None:
                    starts.append((dt_s, s_norm))
            if e_norm:
                dt_e = parse_date(e_norm)
                if dt_e is not None:
                    ends.append((dt_e, e_norm))

    if not ends and warranty_data.get("hardwareCarePackEndDate"):
        cp_end = _parse_hp_date(warranty_data.get("hardwareCarePackEndDate"), date_hint)
        if cp_end:
            dt_cp = parse_date(cp_end)
            if dt_cp is not None:
                ends.append((dt_cp, cp_end))

    best_start = top_start or (min(starts, key=lambda x: x[0])[1] if starts else "")
    best_end = top_end or (max(ends, key=lambda x: x[0])[1] if ends else "")
    return best_start, best_end


def _match_device_entry(
    devices: Sequence[Any], serial: str
) -> Optional[Dict[str, Any]]:
    target = serial.strip().upper()
    valid_dicts = [d for d in devices if isinstance(d, dict)]
    if not valid_dicts:
        return None
    for item in valid_dicts:
        ps = item.get("productSpecs") if isinstance(item.get("productSpecs"), dict) else {}
        ps_data = ps.get("data") if isinstance(ps.get("data"), dict) else {}
        w = item.get("warranty") if isinstance(item.get("warranty"), dict) else {}
        w_data = w.get("data") if isinstance(w.get("data"), dict) else {}
        for candidate in (
            ps_data.get("serialNumber"),
            ps_data.get("altSerialNumber"),
            w_data.get("serialNumber"),
        ):
            if isinstance(candidate, str) and candidate.strip().upper() == target:
                return item
    return valid_dicts[0]


def extract_hp_warranty_from_specs(
    payload: Any,
    serial: str,
    date_hint: Optional[str] = DEFAULT_HP_DATE_FORMAT,
) -> Optional[LookupResult]:
    """Map HP `/wcc-services/profile/devices/warranty/specs` JSON to a LookupResult."""
    data = _try_parse_json(payload)
    if data is None:
        return None

    outer_code = data.get("code")
    if outer_code in (500, 502, 503, 504) or data.get("error"):
        err = str(data.get("message") or data.get("error") or f"HP API error ({outer_code})")
        return LookupResult(
            serial_number=serial,
            brand="HP",
            status=STATUS_ERROR,
            error=err,
        )

    outer_data = data.get("data") if isinstance(data.get("data"), dict) else {}
    devices = outer_data.get("devices")
    if not isinstance(devices, list) or not devices:
        return None

    device = _match_device_entry(devices, serial)
    if device is None:
        return None

    ps = device.get("productSpecs") if isinstance(device.get("productSpecs"), dict) else {}
    ps_code = ps.get("code")
    ps_msg = str(ps.get("message") or "").strip()
    ps_status = str(ps.get("status") or "").strip()
    ps_data = ps.get("data") if isinstance(ps.get("data"), dict) else {}
    error_items = ps_data.get("errorItems") if isinstance(ps_data.get("errorItems"), list) else []
    ps_combined = " ".join([ps_msg, ps_status, *(str(x) for x in error_items)])

    warranty = device.get("warranty") if isinstance(device.get("warranty"), dict) else {}
    w_code = warranty.get("code")
    w_data = warranty.get("data") if isinstance(warranty.get("data"), dict) else {}
    w_state = str(w_data.get("state") or "").strip().upper()
    w_status_code = w_data.get("statusCode")
    w_tooltip = str(w_data.get("tooltip") or "").strip()
    w_status_txt = str(w_data.get("status") or "").strip()

    # Check error / ambiguity / not-found states BEFORE reading dates so we never use
    # HP's candidate altProductNumber dates when productSpecs rejected the serial.
    if ps_code == 500 or w_code == 500:
        return LookupResult(
            serial_number=serial,
            brand="HP",
            status=STATUS_ERROR,
            error=ps_msg or "HP warranty verification service unavailable (500)",
        )

    if ps_code == 406 and (
        _contains_any(ps_combined, _PRODUCT_ID_TEXT_MARKERS) or w_state == "MI"
    ):
        return LookupResult(
            serial_number=serial,
            brand="HP",
            status=STATUS_PRODUCT_ID_NOT_AVAILABLE,
            error="HP requires a Product Number to identify this serial",
        )

    if ps_code == 406:
        val_status = str(ps.get("validationStatus") or "").strip().lower()
        if "sninvalid" in val_status or "bad data" in ps_msg.lower():
            return LookupResult(
                serial_number=serial,
                brand="HP",
                status=STATUS_INVALID_SERIAL_FORMAT,
                error=ps_msg or "Invalid serial format rejected by HP",
            )
        return LookupResult(
            serial_number=serial,
            brand="HP",
            status=STATUS_PRODUCT_ID_NOT_AVAILABLE,
            error=ps_msg or "HP requires a Product Number",
        )

    if ps_code == 204 or _contains_any(ps_combined, _NOT_FOUND_TEXT_MARKERS):
        return LookupResult(
            serial_number=serial,
            brand="HP",
            status=STATUS_NOT_FOUND,
            error=ps_msg or w_tooltip or "Serial number not found in HP database",
        )

    if w_state == "MI" or w_status_code == 6:
        return LookupResult(
            serial_number=serial,
            brand="HP",
            status=STATUS_PRODUCT_ID_NOT_AVAILABLE,
            error=w_tooltip or "HP needs Product Number (Missing information)",
        )

    if w_state == "UN" or w_status_code == 4:
        return LookupResult(
            serial_number=serial,
            brand="HP",
            status=STATUS_NOT_FOUND,
            error=w_tooltip or w_status_txt or "Warranty unknown / product not registered",
        )

    if w_state == "LR" or w_status_code in (24, 25):
        return LookupResult(
            serial_number=serial,
            brand="HP",
            status=STATUS_MANUAL_CHECK_NEEDED,
            error="HP subscription warranty requires account sign-in",
        )

    if ps_code not in (None, 200) or w_code not in (None, 200):
        return LookupResult(
            serial_number=serial,
            brand="HP",
            status=STATUS_ERROR,
            error=ps_msg or f"Unexpected HP response codes (productSpecs={ps_code}, warranty={w_code})",
        )

    start_str, end_str = _pick_entitlement_span(w_data, date_hint)
    if end_str:
        err = "" if start_str else START_DATE_MISSING_MSG
        return LookupResult(
            serial_number=serial,
            brand="HP",
            status=STATUS_OK,
            warranty_start=start_str,
            warranty_end=end_str,
            error=err,
        )

    if start_str and not end_str:
        return LookupResult(
            serial_number=serial,
            brand="HP",
            status=STATUS_MANUAL_CHECK_NEEDED,
            error="HP returned start date without warranty end date",
        )

    return LookupResult(
        serial_number=serial,
        brand="HP",
        status=STATUS_NOT_FOUND if _contains_any(w_tooltip, _NOT_FOUND_TEXT_MARKERS) else STATUS_MANUAL_CHECK_NEEDED,
        error=w_tooltip or w_status_txt or "No warranty dates present in HP response",
    )


def extract_hp_warranty_from_dom_items(
    items: Sequence[Dict[str, Any]],
    serial: str,
    date_hint: Optional[str] = DEFAULT_HP_DATE_FORMAT,
) -> Optional[LookupResult]:
    """Fallback extraction from `.info-item` label/text pairs on `/warrantyresult/`."""
    if not items:
        return None

    starts = []
    ends = []
    for item in items:
        if not isinstance(item, dict):
            continue
        label = str(item.get("label") or "").strip().lower()
        val = str(item.get("text") or "").strip()
        if not val:
            continue
        norm = _parse_hp_date(val, date_hint)
        if not norm:
            continue
        dt = parse_date(norm)
        if dt is None:
            continue
        if "start date" in label:
            starts.append((dt, norm))
        elif "end date" in label:
            ends.append((dt, norm))

    if not ends:
        return None

    best_start = min(starts, key=lambda x: x[0])[1] if starts else ""
    best_end = max(ends, key=lambda x: x[0])[1]
    err = "" if best_start else START_DATE_MISSING_MSG
    return LookupResult(
        serial_number=serial,
        brand="HP",
        status=STATUS_OK,
        warranty_start=best_start,
        warranty_end=best_end,
        error=err,
    )


class HPAdapter(VendorAdapter):
    """Warranty lookup adapter for HP India (`in-en`) public warranty check."""

    brand = "HP"

    def lookup(
        self,
        serial: str,
        page: Any,
        config: Dict[str, Any],
        captcha_handler: Optional[CaptchaHandler] = None,
        logger: Optional[logging.Logger] = None,
    ) -> LookupResult:
        norm_serial = (serial or "").strip().upper()
        if not norm_serial or not _HP_SERIAL_FORMAT_RE.match(norm_serial):
            return self.build_result(
                norm_serial,
                STATUS_INVALID_SERIAL_FORMAT,
                error="HP serial must be 5-18 characters matching [A-Za-z0-9.-]",
            )

        cfg = resolve_hp_config(config)
        max_retries = max(0, int(cfg.get("max_retries", 2)))
        date_hint = cfg.get("date_format") or DEFAULT_HP_DATE_FORMAT
        last_error = "HP lookup failed"

        for attempt in range(max_retries + 1):
            if attempt > 0:
                backoff = min(8.0, float(2 * attempt))
                self.log_warning(
                    logger,
                    f"HP lookup retry {attempt}/{max_retries} for {norm_serial} after: {last_error}",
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
                last_error = outcome.error or "Transient HP lookup error"
            except Exception as exc:
                last_error = str(exc) or exc.__class__.__name__
                self.log_warning(
                    logger,
                    f"HP attempt {attempt + 1}/{max_retries + 1} failed for {norm_serial}: {last_error}",
                )

        return self.build_result(
            norm_serial,
            STATUS_ERROR,
            error=f"HP lookup failed after {max_retries + 1} attempt(s): {last_error}",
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
            "search_result": None,
            "warranty_specs": None,
            "block_status": None,
        }

        def on_response(resp: Any) -> None:
            url = str(getattr(resp, "url", "") or "")
            status = getattr(resp, "status", None)
            if "support.hp.com" not in url:
                return
            if status in (403, 429):
                captured["block_status"] = status
                return
            if endpoints["warranty_specs"] in url:
                if status and status >= 500:
                    captured["warranty_specs"] = {"code": status, "message": f"HTTP {status}"}
                    return
                try:
                    captured["warranty_specs"] = resp.json()
                except Exception:
                    pass
            elif endpoints["search_result"] in url:
                try:
                    captured["search_result"] = resp.json()
                except Exception:
                    pass

        page.on("response", on_response)
        try:
            self.log_info(logger, f"HP: navigating to {cfg['url']} for {serial}")
            nav_resp = page.goto(cfg["url"], wait_until="domcontentloaded", timeout=page_load_ms)
            nav_status = getattr(nav_resp, "status", None) if nav_resp is not None else None
            if isinstance(nav_status, int) and nav_status in (500, 502, 503, 504):
                return self.build_result(
                    serial,
                    STATUS_ERROR,
                    error=f"HP landing page returned HTTP {nav_status}",
                )

            challenge, _ = self._handle_captcha_if_present(
                serial=serial,
                page=page,
                selectors=selectors,
                block_status=captured["block_status"],
                captcha_handler=captcha_handler,
                logger=logger,
            )
            if challenge is not None:
                return challenge
            captured["block_status"] = None

            self._dismiss_cookie_banner(page, selectors)
            self._wait_for_entry_input(page, selectors, selector_ms)
            # OneTrust loads asynchronously from cookielaw.org; dismiss again if it appeared after hydration.
            self._dismiss_cookie_banner(page, selectors)

            precheck = self._fill_and_submit(page, serial, selectors)
            if precheck is not None:
                return precheck

            return self._await_and_parse_outcome(
                serial=serial,
                page=page,
                selectors=selectors,
                captured=captured,
                response_ms=response_ms,
                date_hint=date_hint,
                captcha_handler=captcha_handler,
                logger=logger,
            )
        finally:
            try:
                page.remove_listener("response", on_response)
            except Exception:
                pass

    def _handle_captcha_if_present(
        self,
        serial: str,
        page: Any,
        selectors: Dict[str, str],
        block_status: Optional[int],
        captcha_handler: Optional[CaptchaHandler],
        logger: Optional[logging.Logger],
    ) -> Tuple[Optional[LookupResult], bool]:
        reason = self._detect_captcha_or_block(page, selectors, block_status)
        if not reason:
            return None, False

        self.log_warning(logger, f"HP challenge detected for {serial}: {reason}")
        try:
            page.bring_to_front()
        except Exception:
            pass

        action = self.request_captcha_action(
            serial,
            captcha_handler,
            message=f"HP verification/CAPTCHA detected ({reason}). Solve it in Chromium, then click Continue.",
        )
        if action == CaptchaAction.SKIP:
            return (
                self.build_result(
                    serial,
                    STATUS_CAPTCHA_SKIPPED,
                    error=f"CAPTCHA/challenge skipped by user ({reason})",
                ),
                True,
            )
        return None, True

    @staticmethod
    def _detect_captcha_or_block(
        page: Any, selectors: Dict[str, str], block_status: Optional[int]
    ) -> Optional[str]:
        if block_status in (403, 429):
            return f"HTTP {block_status} challenge/rate-limit"

        indicator = selectors.get("captcha_indicator", "")
        if indicator:
            try:
                loc = page.locator(indicator)
                count = loc.count()
                for idx in range(count):
                    item = loc.nth(idx)
                    if item.is_visible():
                        return "Visible CAPTCHA challenge element"
            except Exception:
                pass

        try:
            title = (page.title() or "").strip().lower()
        except Exception:
            title = ""
        for marker in _CAPTCHA_TITLE_MARKERS:
            if marker in title:
                return f"Challenge title: {marker}"

        try:
            body_text = (
                page.evaluate("() => (document.body ? document.body.innerText : '').slice(0, 2500)")
                or ""
            )
        except Exception:
            body_text = ""
        body_lower = body_text.lower()
        for marker in _CAPTCHA_BODY_MARKERS:
            if marker in body_lower:
                return f"Challenge text: {marker}"

        return None

    @staticmethod
    def _dismiss_cookie_banner(page: Any, selectors: Dict[str, str]) -> None:
        cookie_sel = selectors.get("cookie_accept", "")
        if not cookie_sel:
            return
        try:
            btn = page.locator(cookie_sel).first
            if btn.count() > 0 and btn.is_visible():
                btn.click(timeout=2000)
        except Exception:
            pass

    @staticmethod
    def _wait_for_entry_input(page: Any, selectors: Dict[str, str], selector_ms: int) -> None:
        input_sel = selectors["serial_input"]
        page.wait_for_selector(input_sel, timeout=selector_ms)
        try:
            page.wait_for_load_state("load", timeout=min(5000, selector_ms))
        except Exception:
            pass

    def _fill_and_submit(
        self, page: Any, serial: str, selectors: Dict[str, str]
    ) -> Optional[LookupResult]:
        input_sel = selectors["serial_input"]
        submit_sel = selectors["submit_button"]

        inp = page.locator(input_sel).first
        last_val = ""
        for attempt in range(4):
            try:
                inp.evaluate("el => el.scrollIntoView({block: 'center', inline: 'nearest'})")
                inp.click()
            except Exception:
                pass

            inp.fill("")
            inp.press_sequentially(serial, delay=20)
            page.wait_for_timeout(250)

            try:
                last_val = (inp.input_value() or "").strip().upper()
            except Exception:
                last_val = serial
            if last_val == serial:
                break
            if attempt < 3:
                page.wait_for_timeout(500)
        else:
            raise RuntimeError(
                f"HP input did not retain serial {serial!r} after hydration retries (got {last_val!r})"
            )

        submit_btn = page.locator(submit_sel).first
        for _ in range(4):
            if submit_btn.count() == 0 or not submit_btn.is_visible() or not submit_btn.is_disabled():
                break
            page.wait_for_timeout(200)

        if submit_btn.count() > 0 and submit_btn.is_visible() and submit_btn.is_disabled():
            return self.build_result(
                serial,
                STATUS_INVALID_SERIAL_FORMAT,
                error="HP rejected serial number client-side (Submit disabled)",
            )

        if submit_btn.count() > 0 and submit_btn.is_visible():
            try:
                submit_btn.evaluate("el => el.scrollIntoView({block: 'center', inline: 'nearest'})")
            except Exception:
                pass
            submit_btn.click()
        else:
            inp.press("Enter")
        return None

    def _await_and_parse_outcome(
        self,
        serial: str,
        page: Any,
        selectors: Dict[str, str],
        captured: Dict[str, Any],
        response_ms: int,
        date_hint: Optional[str],
        captcha_handler: Optional[CaptchaHandler],
        logger: Optional[logging.Logger],
    ) -> LookupResult:
        deadline = time.monotonic() + (response_ms / 1000.0)
        poll_ms = 250

        while time.monotonic() < deadline:
            challenge, was_challenged = self._handle_captcha_if_present(
                serial=serial,
                page=page,
                selectors=selectors,
                block_status=captured["block_status"],
                captcha_handler=captcha_handler,
                logger=logger,
            )
            if challenge is not None:
                return challenge
            if was_challenged:
                captured["block_status"] = None
                post_url = (getattr(page, "url", "") or "").lower()
                if "check-warranty" in post_url and captured.get("warranty_specs") is None:
                    page.wait_for_timeout(min(400, max(50, response_ms // 4)))
                    if captured.get("warranty_specs") is None:
                        inline_now = self._check_inline_dom_state(serial, page, selectors)
                        if inline_now is not None:
                            return inline_now
                        try:
                            inp_loc = page.locator(selectors["serial_input"]).first
                            if inp_loc.count() > 0 and inp_loc.is_visible():
                                self._fill_and_submit(page, serial, selectors)
                        except Exception:
                            pass
                deadline = time.monotonic() + (response_ms / 1000.0)
                continue

            specs_payload = captured.get("warranty_specs")
            if specs_payload is not None:
                parsed = extract_hp_warranty_from_specs(
                    specs_payload, serial=serial, date_hint=date_hint
                )
                if parsed is not None:
                    return parsed

            current_url = (getattr(page, "url", "") or "").lower()
            if "/warrantyresult/" in current_url:
                dom_result = self._read_warranty_result_dom(
                    serial=serial,
                    page=page,
                    selectors=selectors,
                    date_hint=date_hint,
                )
                if dom_result is not None:
                    return dom_result

            inline_result = self._check_inline_dom_state(serial, page, selectors)
            if inline_result is not None:
                return inline_result

            page.wait_for_timeout(poll_ms)

        # Final fallback: check search_result if warranty_specs never fired
        sr_payload = captured.get("search_result")
        if isinstance(sr_payload, dict):
            vr = sr_payload.get("data", {}).get("verifyResponse")
            if isinstance(vr, dict):
                vr_code = vr.get("code")
                vr_msg = str(vr.get("message") or "").strip()
                if vr_code == 406:
                    return self.build_result(
                        serial,
                        STATUS_PRODUCT_ID_NOT_AVAILABLE,
                        error=vr_msg or "HP requires a Product Number",
                    )
                if vr_code == 204:
                    return self.build_result(
                        serial,
                        STATUS_NOT_FOUND,
                        error=vr_msg or "Device not found in HP verify service",
                    )

        return self.build_result(
            serial,
            STATUS_ERROR,
            error="Timed out waiting for HP warranty lookup response",
        )

    def _read_warranty_result_dom(
        self,
        serial: str,
        page: Any,
        selectors: Dict[str, str],
        date_hint: Optional[str],
    ) -> Optional[LookupResult]:
        item_sel = selectors.get("info_item", ".info-item")
        try:
            items = page.evaluate(
                """(sel) => {
                    return Array.from(document.querySelectorAll(sel)).map(el => {
                        const lbl = el.querySelector('.label');
                        const txt = el.querySelector('.text');
                        return {
                            label: lbl ? (lbl.innerText || '').trim() : '',
                            text: txt ? (txt.innerText || '').trim() : ''
                        };
                    });
                }""",
                item_sel,
            )
        except Exception:
            items = None

        if isinstance(items, list) and items:
            parsed = extract_hp_warranty_from_dom_items(items, serial=serial, date_hint=date_hint)
            if parsed is not None:
                return parsed

        return None

    def _check_inline_dom_state(
        self,
        serial: str,
        page: Any,
        selectors: Dict[str, str],
    ) -> Optional[LookupResult]:
        pn_sel = selectors.get("product_id_input", "input[formcontrolname='productNumber']")
        try:
            pn_loc = page.locator(pn_sel).first
            if pn_loc.count() > 0 and pn_loc.is_visible():
                return self.build_result(
                    serial,
                    STATUS_PRODUCT_ID_NOT_AVAILABLE,
                    error="HP requires a Product Number to identify this serial",
                )
        except Exception:
            pass

        err_sel = selectors.get("error_message", ".errorTitle, .field-info.errorTxt")
        try:
            err_loc = page.locator(err_sel)
            texts: List[str] = []
            for idx in range(err_loc.count()):
                item = err_loc.nth(idx)
                if item.is_visible():
                    txt = (item.inner_text() or "").strip()
                    if txt:
                        texts.append(txt)
            combined = " ".join(texts)
            if combined:
                if _contains_any(combined, _PRODUCT_ID_TEXT_MARKERS):
                    return self.build_result(
                        serial,
                        STATUS_PRODUCT_ID_NOT_AVAILABLE,
                        error="HP requires a Product Number to identify this serial",
                    )
                if _contains_any(combined, _FORMAT_ERROR_TEXT_MARKERS):
                    return self.build_result(
                        serial,
                        STATUS_INVALID_SERIAL_FORMAT,
                        error="HP rejected serial number format",
                    )
                if _contains_any(combined, _NOT_FOUND_TEXT_MARKERS):
                    return self.build_result(
                        serial,
                        STATUS_NOT_FOUND,
                        error="Serial number not found on HP support",
                    )
        except Exception:
            pass

        modal_sel = selectors.get("service_unavailable_modal", ".error-modal-container, .modal-content")
        try:
            modal = page.locator(modal_sel).first
            if modal.count() > 0 and modal.is_visible():
                m_text = (modal.inner_text() or "").strip()
                if _contains_any(m_text, _SERVICE_UNAVAILABLE_MARKERS):
                    return self.build_result(
                        serial,
                        STATUS_ERROR,
                        error="HP service temporarily unavailable modal displayed",
                    )
        except Exception:
            pass

        return None
