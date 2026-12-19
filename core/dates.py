"""Date parsing and strict dd-mm-yyyy normalization helpers."""

from __future__ import annotations

from datetime import date, datetime
import re
from typing import Optional

OUTPUT_DATE_FORMAT = "%d-%m-%Y"

_EMPTY_DATE_TOKENS = frozenset(
    {
        "",
        "-",
        "--",
        "N/A",
        "NA",
        "NONE",
        "NULL",
        "UNKNOWN",
        "NOT AVAILABLE",
    }
)

_MIN_YEAR = 1990
_MAX_YEAR = 2100

_ISO_DATE_PREFIX_RE = re.compile(
    r"^(\d{4})[-/](\d{1,2})[-/](\d{1,2})(?:[T\s]\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|\s*(?:UTC|GMT)|[+-]\d{2}:?\d{2})?)?$",
    re.IGNORECASE,
)
_NUMERIC_DMY_MDY_RE = re.compile(r"^(\d{1,2})([./-])(\d{1,2})\2(\d{4})$")
_TEXT_FORMATS = (
    "%d %b %Y",
    "%d %B %Y",
    "%d-%b-%Y",
    "%d-%B-%Y",
    "%d/%b/%Y",
    "%d/%B/%Y",
    "%b %d, %Y",
    "%B %d, %Y",
    "%b %d %Y",
    "%B %d %Y",
    "%b-%d-%Y",
    "%B-%d-%Y",
    "%Y-%b-%d",
    "%Y %b %d",
)

_MDY_HINTS = frozenset({"MDY", "MM/DD/YYYY", "MM-DD-YYYY", "M/D/YYYY", "US"})
_DMY_HINTS = frozenset({"DMY", "DD/MM/YYYY", "DD-MM-YYYY", "D/M/YYYY", "IN", "EU", "UK"})


def _safe_date(year: int, month: int, day: int) -> Optional[date]:
    if not (_MIN_YEAR <= year <= _MAX_YEAR):
        return None
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _normalize_hint(date_hint: Optional[str]) -> Optional[str]:
    if not date_hint:
        return None
    token = date_hint.strip().upper()
    if token in _MDY_HINTS:
        return "MDY"
    if token in _DMY_HINTS:
        return "DMY"
    return None


def parse_date(value: Optional[str], date_hint: Optional[str] = None) -> Optional[date]:
    """Parse supported vendor date strings without guessing incomplete dates.

    Supported formats:
    - YYYY-MM-DD, YYYY/MM/DD, and ISO-8601 timestamps
    - DD-MM-YYYY, DD.MM.YYYY, DD/MM/YYYY
    - MM/DD/YYYY (and MM-DD-YYYY) when unambiguous (day > 12) or vendor-hinted
    - DD MMM YYYY, DD-MMM-YYYY, MMM DD, YYYY (and full month names)

    Returns None for blank, partial (e.g. 'March 2025'), or unparseable inputs.
    """
    if value is None:
        return None
    text = re.sub(r"\s+", " ", str(value).strip())
    if text.upper() in _EMPTY_DATE_TOKENS:
        return None

    iso_match = _ISO_DATE_PREFIX_RE.match(text)
    if iso_match:
        year, month, day = (int(part) for part in iso_match.groups())
        return _safe_date(year, month, day)

    num_match = _NUMERIC_DMY_MDY_RE.match(text)
    if num_match:
        first_str, sep, second_str, year_str = num_match.groups()
        first = int(first_str)
        second = int(second_str)
        year = int(year_str)
        hint = _normalize_hint(date_hint)

        if hint == "MDY":
            parsed = _safe_date(year, first, second)
            if parsed is not None:
                return parsed
            # Fall back only if first > 12 makes MDY impossible and DMY unambiguous.
            if first > 12 >= second:
                return _safe_date(year, second, first)
            return None

        if hint == "DMY":
            parsed = _safe_date(year, second, first)
            if parsed is not None:
                return parsed
            if second > 12 >= first:
                return _safe_date(year, first, second)
            return None

        # Without a hint: DD-MM-YYYY / DD/MM/YYYY is default, and MM/DD/YYYY is
        # accepted when unambiguous (second > 12 and first <= 12).
        if first <= 12 and second > 12:
            return _safe_date(year, first, second)
        return _safe_date(year, second, first)

    # Handle textual dates, including optional trailing timestamps after a space/comma
    cleaned_text = re.sub(r"\s*,\s*", ", ", text)
    for fmt in _TEXT_FORMATS:
        try:
            dt = datetime.strptime(cleaned_text, fmt)
            return _safe_date(dt.year, dt.month, dt.day)
        except ValueError:
            continue

    return None


def normalize_date(value: Optional[str], date_hint: Optional[str] = None) -> str:
    """Format a vendor date string strictly as dd-mm-yyyy, or '' if unparseable."""
    parsed = parse_date(value, date_hint=date_hint)
    if parsed is None:
        return ""
    return parsed.strftime(OUTPUT_DATE_FORMAT)
