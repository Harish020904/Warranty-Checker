"""Editable JSON configuration loader for vendor URLs, selectors, delays, and timeouts."""

from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
import sys
from typing import Any, Dict, Optional, Union
from urllib.parse import urlsplit

from core.logger import get_app_dir, get_data_dir

DEFAULT_CONFIG_REL_PATH = Path("config") / "vendors.json"

DEFAULT_CONFIG: Dict[str, Any] = {
    "min_delay_sec": 3,
    "max_delay_sec": 8,
    "max_retries": 2,
    "consecutive_failure_limit": 4,
    "timeouts": {
        "page_load_ms": 30000,
        "selector_ms": 15000,
        "response_ms": 20000,
        "captcha_wait_ms": 300000,
    },
    "browser": {
        "channel": "chromium",
        "headless": False,
    },
    "vendors": {
        "Dell": {
            "enabled": True,
            "url": "https://www.dell.com/support/home/en-in",
            "date_format": "",
            "selectors": {},
        },
        "Lenovo": {
            "enabled": True,
            "url": "https://pcsupport.lenovo.com/in/en/warranty-lookup",
            "date_format": "",
            "selectors": {},
        },
        "HP": {
            "enabled": True,
            "url": "https://support.hp.com/in-en/check-warranty",
            "date_format": "",
            "selectors": {},
        },
        "Acer": {
            "enabled": True,
            "url": "https://apn.acer.co.in/Acer/WarrantyValidation",
            "date_format": "%d/%m/%Y",
            "selectors": {},
        },
        "Apple": {
            "enabled": True,
            "url": "https://checkcoverage.apple.com/",
            "date_format": "",
            "selectors": {},
        },
    },
}


def resolve_config_path(config_path: Optional[Union[str, Path]] = None) -> Path:
    """Find config/vendors.json in source workspace or next to frozen .exe."""
    if config_path is not None:
        return Path(config_path)

    data_dir = get_data_dir()
    app_dir = get_app_dir()
    candidates = []
    if data_dir != app_dir:
        candidates.extend([
            data_dir / DEFAULT_CONFIG_REL_PATH,
            data_dir / "vendors.json",
        ])
    candidates.extend([
        app_dir / DEFAULT_CONFIG_REL_PATH,
        app_dir / "vendors.json",
    ])
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(Path(meipass) / DEFAULT_CONFIG_REL_PATH)
    else:
        repo_root = Path(__file__).resolve().parent.parent
        candidates.append(repo_root / DEFAULT_CONFIG_REL_PATH)

    for candidate in candidates:
        if candidate.exists():
            return candidate
    return candidates[0]


def _deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    merged = deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = deepcopy(value)
    return merged


def validate_https_url(
    url: Any,
    *,
    allow_relative: bool = False,
    label: str = "URL",
) -> str:
    """Validate that a URL uses https:// (or is a safe relative path when allowed)."""
    if not isinstance(url, str):
        raise ValueError(f"{label} must be a string")
    clean = url.strip()
    if not clean:
        raise ValueError(f"{label} must not be empty")
    parsed = urlsplit(clean)
    if allow_relative and not parsed.scheme and not parsed.netloc and not clean.startswith("//"):
        return clean
    if parsed.scheme.lower() != "https" or not parsed.netloc:
        raise ValueError(f"{label} must use https:// (got {clean!r})")
    return clean


def _validate_vendor_urls(brand: str, vendor_cfg: Dict[str, Any]) -> None:
    """Ensure a vendor's url and api_endpoints entries enforce https:// (or relative paths for endpoints)."""
    url = vendor_cfg.get("url")
    if url is not None:
        if not isinstance(url, str):
            raise ValueError(f"Vendor {brand!r} url must be a string")
        if url.strip():
            validate_https_url(url, allow_relative=False, label=f"Vendor {brand!r} url")

    api_endpoints = vendor_cfg.get("api_endpoints")
    if api_endpoints is not None:
        if not isinstance(api_endpoints, dict):
            raise ValueError(f"Vendor {brand!r} api_endpoints must be a JSON object")
        for ep_name, ep_url in api_endpoints.items():
            if ep_url is None:
                continue
            if not isinstance(ep_url, str):
                raise ValueError(f"Vendor {brand!r} api_endpoints[{ep_name!r}] must be a string")
            if ep_url.strip():
                validate_https_url(
                    ep_url,
                    allow_relative=True,
                    label=f"Vendor {brand!r} api_endpoints[{ep_name!r}]",
                )


