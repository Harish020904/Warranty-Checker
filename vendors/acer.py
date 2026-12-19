"""Acer India public warranty lookup adapter using headed Playwright Chromium."""

from __future__ import annotations

from copy import deepcopy
from html.parser import HTMLParser
import json
import logging
import re
import time
from typing import Any, Dict, Iterable, Optional, Tuple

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

DEFAULT_ACER_URL = "https://apn.acer.co.in/Acer/WarrantyValidation"
DEFAULT_ACER_DATE_FORMAT = "%d/%m/%Y"

# Acer serials are typically 22 alnum chars (or 20-25), SNIDs are 11 digits, Part Numbers XX.XXXXX.XXX.
_ACER_ALLOWED_RE = re.compile(r"^[A-Z0-9.-]{5,30}$")
_ACER_SN_22_RE = re.compile(r"^[A-Z0-9]{22}$")
_ACER_SNID_11_RE = re.compile(r"^[0-9]{11}$")
_ACER_PN_RE = re.compile(r"^[A-Z]{2}\.[A-Z0-9]{5}\.[A-Z0-9]{3}$")

DEFAULT_ACER_SELECTORS: Dict[str, str] = {
    "serial_input": "#serialno, input[name='serial_no'], input[name='support'], input.search-box__input",
    "submit_button": ".serialnobtn",
    "snid_input": "",
    "error_message": ".SerialNoErrormessage, #error_msgs, .support-dm__label",
    "warranty_container": "#cbd, #ECCustomerViewPartialviewdiv, #warrantyContainer",
    "cookie_accept": "#onetrust-accept-btn-handler",
    "cookie_banner": "#onetrust-banner-sdk",
    "captcha_indicator": (
        "iframe[src*='recaptcha/api2/bframe' i], "
        "iframe[src*='hcaptcha' i], "
        "iframe[src*='turnstile' i], "
        ".h-captcha, "
        "#sec-if-cpt-container, "
        "#px-captcha, "
        "#challenge-running, "
        "#cf-challenge-running"
    ),
}

DEFAULT_ACER_API_ENDPOINTS: Dict[str, str] = {
    "warranty_validation_details": "/Acer/WarrantyValidationDetails",
    "support_find": "/in-en/api/support/find",
    "query_warranty": "/in-en/microService/queryWarranty",
}

_CAPTCHA_BODY_MARKERS: Tuple[str, ...] = (
    "verify you are human",
    "pardon our interruption",
    "complete the security check",
    "you have been blocked",
    "unusual traffic from your computer",
    "are you a robot",
    "checking your browser before accessing",
    "access denied",
)

_CAPTCHA_TITLE_MARKERS: Tuple[str, ...] = (
    "access denied",
    "just a moment",
    "attention required",
    "security check",
    "human verification",
)

_NOT_FOUND_TEXT_MARKERS: Tuple[str, ...] = (
    "serial number not found",
    "incorrect serial number",
    "snid not found",
    "part number not found",
    "no acer warranty",
    "not found",
)

_IN_PAGE_ACER_APN_JS = """
async ({ detailsUrl, serial }) => {
  const ac = new AbortController();
  const timer = setTimeout(() => ac.abort("timeout"), 20000);
  try {
    const resp = await fetch(detailsUrl, {
      method: "POST",
      credentials: "include",
      headers: {
        "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
        "X-Requested-With": "XMLHttpRequest"
      },
      body: new URLSearchParams({ Serial_no: serial }).toString(),
      signal: ac.signal
    });
    const text = await resp.text();
    return { apnStatus: resp.status, apnText: text, apnErr: "" };
  } catch (err) {
    return {
      apnStatus: null,
      apnText: "",
      apnErr: String(err && err.message ? err.message : err)
    };
  } finally {
    clearTimeout(timer);
  }
}
"""

