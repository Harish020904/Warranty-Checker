"""Brand normalization and separately-trained per-vendor serial classification."""

from __future__ import annotations

import re
from typing import Dict, Iterable, Mapping, Optional, Tuple

from core.models import UNKNOWN_BRAND
from core.serial_classifier import (
    MultiVendorSerialClassifier,
    build_default_classifier,
)

_MISSING_BRAND_TOKENS = frozenset(
    {"", "-", "--", "N/A", "NA", "NONE", "NULL"}
)

_CORPORATE_SUFFIXES = frozenset(
    {
        "INDIA",
        "IN",
        "PVT",
        "LTD",
        "PRIVATE",
        "LIMITED",
        "INC",
        "INCORPORATED",
        "CORP",
        "CORPORATION",
        "CO",
        "COMPANY",
        "LLC",
        "LLP",
        "PLC",
        "GMBH",
        "INTL",
        "INTERNATIONAL",
        "TECH",
        "TECHNOLOGIES",
        "TECHNOLOGY",
        "COMPUTERS",
        "COMPUTER",
        "SYSTEMS",
        "SYSTEM",
        "GROUP",
        "HOLDINGS",
        "SALES",
        "MARKETING",
        "SERVICES",
        "SOLUTIONS",
        "GLOBAL",
        "PRODUCTS",
        "PC",
    }
)

_CANONICAL_BRAND_MAP: Dict[str, str] = {
    "DELL": "Dell",
    "LENOVO": "Lenovo",
    "HP": "HP",
    "HEWLETT PACKARD": "HP",
    "HEWLETTPACKARD": "HP",
    "ACER": "Acer",
    "APPLE": "Apple",
}

# Ordered brand detection prefix sets (refine against real fleet serials).
ACER_PREFIXES = frozenset(
    {
        "NX",
        "NH",
        "DT",
        "UM",
        "LU",
        "LX",
        "NT",
        "NP",
        "ET",
        "MM",
        "DQ",
        "DG",
        "UD",
        "UN",
        "EY",
        "LE",
        "LC",
        "LV",
        "NB",
        "NC",
    }
)

LENOVO_PREFIXES = frozenset(
    {
        "PF",
        "PG",
        "MP",
        "R9",
        "S1",
        "PC",
        "PW",
        "LR",
        "MJ",
        "PB",
        "GM",
        "YL",
        "L3",
        "PK",
        "PE",
        "R8",
        "YB",
        "YX",
    }
)

HP_PREFIXES_3 = frozenset(
    {
        "1N0",
        "1N1",
        "1N2",
        "1N3",
        "1N4",
        "1N5",
        "1N6",
        "1N7",
        "1N8",
        "1N9",
        "CND",
        "5CG",
        "MXL",
        "SGH",
        "TRF",
        "2UA",
        "8CG",
        "CNC",
        "CNU",
        "CZC",
        "5CD",
        "CNF",
        "CNB",
        "CN4",
        "2UB",
        "2CE",
        "3CR",
        "4CE",
        "4CH",
        "5CB",
        "5CH",
        "6CM",
        "6CQ",
        "7CH",
        "8CC",
        "8CE",
        "8CH",
        "8CN",
        "9CG",
        "9CH",
        "JPH",
        "JPB",
        "JPC",
        "INA",
        "MX2",
        "MX4",
        "MX6",
        "MX8",
        "MXQ",
        "BRJ",
        "CN0",
        "CN1",
        "CN2",
        "CN3",
        "CN5",
        "CN6",
        "CN7",
        "CN8",
        "CN9",
        "CNM",
        "CNN",
        "CNW",
        "CVR",
        "CZH",
        "CZU",
        "FCH",
        "G6H",
        "GQH",
        "HU2",
        "HUB",
        "L4Y",
        "SGB",
        "SGD",
        "SGJ",
        "SGX",
        "TGH",
        "TRY",
        "USM",
        "USE",
    }
)

# 2-char factory/series prefixes that on a 10-char serial belong to HP/Lenovo
# and therefore are excluded from Apple auto-detection to prevent misrouting.
_APPLE_EXCLUDED_10_PREFIXES = frozenset(
    {
        "1N",
        "CN",
        "CZ",
        "MX",
        "SG",
        "TR",
        "2U",
        "2C",
        "3C",
        "5C",
        "8C",
        "4C",
        "6C",
        "7C",
        "9C",
        "JP",
        "IN",
        "BR",
        "1S",
    }
) | LENOVO_PREFIXES

