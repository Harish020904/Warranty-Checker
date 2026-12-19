"""Dell India warranty lookup adapter using a real Playwright Chromium session."""

from __future__ import annotations

import copy
import json
import logging
import random
import re
import time
from typing import Any, Dict, Iterable, Optional, Tuple
from urllib.parse import urljoin, urlparse

from core.config_loader import validate_https_url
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


DEFAULT_DELL_URL = "https://www.dell.com/support/contractservices/en-in/"
DEFAULT_DELL_DATE_FORMAT = "%B %d, %Y"

DEFAULT_DELL_SELECTORS: Dict[str, str] = {
    "serial_input": "#homemfe-dropdown-input",
    "submit_button": "#btnSubmit",
    "cookie_accept": "#onetrust-accept-btn-handler",
    "cookie_banner": "#onetrust-banner-sdk",
    "error_message": "#divValMsgEntryError:not(.dds__message-bar--hide), #spanValMsgEntryError",
    "unauth_message": "#divUnAuthMsgEntryError:not(.dds__message-bar--hide), #spanUnAuthMsgEntryError",
    "product_id_prompt": (
        "[data-testid*='product-id' i], "
        "input[name*='productid' i], "
        "input[id*='productid' i]"
    ),
    "warranty_card": "#mfe-productdetails, #divSupportSvcProduct",
    "warranty_name": "#warrantydisplaytext",
    "warranty_status": "#warrantystatusenddatetext, #warrantystatustextdate",
    "captcha_indicator": (
        "iframe[src*='captcha' i], "
        "iframe[src*='recaptcha' i], "
        "iframe[src*='hcaptcha' i], "
        "iframe[src*='turnstile' i], "
        ".g-recaptcha, "
        ".h-captcha, "
        "#sec-if-cpt-container, "
        "#px-captcha, "
        "#challenge-running, "
        "#cf-challenge-running"
    ),
}

DEFAULT_DELL_API_ENDPOINTS: Dict[str, str] = {
    "af": "https://www.dell.com/support/contractservices/en-in/af",
    "encvalue": "https://www.dell.com/support/components/detectproduct/encvalue",
    "contractservices_api": (
        "https://www.dell.com/support/contractservices/en-in/entitlement/contractservicesapi/v1"
    ),
    "validate_asset": "https://www.dell.com/support/assetdiscovery/en-in/validate/asset",
    "product_details": (
        "https://www.dell.com/support/home/en-in/product-support/servicetag/{serial}/warranty"
    ),
}

ASSET_FORMAT_MAP: Dict[int, str] = {
    0: "servicetag",
    1: "serialnumber",
    2: "mcc",
    3: "mvs",
}

_CAPTCHA_BODY_MARKERS: Tuple[str, ...] = (
    "verify you are human",
    "complete the security check",
    "pardon our interruption",
    "unusual traffic from your computer",
    "are you a robot",
    "checking your browser before accessing",
    "attention required! | cloudflare",
    "sec-if-cpt-container",
)

_AUTH_MARKERS: Tuple[str, ...] = (
    "not authorized",
    "sign in with another account",
    "account permissions do not allow",
    "register for access",
    "please sign in",
)

_PRODUCT_ID_MARKERS: Tuple[str, ...] = (
    "product id required",
    "enter product id",
    "select product id",
    "multiple products found",
    "choose your product",
)

_NOT_FOUND_MARKERS: Tuple[str, ...] = (
    "invalid asset",
    "no match for that service tag",
    "service tag not found",
    "no warranty found",
    "not found",
)