_IN_PAGE_ACER_LOOKUP_JS = """
async ({ findUrl, warrantyUrl, serial }) => {
  const out = {
    findStatus: null,
    findText: "",
    findJson: null,
    findErr: "",
    qwStatus: null,
    qwText: "",
    qwJson: null,
    qwErr: ""
  };

  const withTimeout = async (url, opts, timeoutMs = 12000) => {
    const ac = new AbortController();
    const timer = setTimeout(() => ac.abort("timeout"), timeoutMs);
    try {
      const resp = await fetch(url, { ...opts, credentials: "include", signal: ac.signal });
      const text = await resp.text();
      let parsed = null;
      try {
        parsed = JSON.parse(text);
      } catch (_) {
        parsed = null;
      }
      return { status: resp.status, text, json: parsed, err: "" };
    } catch (err) {
      return { status: null, text: "", json: null, err: String(err && err.message ? err.message : err) };
    } finally {
      clearTimeout(timer);
    }
  };

  const tasks = [];
  if (findUrl) {
    tasks.push(
      withTimeout(findUrl, { method: "GET" }).then((fRes) => {
        out.findStatus = fRes.status;
        out.findText = fRes.text;
        out.findJson = fRes.json;
        out.findErr = fRes.err;
      })
    );
  }

  if (warrantyUrl) {
    tasks.push(
      withTimeout(warrantyUrl, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ sn: serial })
      }).then((qRes) => {
        out.qwStatus = qRes.status;
        out.qwText = qRes.text;
        out.qwJson = qRes.json;
        out.qwErr = qRes.err;
      })
    );
  }

  await Promise.all(tasks);
  return out;
}
"""


def _merge_non_empty(defaults: Dict[str, str], overrides: Any) -> Dict[str, str]:
    merged = dict(defaults)
    if isinstance(overrides, dict):
        for key, value in overrides.items():
            if isinstance(value, str) and value.strip():
                merged[key] = value.strip()
    return merged