_DELL_RESERVED_WORDS = frozenset(
    {
        "UNKNOWN",
        "INVALID",
        "MISSING",
        "PENDING",
        "DEFAULT",
        "EXAMPLE",
        "SERIALS",
        "MONITOR",
        "DESKTOP",
        "PRINTER",
        "SCANNER",
    }
)


def normalize_brand(raw_brand: Optional[str]) -> Tuple[str, bool]:
    """Normalize a supplied brand string by stripping corporate/country suffixes.

    Returns (normalized_brand, is_supported):
    - Blank/placeholder -> ("", False)
    - "UNKNOWN" -> ("UNKNOWN", False)
    - Known brand -> (canonical name e.g. "Dell", True)
    - Unsupported non-empty brand -> (cleaned brand string, False)
    """
    if raw_brand is None:
        return "", False

    raw_clean = str(raw_brand).strip()
    if raw_clean.upper() in _MISSING_BRAND_TOKENS:
        return "", False

    # Replace punctuation with spaces, then tokenize and drop corporate/country suffixes.
    spaced = re.sub(r"[^A-Za-z0-9]+", " ", raw_clean).strip()
    if not spaced:
        return "", False

    tokens = spaced.upper().split()
    if tokens == [UNKNOWN_BRAND]:
        return UNKNOWN_BRAND, False

    core_tokens = [tok for tok in tokens if tok not in _CORPORATE_SUFFIXES]
    if not core_tokens:
        core_tokens = tokens

    joined = " ".join(core_tokens)
    if joined in _CANONICAL_BRAND_MAP:
        return _CANONICAL_BRAND_MAP[joined], True

    compact = "".join(core_tokens)
    if compact in _CANONICAL_BRAND_MAP:
        return _CANONICAL_BRAND_MAP[compact], True

    # Unsupported supplied brand: return cleaned uppercase/collapsed name as supplied.
    return joined, False


def _is_ascii_alnum(value: str) -> bool:
    return bool(value) and value.isascii() and value.isalnum()


_DEFAULT_CLASSIFIER: MultiVendorSerialClassifier = build_default_classifier(
    acer_prefixes=ACER_PREFIXES,
    lenovo_prefixes=LENOVO_PREFIXES,
    hp_prefixes_3=HP_PREFIXES_3,
    apple_excluded_10_prefixes=_APPLE_EXCLUDED_10_PREFIXES,
    dell_reserved_words=_DELL_RESERVED_WORDS,
)


def _is_plausible_apple(serial: str) -> bool:
    """Return True if serial passes Apple's trained structural gate."""
    score = _DEFAULT_CLASSIFIER.models["Apple"].score(serial)
    return score > float("-inf")


def retrain_brand_classifier(
    extra_samples_by_brand: Optional[Mapping[str, Iterable[str]]] = None,
) -> MultiVendorSerialClassifier:
    """Build a fresh classifier adding optional confirmed samples per vendor separately."""
    clf = build_default_classifier(
        acer_prefixes=ACER_PREFIXES,
        lenovo_prefixes=LENOVO_PREFIXES,
        hp_prefixes_3=HP_PREFIXES_3,
        apple_excluded_10_prefixes=_APPLE_EXCLUDED_10_PREFIXES,
        dell_reserved_words=_DELL_RESERVED_WORDS,
    )
    if extra_samples_by_brand:
        from core.serial_classifier import extract_serial_features

        for brand, samples in extra_samples_by_brand.items():
            model = clf.models.get(brand)
            if model is None:
                continue
            for raw in samples:
                s = (raw or "").strip().upper()
                if not s or not _is_ascii_alnum(s):
                    continue
                model.sample_count += 1
                for feat, weight in extract_serial_features(s).items():
                    model.feature_counts[feat] = model.feature_counts.get(feat, 0.0) + weight
                    model.total_weight += weight
            model.vocab_size = max(1, len(model.feature_counts))
    return clf


def detect_brand_with_scores(
    serial: str,
    classifier: Optional[MultiVendorSerialClassifier] = None,
) -> Tuple[str, Dict[str, float]]:
    """Detect brand using the separately-trained per-vendor models and return scores."""
    if not serial:
        return UNKNOWN_BRAND, {}

    s = serial.strip().upper()
    if not _is_ascii_alnum(s):
        return UNKNOWN_BRAND, {}

    clf = classifier or _DEFAULT_CLASSIFIER
    return clf.predict(s)


def detect_brand(serial: str) -> str:
    """Detect device brand from a normalized alphanumeric serial using per-vendor trained models.

    Each vendor (Dell, Lenovo, HP, Acer, Apple) is scored by its own separately
    trained feature model. Returns UNKNOWN rather than guessing on ambiguous inputs.
    """
    brand, _ = detect_brand_with_scores(serial)
    return brand
