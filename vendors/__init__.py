"""Vendor adapter package, shared base contract, and adapter registry.

Registry contract for runners (CLI, desktop GUI, localhost web UI):
- ``list_registered_brands()`` returns a tuple of canonical brand names that
  currently have a registered adapter implementation (e.g. ``("Dell", "Lenovo", "HP")``).
- ``has_adapter(brand)`` checks whether ``brand`` (canonical or normalizable
  via ``core.brand_detect.normalize_brand``) maps to a registered adapter.
- ``get_adapter(brand)`` returns a fresh ``VendorAdapter`` instance for the
  given brand, raising ``ValueError`` if ``brand`` is blank and ``KeyError`` if
  no adapter is registered for that brand.
"""

from __future__ import annotations

from typing import Dict, Tuple, Type

from core.brand_detect import normalize_brand
from vendors.acer import AcerAdapter
from vendors.apple import AppleAdapter
from vendors.base import CaptchaHandler, VendorAdapter
from vendors.dell import DellAdapter
from vendors.hp import HPAdapter
from vendors.lenovo import LenovoAdapter

ADAPTER_REGISTRY: Dict[str, Type[VendorAdapter]] = {
    "Dell": DellAdapter,
    "Lenovo": LenovoAdapter,
    "HP": HPAdapter,
    "Acer": AcerAdapter,
    "Apple": AppleAdapter,
}


def _resolve_canonical_brand(brand: str) -> str:
    if not isinstance(brand, str) or not brand.strip():
        raise ValueError("Brand name must be a non-empty string")
    stripped = brand.strip()
    if stripped in ADAPTER_REGISTRY:
        return stripped
    normalized, is_supported = normalize_brand(stripped)
    if is_supported and normalized:
        return normalized
    return normalized or stripped


def list_registered_brands() -> Tuple[str, ...]:
    """Return canonical brand names currently backed by a registered VendorAdapter."""
    return tuple(ADAPTER_REGISTRY.keys())


def has_adapter(brand: str) -> bool:
    """Return True if a VendorAdapter is registered for the given brand."""
    if not isinstance(brand, str) or not brand.strip():
        return False
    try:
        canonical = _resolve_canonical_brand(brand)
    except ValueError:
        return False
    return canonical in ADAPTER_REGISTRY


def get_adapter(brand: str) -> VendorAdapter:
    """Instantiate and return the registered VendorAdapter for ``brand``.

    Raises:
        ValueError: If ``brand`` is empty or not a string.
        KeyError: If no adapter is registered for the resolved brand.
    """
    canonical = _resolve_canonical_brand(brand)
    adapter_cls = ADAPTER_REGISTRY.get(canonical)
    if adapter_cls is None:
        raise KeyError(
            f"No vendor adapter registered for brand {canonical!r}. "
            f"Registered brands: {', '.join(ADAPTER_REGISTRY.keys()) or '(none)'}"
        )
    return adapter_cls()


__all__ = [
    "ADAPTER_REGISTRY",
    "AcerAdapter",
    "AppleAdapter",
    "CaptchaHandler",
    "DellAdapter",
    "HPAdapter",
    "LenovoAdapter",
    "VendorAdapter",
    "get_adapter",
    "has_adapter",
    "list_registered_brands",
]