def resolve_acer_config(config: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Merge user/global config with verified Acer defaults, preserving defaults over blanks."""
    raw = config or {}
    if isinstance(raw.get("vendors"), dict):
        base = get_vendor_config(_deep_merge(DEFAULT_CONFIG, raw), "Acer")
    else:
        base = get_vendor_config(DEFAULT_CONFIG, "Acer")
        for key, value in raw.items():
            if key in ("selectors", "api_endpoints", "timeouts"):
                continue
            if value not in (None, ""):
                base[key] = deepcopy(value)
        if isinstance(raw.get("timeouts"), dict):
            base["timeouts"] = _deep_merge(base.get("timeouts", {}), raw["timeouts"])

    raw_acer = raw.get("vendors", {}).get("Acer", {}) if isinstance(raw.get("vendors"), dict) else raw
    url = str(base.get("url") or "").strip() or DEFAULT_ACER_URL
    date_format = str(base.get("date_format") or "").strip() or DEFAULT_ACER_DATE_FORMAT
    selectors = _merge_non_empty(
        DEFAULT_ACER_SELECTORS,
        raw_acer.get("selectors") if isinstance(raw_acer, dict) else None,
    )
    endpoints = _merge_non_empty(
        DEFAULT_ACER_API_ENDPOINTS,
        raw_acer.get("api_endpoints") if isinstance(raw_acer, dict) else None,
    )

    base["url"] = url
    base["date_format"] = date_format
    base["selectors"] = selectors
    base["api_endpoints"] = endpoints
    return base


def _classify_acer_find_type(serial: str) -> str:
    """Return Acer `/api/support/find/{type}/{serial}` classification code or ''."""
    s = serial.strip().upper()
    if _ACER_SNID_11_RE.match(s):
        return "04"
    if _ACER_SN_22_RE.match(s):
        return "03"
    if _ACER_PN_RE.match(s):
        return "01" if s.startswith("BL") else "02"
    if 20 <= len(s) <= 25 and s.isalnum():
        return "03"
    return ""


def _parse_acer_date(value: Any, date_hint: Optional[str]) -> str:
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


def extract_acer_warranty_info(
    qw_payload: Any,
    find_payload: Any,
    serial: str,
    date_hint: Optional[str] = DEFAULT_ACER_DATE_FORMAT,
) -> Optional[LookupResult]:
    """Map Acer `/microService/queryWarranty` + `/api/support/find` payloads to LookupResult."""
    qw_dict: Optional[Dict[str, Any]] = None
    if isinstance(qw_payload, dict):
        qw_dict = qw_payload
    elif isinstance(qw_payload, str) and qw_payload.strip():
        try:
            loaded = json.loads(qw_payload)
            if isinstance(loaded, dict):
                qw_dict = loaded
        except json.JSONDecodeError:
            qw_dict = None

    find_dict: Optional[Dict[str, Any]] = None
    if isinstance(find_payload, dict):
        find_dict = find_payload
    elif isinstance(find_payload, str) and find_payload.strip():
        try:
            loaded = json.loads(find_payload)
            if isinstance(loaded, dict):
                find_dict = loaded
        except json.JSONDecodeError:
            find_dict = None

    if qw_dict is not None:
        info = qw_dict.get("warrantyInfo")
        if isinstance(info, dict):
            w_type = str(info.get("warrantyType") or "").strip()
            reveal = str(info.get("reveal") or "").strip().upper()
            raw_end = info.get("warrantyExpireDate") or info.get("warrantyEndDate") or info.get("endDate")
            raw_start = info.get("warrantyStartDate") or info.get("startDate")

            start_str = _parse_acer_date(raw_start, date_hint)
            end_str = _parse_acer_date(raw_end, date_hint)

            if reveal == "N" and not end_str:
                return LookupResult(
                    serial_number=serial,
                    brand="Acer",
                    status=STATUS_MANUAL_CHECK_NEEDED,
                    error="Acer hid warranty expiration date (reveal=N)",
                )

            if end_str and reveal != "N":
                err = "" if start_str else START_DATE_MISSING_MSG
                return LookupResult(
                    serial_number=serial,
                    brand="Acer",
                    warranty_start=start_str,
                    warranty_end=end_str,
                    status=STATUS_OK,
                    error=err,
                )

            if w_type.lower() == "nowarranty":
                return LookupResult(
                    serial_number=serial,
                    brand="Acer",
                    status=STATUS_NOT_FOUND,
                    error="Acer reports NoWarranty for serial",
                )

            if reveal == "N":
                return LookupResult(
                    serial_number=serial,
                    brand="Acer",
                    status=STATUS_MANUAL_CHECK_NEEDED,
                    error="Acer hid warranty date (reveal=N)",
                )

            return LookupResult(
                serial_number=serial,
                brand="Acer",
                status=STATUS_MANUAL_CHECK_NEEDED,
                error="Acer warrantyInfo returned without expiration date",
            )

        # warrantyInfo is null
        if find_dict is not None:
            found_url = str(find_dict.get("url") or "").strip()
            if found_url:
                return LookupResult(
                    serial_number=serial,
                    brand="Acer",
                    status=STATUS_PRODUCT_ID_NOT_AVAILABLE,
                    error="Acer matched model but warranty lookup requires SNID or secondary ID",
                )
        return LookupResult(
            serial_number=serial,
            brand="Acer",
            status=STATUS_NOT_FOUND,
            error="Serial number not found in Acer warranty database",
        )

    if find_dict is not None:
        found_url = str(find_dict.get("url") or "").strip()
        if not found_url:
            return LookupResult(
                serial_number=serial,
                brand="Acer",
                status=STATUS_NOT_FOUND,
                error="Serial number not found on Acer support",
            )
        return LookupResult(
            serial_number=serial,
            brand="Acer",
            status=STATUS_PRODUCT_ID_NOT_AVAILABLE,
            error="Acer matched model only; SNID or warranty info unavailable",
        )

    return None


class _ApnTableParser(HTMLParser):
    """Lightweight HTML table key-value extractor for Acer APN `WarrantyValidationDetails`."""

    def __init__(self) -> None:
        super().__init__()
        self._in_tr = False
        self._in_cell = False
        self._current_row: list[str] = []
        self._cell_parts: list[str] = []
        self.rows: list[tuple[str, str]] = []

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        t = tag.lower()
        if t == "tr":
            self._in_tr = True
            self._current_row = []
        elif self._in_tr and t in ("th", "td"):
            self._in_cell = True
            self._cell_parts = []

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if self._in_cell and t in ("th", "td"):
            self._in_cell = False
            self._current_row.append(" ".join("".join(self._cell_parts).split()))
        elif self._in_tr and t == "tr":
            self._in_tr = False
            if len(self._current_row) >= 2 and self._current_row[0]:
                self.rows.append((self._current_row[0], self._current_row[1]))

    def handle_data(self, data: str) -> None:
        if self._in_cell:
            self._cell_parts.append(data)


def parse_acer_apn_html_table(html_text: str) -> Dict[str, str]:
    """Parse two-column `<th>label</th><td>value</td>` rows from Acer APN HTML."""
    parser = _ApnTableParser()
    parser.feed(html_text or "")
    parser.close()
    return dict(parser.rows)


def extract_acer_apn_warranty_result(
    apn_text: str,
    serial: str,
    date_hint: Optional[str] = DEFAULT_ACER_DATE_FORMAT,
    row_map: Optional[Dict[str, str]] = None,
) -> Optional[LookupResult]:
    """Map `https://apn.acer.co.in/Acer/WarrantyValidationDetails` output to LookupResult."""
    raw = (apn_text or "").strip()
    lowered = raw.lower()
    if "incorrect serial number" in lowered or "invalid serial" in lowered:
        clean_msg = raw.strip('"').strip() or "Incorrect Serial Number."
        return LookupResult(
            serial_number=serial,
            brand="Acer",
            status=STATUS_NOT_FOUND,
            error=clean_msg[:120],
        )

    table = row_map if row_map is not None else parse_acer_apn_html_table(raw)
    if not table:
        return None

    norm_map = {k.strip().lower(): v.strip() for k, v in table.items() if k and k.strip()}
    norm_serial = serial.strip().upper()
    candidate_ids = [
        norm_map.get("product serial number", "").upper(),
        norm_map.get("product snid", "").upper(),
        norm_map.get("easy care serial number", "").upper(),
        norm_map.get("alternate serial number", "").upper(),
    ]
    if not any(cid == norm_serial for cid in candidate_ids if cid):
        # Also accept when Product Serial Number is present on valid table even for partial aliases
        if not norm_map.get("product serial number"):
            return None

    raw_start = norm_map.get("installation date", "") or norm_map.get("warranty start date", "")
    raw_end = norm_map.get("warranty expiry date", "") or norm_map.get("warranty end date", "")

    start_str = _parse_acer_date(raw_start, date_hint or "%d/%m/%Y")
    end_str = _parse_acer_date(raw_end, date_hint or "%d/%m/%Y")

    if end_str:
        err = "" if start_str else START_DATE_MISSING_MSG
        return LookupResult(
            serial_number=serial,
            brand="Acer",
            warranty_start=start_str,
            warranty_end=end_str,
            status=STATUS_OK,
            error=err,
        )

    return LookupResult(
        serial_number=serial,
        brand="Acer",
        status=STATUS_MANUAL_CHECK_NEEDED,
        error="Acer APN returned record without Warranty Expiry Date",
    )


def extract_acer_warranty_from_dom(
    warranty_text: str,
    error_text: str,
    serial: str,
    date_hint: Optional[str] = DEFAULT_ACER_DATE_FORMAT,
) -> Optional[LookupResult]:
    """Fallback DOM parser for `#warrantyContainer` and `#error_msgs`."""
    w_clean = (warranty_text or "").strip()
    if w_clean:
        date_match = re.search(
            r"(\d{4}-\d{2}-\d{2}|\d{2}[/-]\d{2}[/-]\d{4}|[A-Za-z]{3,9}\s+\d{1,2},\s+\d{4}|\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4})",
            w_clean,
        )
        if date_match:
            norm_end = _parse_acer_date(date_match.group(1), date_hint)
            if norm_end:
                return LookupResult(
                    serial_number=serial,
                    brand="Acer",
                    warranty_start="",
                    warranty_end=norm_end,
                    status=STATUS_OK,
                    error=START_DATE_MISSING_MSG,
                )
        if "snid" in w_clean.lower():
            return LookupResult(
                serial_number=serial,
                brand="Acer",
                status=STATUS_PRODUCT_ID_NOT_AVAILABLE,
                error="Acer requires SNID to display warranty details",
            )
        if _contains_any(w_clean, _NOT_FOUND_TEXT_MARKERS):
            return LookupResult(
                serial_number=serial,
                brand="Acer",
                status=STATUS_NOT_FOUND,
                error=w_clean[:120],
            )

    e_clean = (error_text or "").strip()
    if e_clean and _contains_any(e_clean, _NOT_FOUND_TEXT_MARKERS):
        return LookupResult(
            serial_number=serial,
            brand="Acer",
            status=STATUS_NOT_FOUND,
            error=e_clean[:120],
        )
    return None


_TRANSPORT_BLOCK_MARKERS: Tuple[str, ...] = (
    "err_http2_protocol_error",
    "err_connection_reset",
    "err_connection_closed",
    "failed to fetch",
)


def _format_acer_error(raw_error: str) -> Tuple[str, bool]:
    """Return a single-line Acer error message and whether Akamai/HTTP2 reset it."""
    text = (raw_error or "").split("Call log:", 1)[0].strip()
    text = " ".join(text.splitlines()).strip() or "Acer lookup failed"
    lowered = text.lower()
    if any(marker in lowered for marker in _TRANSPORT_BLOCK_MARKERS):
        if "err_http2_protocol_error" in lowered:
            reason = "Akamai ERR_HTTP2_PROTOCOL_ERROR"
        elif "failed to fetch" in lowered:
            reason = "Failed to fetch"
        else:
            reason = text[:120]
        return (
            f"Acer blocked automated browser connection ({reason}); check remaining serials manually on acer.com/in-en/support",
            True,
        )
    return text, False


class AcerAdapter(VendorAdapter):
    """Warranty lookup adapter for Acer India (`in-en`) public support endpoints."""

    brand = "Acer"

    def lookup(
        self,
        serial: str,
        page: Any,
        config: Dict[str, Any],
        captcha_handler: Optional[CaptchaHandler] = None,
        logger: Optional[logging.Logger] = None,
    ) -> LookupResult:
        norm_serial = (serial or "").strip().upper()
        if not norm_serial or not _ACER_ALLOWED_RE.match(norm_serial):
            return self.build_result(
                norm_serial,
                STATUS_INVALID_SERIAL_FORMAT,
                error="Acer serial must be 5-30 characters matching [A-Za-z0-9.-]",
            )

        cfg = resolve_acer_config(config)
        max_retries = max(0, int(cfg.get("max_retries", 2)))
        date_hint = cfg.get("date_format") or DEFAULT_ACER_DATE_FORMAT
        last_error = "Acer lookup failed"

        for attempt in range(max_retries + 1):
            if attempt > 0:
                backoff = min(8.0, float(2 * attempt))
                self.log_warning(
                    logger,
                    f"Acer lookup retry {attempt}/{max_retries} for {norm_serial} after: {last_error}",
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
                last_error, is_transport_block = _format_acer_error(
                    outcome.error or "Transient Acer lookup error"
                )
            except Exception as exc:
                raw_exc = str(exc) or exc.__class__.__name__
                last_error, is_transport_block = _format_acer_error(raw_exc)
                self.log_warning(
                    logger,
                    f"Acer attempt {attempt + 1}/{max_retries + 1} failed for {norm_serial}: {last_error}",
                )

            if is_transport_block and attempt >= 1:
                break

        return self.build_result(
            norm_serial,
            STATUS_ERROR,
            error=f"Acer lookup failed after {attempt + 1} attempt(s): {last_error}",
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
        if "apn.acer.co.in" in cfg["url"].lower():
            return self._lookup_apn_once(
                serial=serial,
                page=page,
                cfg=cfg,
                date_hint=date_hint,
                captcha_handler=captcha_handler,
                logger=logger,
                force_reload=force_reload,
            )

        selectors = cfg["selectors"]
        endpoints = cfg["api_endpoints"]
        timeouts = cfg["timeouts"]
        page_load_ms = int(timeouts.get("page_load_ms", 30000))

        self.log_info(logger, f"Acer: navigating to {cfg['url']} for {serial}")
        nav_resp = page.goto(cfg["url"], wait_until="domcontentloaded", timeout=page_load_ms)
        nav_status = getattr(nav_resp, "status", None) if nav_resp is not None else None

        challenge = self._handle_captcha_if_present(
            serial=serial,
            page=page,
            selectors=selectors,
            block_status=nav_status if nav_status in (403, 429) else None,
            captcha_handler=captcha_handler,
            logger=logger,
        )
        if challenge is not None:
            return challenge

        if isinstance(nav_status, int) and nav_status in (500, 502, 503, 504):
            return self.build_result(
                serial,
                STATUS_ERROR,
                error=f"Acer landing page returned HTTP {nav_status}",
            )

        # Call Acer endpoints immediately after domcontentloaded (before Akamai HTTP/2 teardown).
        find_type = _classify_acer_find_type(serial)
        find_base = endpoints["support_find"].rstrip("/")
        find_url = f"{find_base}/{find_type}/{serial}" if find_type else ""
        warranty_url = endpoints["query_warranty"]

        raw_res = page.evaluate(
            _IN_PAGE_ACER_LOOKUP_JS,
            {
                "findUrl": find_url,
                "warrantyUrl": warranty_url,
                "serial": serial,
            },
        )
        if not isinstance(raw_res, dict):
            raw_res = {}

        statuses = [raw_res.get("findStatus"), raw_res.get("qwStatus")]
        if any(s in (403, 429) for s in statuses):
            block_code = 403 if 403 in statuses else 429
            ch2 = self._handle_captcha_if_present(
                serial=serial,
                page=page,
                selectors=selectors,
                block_status=block_code,
                captcha_handler=captcha_handler,
                logger=logger,
            )
            if ch2 is not None:
                return ch2
            return self.build_result(
                serial,
                STATUS_ERROR,
                error=f"Acer API returned HTTP {block_code}",
            )

        qw_status = raw_res.get("qwStatus")
        qw_err = str(raw_res.get("qwErr") or "").strip()
        qw_ok = (not qw_err) and isinstance(qw_status, int) and 200 <= qw_status < 300

        # Only map find-only to PRODUCT ID NOT AVAILABLE when queryWarranty itself completed 2xx.
        if qw_ok:
            parsed = extract_acer_warranty_info(
                qw_payload=raw_res.get("qwJson") or raw_res.get("qwText"),
                find_payload=raw_res.get("findJson") or raw_res.get("findText"),
                serial=serial,
                date_hint=date_hint,
            )
            if parsed is not None:
                return parsed

        # Check DOM fallback before reporting transport error.
        dom_result = self._read_dom_fallback(serial=serial, page=page, selectors=selectors, date_hint=date_hint)
        if dom_result is not None:
            return dom_result

        err_bits = [
            bit
            for bit in (
                qw_err,
                raw_res.get("findErr"),
                f"qw HTTP {qw_status}" if qw_status else "",
                f"find HTTP {raw_res.get('findStatus')}" if raw_res.get("findStatus") else "",
            )
            if bit
        ]
        detail, _ = _format_acer_error("; ".join(err_bits) or "No usable Acer warranty response")
        return self.build_result(serial, STATUS_ERROR, error=detail)

    def _lookup_apn_once(
        self,
        serial: str,
        page: Any,
        cfg: Dict[str, Any],
        date_hint: Optional[str],
        captcha_handler: Optional[CaptchaHandler],
        logger: Optional[logging.Logger],
        force_reload: bool = False,
    ) -> LookupResult:
        """Query `https://apn.acer.co.in/Acer/WarrantyValidationDetails` inside Chromium."""
        selectors = cfg["selectors"]
        endpoints = cfg["api_endpoints"]
        timeouts = cfg["timeouts"]
        page_load_ms = int(timeouts.get("page_load_ms", 30000))

        cur_url = (getattr(page, "url", "") or "").lower()
        target_url = cfg["url"]
        if force_reload or "apn.acer.co.in/acer/warrantyvalidation" not in cur_url:
            self.log_info(logger, f"Acer APN: navigating to {target_url} for {serial}")
            nav_resp = page.goto(target_url, wait_until="domcontentloaded", timeout=page_load_ms)
            nav_status = getattr(nav_resp, "status", None) if nav_resp is not None else None
        else:
            nav_status = 200

        challenge = self._handle_captcha_if_present(
            serial=serial,
            page=page,
            selectors=selectors,
            block_status=nav_status if nav_status in (403, 429) else None,
            captcha_handler=captcha_handler,
            logger=logger,
        )
        if challenge is not None:
            return challenge

        if isinstance(nav_status, int) and nav_status in (500, 502, 503, 504):
            return self.build_result(
                serial,
                STATUS_ERROR,
                error=f"Acer APN landing page returned HTTP {nav_status}",
            )

        details_url = endpoints.get("warranty_validation_details") or "/Acer/WarrantyValidationDetails"
        raw_res = page.evaluate(
            _IN_PAGE_ACER_APN_JS,
            {"detailsUrl": details_url, "serial": serial},
        )
        if not isinstance(raw_res, dict):
            raw_res = {}

        apn_status = raw_res.get("apnStatus")
        apn_err = str(raw_res.get("apnErr") or "").strip()
        apn_text = str(raw_res.get("apnText") or "")

        if apn_status in (403, 429):
            ch2 = self._handle_captcha_if_present(
                serial=serial,
                page=page,
                selectors=selectors,
                block_status=apn_status,
                captcha_handler=captcha_handler,
                logger=logger,
            )
            if ch2 is not None:
                return ch2
            return self.build_result(serial, STATUS_ERROR, error=f"Acer APN returned HTTP {apn_status}")

        if not apn_err and isinstance(apn_status, int) and 200 <= apn_status < 300:
            parsed = extract_acer_apn_warranty_result(apn_text, serial=serial, date_hint=date_hint)
            if parsed is not None:
                return parsed

        dom_result = self._read_dom_fallback(serial=serial, page=page, selectors=selectors, date_hint=date_hint)
        if dom_result is not None:
            return dom_result

        detail = apn_err or (f"Acer APN HTTP {apn_status}" if apn_status else "No usable Acer APN warranty response")
        clean_err, _ = _format_acer_error(detail)
        return self.build_result(serial, STATUS_ERROR, error=clean_err)

    def _handle_captcha_if_present(
        self,
        serial: str,
        page: Any,
        selectors: Dict[str, str],
        block_status: Optional[int],
        captcha_handler: Optional[CaptchaHandler],
        logger: Optional[logging.Logger],
    ) -> Optional[LookupResult]:
        reason = self._detect_captcha_or_block(page, selectors, block_status)
        if not reason:
            return None

        self.log_warning(logger, f"Acer challenge detected for {serial}: {reason}")
        try:
            page.bring_to_front()
        except Exception:
            pass

        action = self.request_captcha_action(
            serial,
            captcha_handler,
            message=f"Acer verification/CAPTCHA detected ({reason}). Solve it in Chromium, then click Continue.",
        )
        if action == CaptchaAction.SKIP:
            return self.build_result(
                serial,
                STATUS_CAPTCHA_SKIPPED,
                error=f"CAPTCHA/challenge skipped by user ({reason})",
            )
        return None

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
                for idx in range(loc.count()):
                    if loc.nth(idx).is_visible():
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
                page.evaluate("() => (document.body ? document.body.innerText : '').slice(0, 2000)")
                or ""
            )
        except Exception:
            body_text = ""
        lowered = body_text.lower()
        for marker in _CAPTCHA_BODY_MARKERS:
            if marker in lowered:
                return f"Challenge text: {marker}"

        return None

    @staticmethod
    def _read_dom_fallback(
        serial: str, page: Any, selectors: Dict[str, str], date_hint: Optional[str]
    ) -> Optional[LookupResult]:
        w_text = ""
        e_text = ""
        try:
            w_loc = page.locator(selectors.get("warranty_container", "#warrantyContainer")).first
            if w_loc.count() > 0 and w_loc.is_visible():
                w_text = w_loc.inner_text()
        except Exception:
            pass
        try:
            e_loc = page.locator(selectors.get("error_message", "#error_msgs")).first
            if e_loc.count() > 0 and e_loc.is_visible():
                e_text = e_loc.inner_text()
        except Exception:
            pass
        return extract_acer_warranty_from_dom(w_text, e_text, serial=serial, date_hint=date_hint)