_IN_PAGE_LOOKUP_JS = """
async ({ afUrl, encUrl, csUrl, serial, assetFormatMap }) => {
  const out = {
    afStatus: null,
    afText: "",
    afJson: null,
    encStatus: null,
    encText: "",
    csStatus: null,
    csText: "",
    csJson: null,
    assetFormat: "servicetag",
    ea: "",
    fetchError: ""
  };

  try {
    const afResp = await fetch(afUrl, {
      method: "POST",
      credentials: "include",
      headers: {
        "Content-Type": "application/json",
        "X-Robots-Tag": "noindex"
      },
      body: JSON.stringify({ identifier: serial })
    });
    out.afStatus = afResp.status;
    out.afText = await afResp.text();
    try {
      out.afJson = JSON.parse(out.afText);
    } catch (_) {
      out.afJson = null;
    }
  } catch (err) {
    out.fetchError = `af fetch error: ${err && err.message ? err.message : String(err)}`;
  }

  let afCode = null;
  if (out.afJson && typeof out.afJson === "object") {
    if (typeof out.afJson.af === "number") {
      afCode = out.afJson.af;
    }
    if (typeof out.afJson.ea === "string") {
      out.ea = out.afJson.ea.trim();
    }
  }

  if (afCode === -1) {
    return out;
  }

  if (!out.ea && encUrl) {
    try {
      const base = encUrl.replace(/\\/+$/, "");
      const encResp = await fetch(
        `${base}/${encodeURIComponent(serial)}?appname=warranty`,
        {
          method: "GET",
          credentials: "include"
        }
      );
      out.encStatus = encResp.status;
      out.encText = (await encResp.text()).trim();
      if (encResp.status === 200 && out.encText && !out.encText.startsWith("<")) {
        out.ea = out.encText.replace(/^"|"$/g, "").trim();
      }
    } catch (err) {
      if (!out.fetchError) {
        out.fetchError = `encvalue fetch error: ${err && err.message ? err.message : String(err)}`;
      }
    }
  }

  if (!out.ea) {
    return out;
  }

  const fmtKey = afCode === null ? "0" : String(afCode);
  out.assetFormat = (assetFormatMap && assetFormatMap[fmtKey]) || "servicetag";

  try {
    const csResp = await fetch(csUrl, {
      method: "POST",
      credentials: "include",
      headers: {
        "Content-Type": "application/json"
      },
      body: JSON.stringify({
        assetFormat: out.assetFormat,
        assetId: out.ea,
        appName: "home"
      })
    });
    out.csStatus = csResp.status;
    out.csText = await csResp.text();
    try {
      out.csJson = JSON.parse(out.csText);
    } catch (_) {
      out.csJson = null;
    }
  } catch (err) {
    out.fetchError = `contractservices fetch error: ${err && err.message ? err.message : String(err)}`;
  }

  return out;
}
"""


def _non_empty_merge(defaults: Dict[str, str], override: Any) -> Dict[str, str]:
    """Merge string mappings while ignoring missing or empty placeholder strings."""
    merged = dict(defaults)
    if isinstance(override, dict):
        for key, value in override.items():
            if isinstance(value, str) and value.strip():
                merged[key] = value.strip()
    return merged


def _resolve_endpoint_url(base_url: str, endpoint: str) -> str:
    """Resolve relative endpoint paths against the active Dell HTTPS base origin."""
    clean = validate_https_url(endpoint, allow_relative=True, label="Dell api_endpoints entry")
    parsed = urlparse(clean)
    if parsed.scheme.lower() == "https" and parsed.netloc:
        return clean
    safe_base = validate_https_url(base_url, allow_relative=False, label="Dell url")
    parsed_base = urlparse(safe_base)
    origin = f"{parsed_base.scheme}://{parsed_base.netloc}"
    resolved = urljoin(origin + "/", clean.lstrip("/"))
    return validate_https_url(resolved, allow_relative=False, label="Dell resolved endpoint")


