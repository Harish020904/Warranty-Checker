"""Lenovo PC Support warranty lookup adapter using headed Playwright Chromium."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import logging
import re
import time
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple
from urllib.parse import urlsplit

from core.config_loader import DEFAULT_CONFIG, _deep_merge, get_vendor_config, validate_https_url
from core.dates import parse_date
from core.models import (
    CaptchaAction,
    LookupResult,
    STATUS_CAPTCHA_SKIPPED,
    STATUS_ERROR,
    STATUS_INVALID_SERIAL_FORMAT,
    STATUS_NOT_FOUND,
    STATUS_OK,
    STATUS_PRODUCT_ID_NOT_AVAILABLE,
)
from vendors.base import CaptchaHandler, VendorAdapter

DEFAULT_LENOVO_URL = "https://pcsupport.lenovo.com/in/en/warranty-lookup"

DEFAULT_LENOVO_SELECTORS: Dict[str, str] = {
    "serial_input_wrapper": ".three_link_search_input .button-placeholder__wrapper",
    "serial_input": ".three_link_search_input input.button-placeholder__input",
    "submit_button": ".three_link_search_input button.basic-search__suffix-btn",
    "error_message": "p.basic-search__error-msg",
    "warranty_card": "#app-psp-warranty, .psp-warranty__wrapper",
    "warranty_history_cell": ".warranty-sheet__cell",
    "warranty_expand_btn": ".warranty-sheet__cell .detail-title i[aria-expanded='false']:visible",
    "basic_warranty_root": ".warranty-lookup__wrapper",
    "multiple_mt_picker": ".multiple-mt-result, [class*='multiple-mt'], [class*='multi-product']",
    "cookie_accept": "#onetrust-accept-btn-handler, .truste_popframe .call",
    "captcha_indicator": (
        "iframe[src*='captcha' i], iframe[src*='recaptcha' i], "
        "iframe[src*='hcaptcha' i], iframe[src*='turnstile' i], "
        ".g-recaptcha, .h-captcha, #challenge-running, #cf-challenge-running"
    ),
}

DEFAULT_LENOVO_API_ENDPOINTS: Dict[str, str] = {
    "get_products": "/api/v4/mse/getproducts",
    "get_ibase_info": "/api/v4/upsell/redport/getIbaseInfo",
    "available_services": "/api/v4/upsell/redport/availableservices",
    "get_warranty_and_repair": "/api/v4/warranty/getwarrantyandrepair",
}

_IN_PAGE_LENOVO_LOOKUP_JS = """
async ({ serial, getProductsUrl, getIbaseUrl, getWarrantyRepairUrl, country, language }) => {
  const out = {
    ok: true,
    gpStatus: null,
    gpData: null,
    giStatus: null,
    giData: null,
    wrStatus: null,
    wrData: null,
    err: ""
  };
  const withTimeout = async (url, opts, timeoutMs = 15000) => {
    const ac = new AbortController();
    const timer = setTimeout(() => ac.abort("timeout"), timeoutMs);
    try {
      const resp = await fetch(url, { ...opts, credentials: "include", signal: ac.signal });
      const data = await resp.json().catch(() => null);
      return { status: resp.status, data, err: "" };
    } catch (err) {
      return { status: null, data: null, err: String(err && err.message ? err.message : err) };
    } finally {
      clearTimeout(timer);
    }
  };

  const gp = await withTimeout(`${getProductsUrl}?productId=${encodeURIComponent(serial)}`, { method: "GET" });
  out.gpStatus = gp.status;
  out.gpData = gp.data;
  if (gp.err) out.err = gp.err;

  if (gp.status === 200 && Array.isArray(gp.data) && gp.data.length === 1) {
    const item = gp.data[0] || {};
    if (item.IsSupported === false) {
      const wr = await withTimeout(
        `${getWarrantyRepairUrl}?productid=${encodeURIComponent(serial)}.ibase`,
        { method: "GET" }
      );
      out.wrStatus = wr.status;
      out.wrData = wr.data;
      if (wr.err) out.err = wr.err;
    } else {
      const parts = String(item.Id || "").split("/").filter(Boolean);
      const machineType = parts.length >= 2 ? parts[parts.length - 2] : "";
      const gi = await withTimeout(getIbaseUrl, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ serialNumber: serial, machineType, country, language })
      });
      out.giStatus = gi.status;
      out.giData = gi.data;
      if (gi.err) out.err = gi.err;
    }
  }
  return out;
}
"""

_CAPTCHA_BODY_MARKERS = (
    "verify you are human",
    "pardon our interruption",
    "complete the security check",
    "you have been blocked",
    "enable javascript and cookies to continue",
    "bot verification",
    "access denied",
)

_CAPTCHA_TITLE_MARKERS = (
    "access denied",
    "just a moment",
    "attention required",
    "security check",
    "human verification",
)

_FORMAT_ERROR_MARKERS = (
    "format is incorrect",
    "at least 7 characters",
    "no more than 25 characters",
)

_NOT_FOUND_TEXT_MARKERS = (
    "no products were found",
    "no results",
    "enter your machine's serial number",
)


def _merge_non_empty(defaults: Dict[str, str], overrides: Any) -> Dict[str, str]:
    merged = dict(defaults)
    if isinstance(overrides, dict):
        for key, value in overrides.items():
            if isinstance(value, str) and value.strip():
                merged[key] = value.strip()
    return merged


def resolve_lenovo_config(config: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Build effective Lenovo config, ignoring empty string placeholders."""
    raw = config if isinstance(config, dict) else {}
    if "vendors" in raw and isinstance(raw.get("vendors"), dict):
        vendor_cfg = get_vendor_config(raw, "Lenovo")
    else:
        vendor_cfg = deepcopy(raw)

    timeouts = _deep_merge(
        DEFAULT_CONFIG["timeouts"],
        vendor_cfg.get("timeouts") if isinstance(vendor_cfg.get("timeouts"), dict) else {},
    )
    raw_url = vendor_cfg.get("url")
    if raw_url is not None and not isinstance(raw_url, str):
        raise ValueError("Lenovo url must be a string")
    url = raw_url.strip() if isinstance(raw_url, str) and raw_url.strip() else DEFAULT_LENOVO_URL
    url = validate_https_url(url, allow_relative=False, label="Lenovo url")
    date_format = str(vendor_cfg.get("date_format") or "").strip()
    selectors = _merge_non_empty(DEFAULT_LENOVO_SELECTORS, vendor_cfg.get("selectors"))
    raw_ep_override = vendor_cfg.get("api_endpoints")
    if isinstance(raw_ep_override, dict):
        for ep_key, ep_val in raw_ep_override.items():
            if ep_val is not None and not isinstance(ep_val, str):
                raise ValueError(f"Lenovo api_endpoints[{ep_key!r}] must be a string")
    api_endpoints = _merge_non_empty(DEFAULT_LENOVO_API_ENDPOINTS, raw_ep_override)
    for ep_key, ep_val in api_endpoints.items():
        api_endpoints[ep_key] = validate_https_url(
            ep_val, allow_relative=True, label=f"Lenovo api_endpoints[{ep_key!r}]"
        )

    return {
        "url": url,
        "date_format": date_format,
        "selectors": selectors,
        "api_endpoints": api_endpoints,
        "timeouts": timeouts,
        "max_retries": int(vendor_cfg.get("max_retries", DEFAULT_CONFIG["max_retries"])),
    }