def _validate_config(config: Dict[str, Any]) -> Dict[str, Any]:
    min_delay = float(config.get("min_delay_sec", 3))
    max_delay = float(config.get("max_delay_sec", 8))
    if min_delay < 0:
        raise ValueError("min_delay_sec must be >= 0")
    if max_delay < min_delay:
        raise ValueError("max_delay_sec must be >= min_delay_sec")

    max_retries = int(config.get("max_retries", 2))
    if max_retries < 0:
        raise ValueError("max_retries must be >= 0")

    failure_limit = int(config.get("consecutive_failure_limit", 4))
    if failure_limit < 1:
        raise ValueError("consecutive_failure_limit must be >= 1")

    timeouts = config.get("timeouts", {})
    if not isinstance(timeouts, dict):
        raise ValueError("timeouts must be a JSON object")
    for key, val in timeouts.items():
        if int(val) <= 0:
            raise ValueError(f"Timeout {key!r} must be > 0")

    vendors = config.get("vendors", {})
    if not isinstance(vendors, dict):
        raise ValueError("vendors must be a JSON object")
    for brand, vendor_cfg in vendors.items():
        if not isinstance(vendor_cfg, dict):
            raise ValueError(f"Vendor {brand!r} config must be a JSON object")
        _validate_vendor_urls(brand, vendor_cfg)

    return config


def load_config(config_path: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    """Load editable vendor config merged with defaults and validate limits."""
    path = resolve_config_path(config_path)
    if not path.exists():
        if config_path is not None:
            raise FileNotFoundError(f"Config file not found: {path}")
        return _validate_config(deepcopy(DEFAULT_CONFIG))

    raw_text = path.read_text(encoding="utf-8-sig")
    loaded = json.loads(raw_text)
    if not isinstance(loaded, dict):
        raise ValueError(f"Config root in {path} must be a JSON object")

    merged = _deep_merge(DEFAULT_CONFIG, loaded)
    return _validate_config(merged)


def get_vendor_config(config: Dict[str, Any], brand: str) -> Dict[str, Any]:
    """Return effective configuration for one vendor, merging global defaults."""
    vendors = config.get("vendors", {})
    vendor_specific = vendors.get(brand, {}) if isinstance(vendors, dict) else {}

    effective: Dict[str, Any] = {
        "brand": brand,
        "enabled": vendor_specific.get("enabled", True),
        "url": vendor_specific.get("url", ""),
        "date_format": vendor_specific.get("date_format", ""),
        "selectors": deepcopy(vendor_specific.get("selectors", {})),
        "min_delay_sec": vendor_specific.get("min_delay_sec", config.get("min_delay_sec", 3)),
        "max_delay_sec": vendor_specific.get("max_delay_sec", config.get("max_delay_sec", 8)),
        "max_retries": vendor_specific.get("max_retries", config.get("max_retries", 2)),
        "consecutive_failure_limit": vendor_specific.get(
            "consecutive_failure_limit", config.get("consecutive_failure_limit", 4)
        ),
        "timeouts": _deep_merge(
            config.get("timeouts", {}),
            vendor_specific.get("timeouts", {}) if isinstance(vendor_specific.get("timeouts"), dict) else {},
        ),
        "browser": deepcopy(config.get("browser", {})),
    }
    for key, val in vendor_specific.items():
        if key not in effective:
            effective[key] = deepcopy(val)
    _validate_vendor_urls(brand, effective)
    return effective