def resolve_dell_config(config: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Resolve Dell configuration merged with safe defaults without clobbering empty strings."""
    raw = copy.deepcopy(config) if isinstance(config, dict) else {}
    vendors = raw.get("vendors")
    if isinstance(vendors, dict) and isinstance(vendors.get("Dell"), dict):
        vendor_cfg = copy.deepcopy(vendors["Dell"])
        # Preserve top-level timing/retry defaults unless overridden at vendor level
        timeouts = copy.deepcopy(raw.get("timeouts")) if isinstance(raw.get("timeouts"), dict) else {}
        if isinstance(vendor_cfg.get("timeouts"), dict):
            timeouts.update(vendor_cfg["timeouts"])
        cfg: Dict[str, Any] = {
            **{k: v for k, v in raw.items() if k != "vendors"},
            **vendor_cfg,
        }
        if timeouts:
            cfg["timeouts"] = timeouts
    else:
        cfg = raw

    raw_url = cfg.get("url")
    if raw_url is not None and not isinstance(raw_url, str):
        raise ValueError("Dell url must be a string")
    url = raw_url.strip() if isinstance(raw_url, str) and raw_url.strip() else DEFAULT_DELL_URL
    url = validate_https_url(url, allow_relative=False, label="Dell url")

    raw_fmt = cfg.get("date_format")
    date_format = (
        raw_fmt.strip()
        if isinstance(raw_fmt, str) and raw_fmt.strip()
        else DEFAULT_DELL_DATE_FORMAT
    )

    selectors = _non_empty_merge(DEFAULT_DELL_SELECTORS, cfg.get("selectors"))
    raw_ep_override = cfg.get("api_endpoints")
    if isinstance(raw_ep_override, dict):
        for ep_key, ep_val in raw_ep_override.items():
            if ep_val is not None and not isinstance(ep_val, str):
                raise ValueError(f"Dell api_endpoints[{ep_key!r}] must be a string")
    raw_endpoints = _non_empty_merge(DEFAULT_DELL_API_ENDPOINTS, raw_ep_override)
    endpoints = {k: _resolve_endpoint_url(url, v) for k, v in raw_endpoints.items()}

    timeouts = cfg.get("timeouts") if isinstance(cfg.get("timeouts"), dict) else {}
    resolved_timeouts = {
        "page_load_ms": int(timeouts.get("page_load_ms", 30000)),
        "selector_ms": int(timeouts.get("selector_ms", 15000)),
        "response_ms": int(timeouts.get("response_ms", 20000)),
        "captcha_wait_ms": int(timeouts.get("captcha_wait_ms", 300000)),
    }

    return {
        "url": url,
        "date_format": date_format,
        "selectors": selectors,
        "api_endpoints": endpoints,
        "timeouts": resolved_timeouts,
        "max_retries": int(cfg.get("max_retries", 2)),
        "retry_backoff_sec": float(cfg.get("retry_backoff_sec", 1.5)),
        "min_delay_sec": float(cfg.get("min_delay_sec", 3)),
        "max_delay_sec": float(cfg.get("max_delay_sec", 8)),
    }


def _parse_dell_date_text(value: Any, date_hint: Optional[str]) -> str:
    """Parse a Dell date string using the configured hint and generic formats."""
    if not isinstance(value, str) or not value.strip():
        return ""
    text = value.strip()
    parsed = parse_date(text, date_hint=date_hint)
    if parsed is None and date_hint:
        parsed = parse_date(text, date_hint=None)
    if parsed is None:
        return ""
    return parsed.strftime("%d-%m-%Y")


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


def _contains_any(text: str, markers: Iterable[str]) -> bool:
    lowered = text.lower()
    return any(marker in lowered for marker in markers)


def extract_dell_warranty_info(
    cs_payload: Any,
    af_payload: Any = None,
    date_hint: Optional[str] = DEFAULT_DELL_DATE_FORMAT,
    serial: str = "",
) -> LookupResult:
    """Map Dell `/af` + `/contractservicesapi/v1` JSON responses to a normalized LookupResult."""
    af_data = _try_parse_json(af_payload)
    cs_data = _try_parse_json(cs_payload)

    af_code = af_data.get("af") if isinstance(af_data, dict) else None
    if af_code == -1 and cs_data is None:
        return LookupResult(
            serial_number=serial,
            brand="Dell",
            status=STATUS_NOT_FOUND,
            error="Invalid asset.",
        )

    if cs_data is None:
        return LookupResult(
            serial_number=serial,
            brand="Dell",
            status=STATUS_ERROR,
            error="Empty or invalid JSON from Dell contractservices API",
        )

    start_iso = _parse_dell_date_text(
        cs_data.get("warrantyStartDate") or cs_data.get("warrantyStartDateUtc"),
        date_hint,
    )
    end_iso = _parse_dell_date_text(
        cs_data.get("warrantyEndDate") or cs_data.get("warrantyEndDateUtc"),
        date_hint,
    )

    if end_iso:
        error_msg = "" if start_iso else START_DATE_MISSING_MSG
        return LookupResult(
            serial_number=serial,
            brand="Dell",
            status=STATUS_OK,
            warranty_start=start_iso,
            warranty_end=end_iso,
            error=error_msg,
        )

    if start_iso and not end_iso:
        return LookupResult(
            serial_number=serial,
            brand="Dell",
            status=STATUS_MANUAL_CHECK_NEEDED,
            error="Warranty start date present without end date",
        )

    resp_code = str(cs_data.get("warrantyResponseCode") or "").strip()
    err_msg = str(cs_data.get("warrantyResponseErrorMessage") or "").strip()
    off_reason = str(cs_data.get("offSupportReason") or "").strip()
    heading = str(cs_data.get("supportServicesHeading") or "").strip()
    svc_text = str(cs_data.get("supportServicesText") or "").strip()
    combined = " ".join(part for part in (err_msg, off_reason, heading, svc_text) if part)

    if _contains_any(combined, _PRODUCT_ID_MARKERS):
        return LookupResult(
            serial_number=serial,
            brand="Dell",
            status=STATUS_PRODUCT_ID_NOT_AVAILABLE,
            error=err_msg or heading or "Product ID required by vendor",
        )

    if resp_code == "204" or af_code == -1 or _contains_any(combined, _NOT_FOUND_MARKERS):
        return LookupResult(
            serial_number=serial,
            brand="Dell",
            status=STATUS_NOT_FOUND,
            error=err_msg or off_reason or "Invalid asset.",
        )

    if (
        af_code == 1
        or svc_text.lower() == "contract status"
        or bool(cs_data.get("isMaxRestriction"))
        or _contains_any(combined, _AUTH_MARKERS)
    ):
        detail = err_msg or off_reason or heading or "Sign-in or manual verification required"
        return LookupResult(
            serial_number=serial,
            brand="Dell",
            status=STATUS_MANUAL_CHECK_NEEDED,
            error=detail,
        )

    if cs_data.get("isIssueWithAsset") or cs_data.get("onSupport") is False:
        detail = off_reason or err_msg or heading or "Warranty details unavailable on Dell support"
        return LookupResult(
            serial_number=serial,
            brand="Dell",
            status=STATUS_NOT_FOUND,
            error=detail,
        )

    return LookupResult(
        serial_number=serial,
        brand="Dell",
        status=STATUS_MANUAL_CHECK_NEEDED,
        error=err_msg or heading or "Warranty dates not present in Dell response",
    )


def extract_dell_warranty_from_dom(
    status_text: str,
    serial: str,
    date_hint: Optional[str] = DEFAULT_DELL_DATE_FORMAT,
) -> Optional[LookupResult]:
    """Parse fallback rendered text from `#warrantystatusenddatetext` / productdetails DOM."""
    if not isinstance(status_text, str) or not status_text.strip():
        return None
    dates = re.findall(r"([A-Za-z]+\s+\d{1,2},\s+\d{4}|\d{4}-\d{2}-\d{2}|\d{2}/\d{2}/\d{4})", status_text)
    parsed = [_parse_dell_date_text(token, date_hint) for token in dates]
    parsed = [d for d in parsed if d]
    if not parsed:
        return None
    if len(parsed) >= 2:
        return LookupResult(
            serial_number=serial,
            brand="Dell",
            status=STATUS_OK,
            warranty_start=parsed[0],
            warranty_end=parsed[-1],
        )
    return LookupResult(
        serial_number=serial,
        brand="Dell",
        status=STATUS_OK,
        warranty_start="",
        warranty_end=parsed[0],
        error=START_DATE_MISSING_MSG,
    )


class DellAdapter(VendorAdapter):
    """Warranty lookup adapter for Dell India (`en-in`)."""

    brand = "Dell"

    def lookup(
        self,
        serial: str,
        page: Any,
        config: Dict[str, Any],
        captcha_handler: Optional[CaptchaHandler] = None,
        logger: Optional[logging.Logger] = None,
    ) -> LookupResult:
        clean_serial = (serial or "").strip().upper()
        if not clean_serial or len(clean_serial) < 3 or any(ch.isspace() for ch in clean_serial):
            return self.build_result(
                serial=clean_serial,
                status=STATUS_INVALID_SERIAL_FORMAT,
                error="Empty or invalid Dell serial/Service Tag format",
            )

        try:
            cfg = resolve_dell_config(config)
        except ValueError as exc:
            return self.build_result(
                serial=clean_serial,
                status=STATUS_ERROR,
                error=str(exc),
            )
        max_retries = max(0, int(cfg["max_retries"]))
        last_error = "Lookup failed"

        for attempt in range(max_retries + 1):
            force_reload = attempt > 0
            try:
                result = self._attempt_lookup(
                    serial=clean_serial,
                    page=page,
                    cfg=cfg,
                    captcha_handler=captcha_handler,
                    logger=logger,
                    force_reload=force_reload,
                )
            except Exception as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                self.log_warning(
                    logger,
                    f"[Dell] Attempt {attempt + 1}/{max_retries + 1} failed for {clean_serial}: {last_error}",
                )
                if attempt < max_retries:
                    self._sleep_retry_backoff(cfg, attempt)
                continue

            if result.status == STATUS_ERROR and attempt < max_retries:
                last_error = result.error or last_error
                self.log_warning(
                    logger,
                    f"[Dell] Transient error on attempt {attempt + 1}/{max_retries + 1} for "
                    f"{clean_serial}: {last_error}",
                )
                self._sleep_retry_backoff(cfg, attempt)
                continue

            return result

        return self.build_result(
            serial=clean_serial,
            status=STATUS_ERROR,
            error=last_error,
        )

    def _attempt_lookup(
        self,
        serial: str,
        page: Any,
        cfg: Dict[str, Any],
        captcha_handler: Optional[CaptchaHandler],
        logger: Optional[logging.Logger],
        force_reload: bool = False,
    ) -> LookupResult:
        selectors = cfg["selectors"]
        timeouts = cfg["timeouts"]
        endpoints = cfg["api_endpoints"]

        self._ensure_session(page, cfg, force_reload=force_reload, logger=logger)
        self._dismiss_cookies(page, selectors, logger=logger)

        if self._has_interactive_captcha(page, selectors):
            action = self._handle_captcha_challenge(
                serial=serial,
                page=page,
                cfg=cfg,
                captcha_handler=captcha_handler,
                reason="CAPTCHA / anti-bot challenge detected on Dell page.",
                logger=logger,
            )
            if action == CaptchaAction.SKIP:
                return self.build_result(
                    serial=serial,
                    status=STATUS_CAPTCHA_SKIPPED,
                    error="CAPTCHA skipped by user",
                )
            self._dismiss_cookies(page, selectors, logger=logger)

        if self._is_product_id_prompt_visible(page, selectors):
            return self.build_result(
                serial=serial,
                status=STATUS_PRODUCT_ID_NOT_AVAILABLE,
                error="Product ID prompt shown by vendor",
            )

        current_url = (getattr(page, "url", "") or "").lower()
        if "/authorize" in current_url and "dell.com" in current_url:
            return self.build_result(
                serial=serial,
                status=STATUS_MANUAL_CHECK_NEEDED,
                error="Dell sign-in page intercepted session",
            )

        payload_args = {
            "afUrl": endpoints["af"],
            "encUrl": endpoints["encvalue"],
            "csUrl": endpoints["contractservices_api"],
            "serial": serial,
            "assetFormatMap": {str(k): v for k, v in ASSET_FORMAT_MAP.items()},
        }
        raw = page.evaluate(_IN_PAGE_LOOKUP_JS, payload_args)
        if not isinstance(raw, dict):
            return self.build_result(
                serial=serial,
                status=STATUS_ERROR,
                error="Unexpected non-dict result from Dell browser lookup script",
            )

        if self._has_block_status(raw) and self._has_interactive_captcha(page, selectors):
            action = self._handle_captcha_challenge(
                serial=serial,
                page=page,
                cfg=cfg,
                captcha_handler=captcha_handler,
                reason="Anti-bot challenge triggered after HTTP 403/429 on Dell API.",
                logger=logger,
            )
            if action == CaptchaAction.SKIP:
                return self.build_result(
                    serial=serial,
                    status=STATUS_CAPTCHA_SKIPPED,
                    error="CAPTCHA skipped by user",
                )
            self._dismiss_cookies(page, selectors, logger=logger)
            raw = page.evaluate(_IN_PAGE_LOOKUP_JS, payload_args)
            if not isinstance(raw, dict):
                return self.build_result(
                    serial=serial,
                    status=STATUS_ERROR,
                    error="Unexpected non-dict result from Dell browser lookup script",
                )

        fetch_error = str(raw.get("fetchError") or "").strip()
        af_status = raw.get("afStatus")
        cs_status = raw.get("csStatus")
        enc_status = raw.get("encStatus")
        af_json = _try_parse_json(raw.get("afJson") if raw.get("afJson") is not None else raw.get("afText"))
        cs_json = _try_parse_json(raw.get("csJson") if raw.get("csJson") is not None else raw.get("csText"))
        cs_text = str(raw.get("csText") or "")
        af_text = str(raw.get("afText") or "")

        if self._has_block_status(raw):
            blocked_code = next(c for c in (af_status, cs_status, enc_status) if c in (403, 429))
            return self.build_result(
                serial=serial,
                status=STATUS_ERROR,
                error=f"HTTP {blocked_code} Access Denied / rate-limited on Dell endpoint",
            )

        if af_json is None and cs_json is None:
            dom_fallback = self._read_dom_fallback(page, selectors, serial, cfg["date_format"])
            if dom_fallback is not None:
                return dom_fallback
            status_desc = f"af={af_status}, enc={enc_status}, cs={cs_status}"
            snippet = (fetch_error or cs_text or af_text).strip()[:160]
            return self.build_result(
                serial=serial,
                status=STATUS_ERROR,
                error=f"Dell API lookup returned no JSON ({status_desc}): {snippet}".strip(),
            )

        if isinstance(af_json, dict) and af_json.get("af") == -1 and cs_json is None:
            return self.build_result(
                serial=serial,
                status=STATUS_NOT_FOUND,
                error="Invalid asset.",
            )

        if cs_status is not None and cs_status not in (200, 204):
            return self.build_result(
                serial=serial,
                status=STATUS_ERROR,
                error=f"Dell contractservicesapi returned HTTP {cs_status}",
            )

        parsed = extract_dell_warranty_info(
            cs_payload=cs_json,
            af_payload=af_json,
            date_hint=cfg["date_format"],
            serial=serial,
        )
        return self.build_result(
            serial=serial,
            status=parsed.status,
            warranty_start=parsed.warranty_start,
            warranty_end=parsed.warranty_end,
            error=parsed.error,
            date_hint=cfg["date_format"],
        )

    def _ensure_session(
        self,
        page: Any,
        cfg: Dict[str, Any],
        force_reload: bool,
        logger: Optional[logging.Logger],
    ) -> None:
        current_url = (getattr(page, "url", "") or "").lower()
        target_url = cfg["url"]
        page_load_ms = cfg["timeouts"]["page_load_ms"]
        selector_ms = cfg["timeouts"]["selector_ms"]
        serial_input = cfg["selectors"].get("serial_input")

        needs_nav = (
            force_reload
            or "dell.com/support/" not in current_url
            or "/authorize" in current_url
        )
        if needs_nav:
            self.log_info(logger, f"[Dell] Navigating to {target_url}")
            page.goto(target_url, wait_until="domcontentloaded", timeout=page_load_ms)

        if serial_input and hasattr(page, "locator"):
            try:
                loc = page.locator(serial_input).first
                if hasattr(loc, "wait_for"):
                    loc.wait_for(state="attached", timeout=min(selector_ms, 8000))
            except Exception:
                pass

    def _dismiss_cookies(
        self,
        page: Any,
        selectors: Dict[str, str],
        logger: Optional[logging.Logger],
    ) -> None:
        cookie_sel = selectors.get("cookie_accept")
        if not cookie_sel or not hasattr(page, "locator"):
            return
        try:
            btn = page.locator(cookie_sel).first
            if hasattr(btn, "is_visible") and btn.is_visible(timeout=800):
                btn.click(timeout=3000)
                self.log_info(logger, "[Dell] Dismissed OneTrust cookie banner")
        except Exception:
            pass

    def _is_product_id_prompt_visible(self, page: Any, selectors: Dict[str, str]) -> bool:
        sel = selectors.get("product_id_prompt")
        if not sel or not hasattr(page, "locator"):
            return False
        try:
            loc = page.locator(sel).first
            return bool(loc.is_visible(timeout=300))
        except Exception:
            return False

    def _has_interactive_captcha(self, page: Any, selectors: Dict[str, str]) -> bool:
        ind_sel = selectors.get("captcha_indicator")
        if ind_sel and hasattr(page, "locator"):
            try:
                loc = page.locator(ind_sel).first
                if hasattr(loc, "is_visible") and loc.is_visible(timeout=300):
                    return True
            except Exception:
                pass

        try:
            title = (page.title() or "").lower() if hasattr(page, "title") else ""
        except Exception:
            title = ""
        if "access denied" in title and "dell" not in title:
            return True

        try:
            body_text = (page.inner_text("body") or "").lower() if hasattr(page, "inner_text") else ""
        except Exception:
            body_text = ""

        if "errors.edgesuite.net" in body_text and "access denied" in body_text:
            return True
        return _contains_any(body_text, _CAPTCHA_BODY_MARKERS)

    def _handle_captcha_challenge(
        self,
        serial: str,
        page: Any,
        cfg: Dict[str, Any],
        captcha_handler: Optional[CaptchaHandler],
        reason: str,
        logger: Optional[logging.Logger],
    ) -> CaptchaAction:
        self.log_warning(logger, f"[Dell] {reason} Pausing for user action ({serial}).")
        if hasattr(page, "bring_to_front"):
            try:
                page.bring_to_front()
            except Exception:
                pass
        action = self.request_captcha_action(serial=serial, captcha_handler=captcha_handler, message=reason)
        if action == CaptchaAction.CONTINUE:
            try:
                page.goto(cfg["url"], wait_until="domcontentloaded", timeout=cfg["timeouts"]["page_load_ms"])
            except Exception:
                pass
        return action

    def _read_dom_fallback(
        self,
        page: Any,
        selectors: Dict[str, str],
        serial: str,
        date_hint: Optional[str],
    ) -> Optional[LookupResult]:
        if not hasattr(page, "locator"):
            return None

        try:
            unauth_sel = selectors.get("unauth_message")
            if unauth_sel:
                unauth_loc = page.locator(unauth_sel).first
                if hasattr(unauth_loc, "is_visible") and unauth_loc.is_visible(timeout=200):
                    txt = (unauth_loc.inner_text() or "").strip()
                    return self.build_result(
                        serial=serial,
                        status=STATUS_MANUAL_CHECK_NEEDED,
                        error=txt or "Unauthorized to view this product",
                    )
        except Exception:
            pass

        try:
            err_sel = selectors.get("error_message")
            if err_sel:
                err_loc = page.locator(err_sel).first
                if hasattr(err_loc, "is_visible") and err_loc.is_visible(timeout=200):
                    txt = (err_loc.inner_text() or "").strip()
                    if txt:
                        return self.build_result(
                            serial=serial,
                            status=STATUS_NOT_FOUND,
                            error=txt,
                        )
        except Exception:
            pass

        try:
            status_sel = selectors.get("warranty_status")
            if status_sel:
                status_loc = page.locator(status_sel).first
                if hasattr(status_loc, "is_visible") and status_loc.is_visible(timeout=200):
                    txt = (status_loc.inner_text() or "").strip()
                    parsed = extract_dell_warranty_from_dom(txt, serial=serial, date_hint=date_hint)
                    if parsed is not None:
                        return parsed
        except Exception:
            pass

        return None

    @staticmethod
    def _has_block_status(raw: Dict[str, Any]) -> bool:
        return any(
            raw.get(field) in (403, 429)
            for field in ("afStatus", "csStatus", "encStatus")
        )

    @staticmethod
    def _sleep_retry_backoff(cfg: Dict[str, Any], attempt: int) -> None:
        base = float(cfg.get("retry_backoff_sec", 1.5))
        if base <= 0:
            return
        delay = base * (2 ** attempt) + random.uniform(0.0, 0.5)
        time.sleep(delay)