def _epoch_ms_to_iso(value: Any) -> str:
    """Convert a positive UTC epoch millisecond timestamp to YYYY-MM-DD."""
    if not isinstance(value, (int, float)) or value <= 0:
        return ""
    seconds = value / 1000.0 if value > 1e11 else float(value)
    try:
        dt = datetime.fromtimestamp(seconds, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return ""
    return dt.strftime("%Y-%m-%d")


def _pick_date_span(
    records: Iterable[Dict[str, Any]],
    start_keys: Sequence[str],
    end_keys: Sequence[str],
    category_key: Optional[str] = None,
    date_hint: Optional[str] = None,
) -> Tuple[str, str]:
    """Select earliest start date and latest end date across warranty rows."""
    rows = [r for r in records if isinstance(r, dict)]
    if not rows:
        return "", ""

    if category_key:
        machine_rows = [
            r for r in rows if str(r.get(category_key, "")).strip().upper() == "MACHINE"
        ]
        if machine_rows:
            rows = machine_rows

    parsed_starts = []
    parsed_ends = []
    for row in rows:
        for key in start_keys:
            raw_start = row.get(key)
            dt_start = parse_date(str(raw_start) if raw_start is not None else "", date_hint=date_hint)
            if dt_start is not None:
                parsed_starts.append((dt_start, str(raw_start).strip()))
                break
        for key in end_keys:
            raw_end = row.get(key)
            dt_end = parse_date(str(raw_end) if raw_end is not None else "", date_hint=date_hint)
            if dt_end is not None:
                parsed_ends.append((dt_end, str(raw_end).strip()))
                break

    best_start = min(parsed_starts, key=lambda item: item[0])[1] if parsed_starts else ""
    best_end = max(parsed_ends, key=lambda item: item[0])[1] if parsed_ends else ""
    return best_start, best_end


def extract_dates_from_ibase(
    payload: Dict[str, Any], date_hint: Optional[str] = None
) -> Tuple[str, str]:
    """Extract earliest start and latest end date from getIbaseInfo / availableservices JSON."""
    if not isinstance(payload, dict):
        return "", ""

    data = payload.get("data", payload)
    if isinstance(data, dict) and isinstance(data.get("ibaseInfo"), dict):
        data = data["ibaseInfo"]
    if not isinstance(data, dict):
        return "", ""

    entries: List[Dict[str, Any]] = []
    for list_key in ("baseWarranties", "upgradeWarranties", "contractWarranties"):
        items = data.get(list_key)
        if isinstance(items, list):
            entries.extend(item for item in items if isinstance(item, dict))

    current = data.get("currentWarranty")
    if isinstance(current, dict):
        entries.append(current)

    start, end = _pick_date_span(
        entries,
        start_keys=("startDate", "StartDate", "Start", "start"),
        end_keys=("endDate", "EndDate", "End", "end"),
        category_key="category",
        date_hint=date_hint,
    )

    if not end:
        regular_end = data.get("regularEndDate")
        if regular_end and parse_date(str(regular_end), date_hint=date_hint) is not None:
            end = str(regular_end).strip()

    return start, end


def extract_dates_from_ds_warranties(
    payload: Dict[str, Any], date_hint: Optional[str] = None
) -> Tuple[str, str]:
    """Extract warranty start/end from window.ds_warranties or getwarrantyandrepair['Warranty']."""
    if not isinstance(payload, dict):
        return "", ""

    data = payload.get("Warranty", payload)
    if not isinstance(data, dict):
        return "", ""

    entries: List[Dict[str, Any]] = []
    for list_key in (
        "BaseWarranties",
        "UpmaWarranties",
        "ContractWarranties",
        "AodWarranties",
        "InstantWarranties",
        "SaeWarranties",
    ):
        items = data.get(list_key)
        if isinstance(items, list):
            entries.extend(item for item in items if isinstance(item, dict))

    start, end = _pick_date_span(
        entries,
        start_keys=("Start", "StartDate", "startDate"),
        end_keys=("End", "EndDate", "endDate"),
        category_key="Category",
        date_hint=date_hint,
    )

    if not end and isinstance(data.get("BaseUpmaWarranties"), list):
        upma_start, upma_end = _pick_date_span(
            data["BaseUpmaWarranties"],
            start_keys=("Start", "StartDate", "startDate"),
            end_keys=("End", "EndDate", "endDate"),
            category_key=None,
            date_hint=date_hint,
        )
        start = start or upma_start
        end = upma_end

    if not end and isinstance(data.get("EntireWarrantyPeriod"), dict):
        period = data["EntireWarrantyPeriod"]
        period_start = _epoch_ms_to_iso(period.get("Start"))
        period_end = _epoch_ms_to_iso(period.get("End"))
        if period_end:
            start = start or period_start
            end = period_end

    return start, end


def extract_dates_from_warranty_cells(
    cells: Sequence[Dict[str, Any]], date_hint: Optional[str] = None
) -> Tuple[str, str]:
    """Extract warranty dates from expanded .warranty-sheet__cell DOM dicts."""
    if not cells:
        return "", ""

    non_component = [
        c for c in cells if "battery" not in str(c.get("title", "")).lower()
    ]
    selected = non_component or list(cells)

    normalized_rows: List[Dict[str, Any]] = []
    for cell in selected:
        props = cell.get("props") if isinstance(cell.get("props"), dict) else {}
        normalized_rows.append(
            {
                "Start Date": props.get("Start Date") or props.get("startDate") or "",
                "End Date": props.get("End Date") or props.get("endDate") or "",
            }
        )

    return _pick_date_span(
        normalized_rows,
        start_keys=("Start Date",),
        end_keys=("End Date",),
        category_key=None,
        date_hint=date_hint,
    )


class LenovoAdapter(VendorAdapter):
    """Warranty lookup adapter for Lenovo PC Support public lookup."""

    brand = "Lenovo"

    def lookup(
        self,
        serial: str,
        page: Any,
        config: Dict[str, Any],
        captcha_handler: Optional[CaptchaHandler] = None,
        logger: Optional[logging.Logger] = None,
    ) -> LookupResult:
        """Look up warranty dates for one Lenovo serial number via a Playwright page."""
        norm_serial = (serial or "").strip().upper()
        if not norm_serial:
            return self.build_result("", STATUS_INVALID_SERIAL_FORMAT, error="Empty serial number")

        try:
            cfg = resolve_lenovo_config(config)
        except ValueError as exc:
            return self.build_result(
                norm_serial,
                STATUS_ERROR,
                error=str(exc),
            )
        max_retries = max(0, int(cfg.get("max_retries", 2)))
        date_hint = cfg.get("date_format") or None

        last_error = ""
        for attempt in range(max_retries + 1):
            if attempt > 0:
                backoff = min(8.0, float(2 * attempt))
                self.log_warning(
                    logger,
                    f"Lenovo lookup retry {attempt}/{max_retries} for {norm_serial} after: {last_error}",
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
                    force_reload=(attempt > 0),
                )
                if outcome.status != STATUS_ERROR:
                    return outcome
                last_error = outcome.error or "Transient lookup error"
            except Exception as exc:
                last_error = str(exc) or exc.__class__.__name__
                self.log_warning(logger, f"Lenovo attempt {attempt + 1} failed for {norm_serial}: {last_error}")

        return self.build_result(
            norm_serial,
            STATUS_ERROR,
            error=f"Lenovo lookup failed after {max_retries + 1} attempt(s): {last_error}",
        )

    def _lookup_once(
        self,
        serial: str,
        page: Any,
        cfg: Dict[str, Any],
        date_hint: Optional[str],
        captcha_handler: Optional[CaptchaHandler],
        logger: Optional[logging.Logger],
        force_reload: bool = False,
    ) -> LookupResult:
        selectors = cfg["selectors"]
        endpoints = cfg["api_endpoints"]
        timeouts = cfg["timeouts"]
        page_load_ms = int(timeouts.get("page_load_ms", 30000))
        selector_ms = int(timeouts.get("selector_ms", 15000))
        response_ms = int(timeouts.get("response_ms", 20000))

        captured: Dict[str, Any] = {
            "products": None,
            "ibase": None,
            "warranty_repair": None,
            "block_status": None,
        }

        def on_response(resp: Any) -> None:
            url = str(getattr(resp, "url", "") or "")
            status = getattr(resp, "status", None)
            if status in (403, 429) and "pcsupport.lenovo.com" in url:
                captured["block_status"] = status
                return
            if status != 200:
                return
            if endpoints["get_products"] in url and ".ibase" not in url:
                try:
                    captured["products"] = resp.json()
                except Exception:
                    pass
            elif endpoints["get_ibase_info"] in url:
                try:
                    captured["ibase"] = resp.json()
                except Exception:
                    pass
            elif endpoints["available_services"] in url and captured["ibase"] is None:
                try:
                    data = resp.json()
                    if isinstance(data, dict) and isinstance(data.get("data"), dict) and data["data"].get("ibaseInfo"):
                        captured["ibase"] = data
                except Exception:
                    pass
            elif endpoints["get_warranty_and_repair"] in url:
                try:
                    captured["warranty_repair"] = resp.json()
                except Exception:
                    pass

        page.on("response", on_response)
        try:
            cur_url = (getattr(page, "url", "") or "").lower()
            can_reuse = (
                not force_reload
                and "pcsupport.lenovo.com" in cur_url
                and "warranty-lookup" in cur_url
                and len(serial) >= 7
                and bool(re.match(r"^[A-Z0-9]{7,}$", serial))
            )
            if not can_reuse:
                self.log_info(logger, f"Lenovo: navigating to {cfg['url']} for {serial}")
                page.goto(cfg["url"], wait_until="domcontentloaded", timeout=page_load_ms)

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

            if len(serial) >= 7 and re.match(r"^[A-Z0-9]{7,}$", serial):
                api_outcome = self._try_in_page_api_lookup(
                    serial=serial,
                    page=page,
                    cfg=cfg,
                    endpoints=endpoints,
                    selectors=selectors,
                    captured=captured,
                    date_hint=date_hint,
                    captcha_handler=captcha_handler,
                    logger=logger,
                )
                if api_outcome is not None:
                    return api_outcome

            self._wait_for_entry_input(page, selectors, selector_ms)
            self._fill_and_submit(page, serial, selectors)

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

    @staticmethod
    def _locale_and_endpoint_url(site_url: str, endpoint: str) -> Tuple[str, str, str]:
        safe_site_url = validate_https_url(site_url, allow_relative=False, label="Lenovo url")
        path_parts = [p for p in urlsplit(safe_site_url).path.split("/") if p]
        country = path_parts[0] if len(path_parts) >= 2 else "in"
        language = path_parts[1] if len(path_parts) >= 2 else "en"
        ep = validate_https_url(endpoint, allow_relative=True, label="Lenovo endpoint")
        if urlsplit(ep).scheme.lower() == "https":
            return country, language, ep
        locale_prefix = f"/{country}/{language}"
        if ep.startswith("/api/") and not ep.startswith(locale_prefix + "/"):
            ep = f"{locale_prefix}{ep}"
        elif ep and not ep.startswith("/"):
            ep = f"{locale_prefix}/{ep}"
        return country, language, ep

    def _try_in_page_api_lookup(
        self,
        serial: str,
        page: Any,
        cfg: Dict[str, Any],
        endpoints: Dict[str, str],
        selectors: Dict[str, str],
        captured: Dict[str, Any],
        date_hint: Optional[str],
        captcha_handler: Optional[CaptchaHandler],
        logger: Optional[logging.Logger],
    ) -> Optional[LookupResult]:
        """Use official same-origin Lenovo warranty endpoints directly from /warranty-lookup."""
        country, language, gp_url = self._locale_and_endpoint_url(cfg["url"], endpoints["get_products"])
        _, _, gi_url = self._locale_and_endpoint_url(cfg["url"], endpoints["get_ibase_info"])
        _, _, wr_url = self._locale_and_endpoint_url(cfg["url"], endpoints["get_warranty_and_repair"])

        try:
            raw = page.evaluate(
                _IN_PAGE_LENOVO_LOOKUP_JS,
                {
                    "serial": serial,
                    "getProductsUrl": gp_url,
                    "getIbaseUrl": gi_url,
                    "getWarrantyRepairUrl": wr_url,
                    "country": country,
                    "language": language,
                },
            )
        except Exception:
            return None

        if not isinstance(raw, dict) or not raw.get("ok"):
            return None

        statuses = [raw.get("gpStatus"), raw.get("giStatus"), raw.get("wrStatus")]
        if any(s in (403, 429) for s in statuses):
            block_code = 403 if 403 in statuses else 429
            ch, _ = self._handle_captcha_if_present(
                serial=serial,
                page=page,
                selectors=selectors,
                block_status=block_code,
                captcha_handler=captcha_handler,
                logger=logger,
            )
            if ch is not None:
                return ch
            captured["block_status"] = block_code
            return None

        gp_data = raw.get("gpData")
        if isinstance(gp_data, list):
            if len(gp_data) == 0:
                return self.build_result(
                    serial,
                    STATUS_NOT_FOUND,
                    error="No products found matching serial on Lenovo support",
                )
            if len(gp_data) > 1:
                return self.build_result(
                    serial,
                    STATUS_PRODUCT_ID_NOT_AVAILABLE,
                    error="Multiple Lenovo machine types/products matched; Product ID required",
                )
            item = gp_data[0] if isinstance(gp_data[0], dict) else {}
            if item.get("IsSupported") is False:
                wr_data = raw.get("wrData")
                if isinstance(wr_data, dict):
                    start, end = extract_dates_from_ds_warranties(wr_data, date_hint=date_hint)
                    if end:
                        self.log_info(
                            logger,
                            f"Lenovo {serial}: resolved via getwarrantyandrepair API ({start} .. {end})",
                        )
                        return self.build_result(
                            serial, STATUS_OK, warranty_start=start, warranty_end=end, date_hint=date_hint
                        )
                    return self.build_result(
                        serial,
                        STATUS_NOT_FOUND,
                        error="Serial number not found / Not Entitled on Lenovo support",
                    )
            else:
                gi_data = raw.get("giData")
                if isinstance(gi_data, dict):
                    start, end = extract_dates_from_ibase(gi_data, date_hint=date_hint)
                    if end:
                        self.log_info(
                            logger,
                            f"Lenovo {serial}: resolved via getIbaseInfo API ({start} .. {end})",
                        )
                        return self.build_result(
                            serial, STATUS_OK, warranty_start=start, warranty_end=end, date_hint=date_hint
                        )
                    return self.build_result(
                        serial,
                        STATUS_NOT_FOUND,
                        error="Warranty dates not available on Lenovo product warranty page",
                    )
        return None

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

        self.log_warning(logger, f"Lenovo challenge detected for {serial}: {reason}")
        try:
            page.bring_to_front()
        except Exception:
            pass

        action = self.request_captcha_action(
            serial,
            captcha_handler,
            message=f"Lenovo verification/CAPTCHA detected ({reason}). Solve it in Chromium, then click Continue.",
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
                loc = page.locator(indicator).first
                if loc.count() > 0 and loc.is_visible():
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
            body_text = page.evaluate("() => (document.body ? document.body.innerText : '').slice(0, 2500)") or ""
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
        wrapper_sel = selectors["serial_input_wrapper"]
        input_sel = selectors["serial_input"]
        try:
            page.wait_for_selector(wrapper_sel, timeout=selector_ms)
        except Exception:
            page.wait_for_selector(input_sel, timeout=selector_ms)
        try:
            page.wait_for_load_state("load", timeout=min(5000, selector_ms))
        except Exception:
            pass

    @staticmethod
    def _fill_and_submit(page: Any, serial: str, selectors: Dict[str, str]) -> None:
        wrapper_sel = selectors["serial_input_wrapper"]
        input_sel = selectors["serial_input"]
        submit_sel = selectors["submit_button"]

        inp = page.locator(input_sel).first
        last_val = ""
        for attempt in range(4):
            # Center and click the floating-placeholder wrapper so fixed header / placeholder never intercepts clicks.
            try:
                wrapper = page.locator(wrapper_sel).first
                if wrapper.count() > 0 and wrapper.is_visible():
                    wrapper.evaluate("el => el.scrollIntoView({block: 'center', inline: 'nearest'})")
                    wrapper.click()
            except Exception:
                pass

            inp.fill("")
            inp.press_sequentially(serial, delay=25)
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
                f"Lenovo input did not retain serial {serial!r} after hydration retries (got {last_val!r})"
            )

        submit_btn = page.locator(submit_sel).first
        if len(serial) >= 7:
            for _ in range(3):
                if submit_btn.count() == 0 or not submit_btn.is_visible() or not submit_btn.is_disabled():
                    break
                page.wait_for_timeout(200)

        if submit_btn.count() > 0 and submit_btn.is_visible() and not submit_btn.is_disabled():
            submit_btn.click()
        else:
            inp.press("Enter")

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
                if "warranty-lookup" in post_url and captured.get("products") is None:
                    page.wait_for_timeout(min(400, max(50, response_ms // 4)))
                    post_url = (getattr(page, "url", "") or "").lower()
                    if "warranty-lookup" in post_url and captured.get("products") is None:
                        inline_now = self._check_inline_lookup_state(serial, page, selectors, captured)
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

            current_url = (getattr(page, "url", "") or "").lower()

            if "/products/" in current_url and "/warranty" in current_url:
                return self._resolve_product_warranty_page(
                    serial=serial,
                    page=page,
                    selectors=selectors,
                    captured=captured,
                    deadline=deadline,
                    date_hint=date_hint,
                    logger=logger,
                )

            if "basicwarrantylookup" in current_url:
                return self._resolve_basic_warranty_page(
                    serial=serial,
                    page=page,
                    selectors=selectors,
                    captured=captured,
                    deadline=deadline,
                    date_hint=date_hint,
                    logger=logger,
                )

            # Check inline error / validation / multiple-product picker on /warranty-lookup#/
            inline_result = self._check_inline_lookup_state(serial, page, selectors, captured)
            if inline_result is not None:
                return inline_result

            page.wait_for_timeout(poll_ms)

        return self.build_result(
            serial,
            STATUS_ERROR,
            error="Timed out waiting for Lenovo warranty lookup response",
        )

    def _check_inline_lookup_state(
        self,
        serial: str,
        page: Any,
        selectors: Dict[str, str],
        captured: Dict[str, Any],
    ) -> Optional[LookupResult]:
        err_sel = selectors["error_message"]
        try:
            err_loc = page.locator(err_sel)
            if err_loc.count() > 0:
                texts = []
                for i in range(err_loc.count()):
                    item = err_loc.nth(i)
                    if item.is_visible():
                        texts.append((item.inner_text() or "").strip())
                combined = " ".join(t for t in texts if t).lower()
                if combined:
                    if any(marker in combined for marker in _FORMAT_ERROR_MARKERS):
                        return self.build_result(
                            serial,
                            STATUS_INVALID_SERIAL_FORMAT,
                            error="Lenovo rejected serial format",
                        )
                    if any(marker in combined for marker in _NOT_FOUND_TEXT_MARKERS):
                        return self.build_result(
                            serial,
                            STATUS_NOT_FOUND,
                            error="No products found matching serial on Lenovo support",
                        )
        except Exception:
            pass

        products = captured.get("products")
        if isinstance(products, list):
            if len(products) == 0:
                return self.build_result(
                    serial,
                    STATUS_NOT_FOUND,
                    error="No products found matching serial on Lenovo support",
                )
            if len(products) > 1:
                return self.build_result(
                    serial,
                    STATUS_PRODUCT_ID_NOT_AVAILABLE,
                    error="Multiple Lenovo machine types/products matched; Product ID required",
                )

        picker_sel = selectors.get("multiple_mt_picker", "")
        if picker_sel:
            try:
                picker = page.locator(picker_sel).first
                if picker.count() > 0 and picker.is_visible():
                    return self.build_result(
                        serial,
                        STATUS_PRODUCT_ID_NOT_AVAILABLE,
                        error="Lenovo requested product/machine-type selection; Product ID required",
                    )
            except Exception:
                pass

        return None

    def _resolve_product_warranty_page(
        self,
        serial: str,
        page: Any,
        selectors: Dict[str, str],
        captured: Dict[str, Any],
        deadline: float,
        date_hint: Optional[str],
        logger: Optional[logging.Logger],
    ) -> LookupResult:
        cell_sel = selectors["warranty_history_cell"]
        # Wait briefly until getIbaseInfo JSON, window.ds_warranties, or warranty DOM cells appear.
        while time.monotonic() < deadline:
            if captured.get("ibase") is not None:
                break
            try:
                ready = page.evaluate(
                    """(cellSelector) => Boolean(
                        (window.ds_warranties && (window.ds_warranties.BaseWarranties || window.ds_warranties.UpmaWarranties || window.ds_warranties.EntireWarrantyPeriod))
                        || document.querySelector(cellSelector)
                        || (document.body && document.body.innerText.toLowerCase().includes("enter your machine's serial number"))
                    )""",
                    cell_sel,
                )
                if ready:
                    # Allow an extra beat for getIbaseInfo XHR if DOM rendered first
                    if captured.get("ibase") is None:
                        page.wait_for_timeout(1200)
                    break
            except Exception:
                pass
            page.wait_for_timeout(250)

        # Layer 1: getIbaseInfo / availableservices JSON
        if isinstance(captured.get("ibase"), dict):
            start, end = extract_dates_from_ibase(captured["ibase"], date_hint=date_hint)
            if end:
                self.log_info(logger, f"Lenovo {serial}: resolved via getIbaseInfo ({start} .. {end})")
                return self.build_result(
                    serial, STATUS_OK, warranty_start=start, warranty_end=end, date_hint=date_hint
                )

        # Layer 2: window.ds_warranties embedded JSON
        try:
            ds_warranties = page.evaluate("() => window.ds_warranties || null")
        except Exception:
            ds_warranties = None
        if isinstance(ds_warranties, dict):
            start, end = extract_dates_from_ds_warranties(ds_warranties, date_hint=date_hint)
            if end:
                self.log_info(logger, f"Lenovo {serial}: resolved via ds_warranties ({start} .. {end})")
                return self.build_result(
                    serial, STATUS_OK, warranty_start=start, warranty_end=end, date_hint=date_hint
                )

        # Layer 3: Expand Warranty History accordion items and parse DOM cells
        cells = self._read_expanded_warranty_cells(page, selectors)
        if cells:
            start, end = extract_dates_from_warranty_cells(cells, date_hint=date_hint)
            if end:
                self.log_info(logger, f"Lenovo {serial}: resolved via expanded DOM ({start} .. {end})")
                return self.build_result(
                    serial, STATUS_OK, warranty_start=start, warranty_end=end, date_hint=date_hint
                )

        # Check if page asks for serial number (e.g. MTM-only page) or says no warranty
        try:
            body_text = (page.evaluate("() => (document.body ? document.body.innerText : '').slice(0, 4000)") or "").lower()
        except Exception:
            body_text = ""
        if "enter your machine's serial number" in body_text:
            return self.build_result(
                serial,
                STATUS_NOT_FOUND,
                error="Lenovo did not match serial (prompted to enter serial number)",
            )

        return self.build_result(
            serial,
            STATUS_NOT_FOUND,
            error="Warranty dates not available on Lenovo product warranty page",
        )

    @staticmethod
    def _read_expanded_warranty_cells(page: Any, selectors: Dict[str, str]) -> List[Dict[str, Any]]:
        expand_sel = selectors["warranty_expand_btn"]
        try:
            collapsed = page.locator(expand_sel)
            count = collapsed.count()
            for _ in range(count):
                if collapsed.count() == 0:
                    break
                collapsed.nth(0).click(timeout=2000)
                page.wait_for_timeout(120)
        except Exception:
            pass

        cell_sel = selectors["warranty_history_cell"]
        try:
            cells = page.evaluate(
                """(cellSelector) => {
                    return Array.from(document.querySelectorAll(cellSelector))
                        .filter(c => c.offsetParent !== null)
                        .map(cell => {
                            const title = (cell.querySelector('.title-content')?.innerText || '').trim();
                            const props = {};
                            cell.querySelectorAll('.detail-property').forEach(p => {
                                const k = (p.querySelector('.property-title')?.innerText || '').trim();
                                const v = (p.querySelector('.property-value')?.innerText || '').trim();
                                if (k) props[k] = v;
                            });
                            return {title, props};
                        });
                }""",
                cell_sel,
            )
            return cells if isinstance(cells, list) else []
        except Exception:
            return []

    def _resolve_basic_warranty_page(
        self,
        serial: str,
        page: Any,
        selectors: Dict[str, str],
        captured: Dict[str, Any],
        deadline: float,
        date_hint: Optional[str],
        logger: Optional[logging.Logger],
    ) -> LookupResult:
        while time.monotonic() < deadline:
            if captured.get("warranty_repair") is not None:
                break
            try:
                ready = page.evaluate(
                    """(sel) => {
                        const root = document.querySelector(sel);
                        if (!root) return false;
                        const txt = (root.innerText || '').toLowerCase();
                        return txt.includes('not entitled') || txt.includes('start date') || txt.includes('end date');
                    }""",
                    selectors["basic_warranty_root"],
                )
                if ready:
                    if captured.get("warranty_repair") is None:
                        page.wait_for_timeout(800)
                    break
            except Exception:
                pass
            page.wait_for_timeout(250)

        wr_json = captured.get("warranty_repair")
        if isinstance(wr_json, dict):
            start, end = extract_dates_from_ds_warranties(wr_json, date_hint=date_hint)
            if end:
                self.log_info(logger, f"Lenovo {serial}: resolved via basicwarrantylookup JSON ({start} .. {end})")
                return self.build_result(
                    serial, STATUS_OK, warranty_start=start, warranty_end=end, date_hint=date_hint
                )

        # Check DOM fallback on basicwarrantylookup
        try:
            dom_text = (
                page.evaluate(
                    """(sel) => {
                        const el = document.querySelector(sel) || document.body;
                        return (el.innerText || '').slice(0, 4000);
                    }""",
                    selectors["basic_warranty_root"],
                )
                or ""
            )
        except Exception:
            dom_text = ""

        # Attempt regex extraction from visible DOM text if dates appear without JSON capture
        start_match = re.search(r"Start\s*Date\s*[:\n]\s*([0-9A-Za-z,/-]{6,20})", dom_text, re.IGNORECASE)
        end_match = re.search(r"End\s*Date\s*[:\n]\s*([0-9A-Za-z,/-]{6,20})", dom_text, re.IGNORECASE)
        if end_match and parse_date(end_match.group(1), date_hint=date_hint) is not None:
            start_raw = start_match.group(1) if start_match else ""
            return self.build_result(
                serial,
                STATUS_OK,
                warranty_start=start_raw,
                warranty_end=end_match.group(1),
                date_hint=date_hint,
            )

        return self.build_result(
            serial,
            STATUS_NOT_FOUND,
            error="Serial number not found / Not Entitled on Lenovo support",
        )
