"""CSV input parsing, cleaning, validation, deduplication, and output writing."""

from __future__ import annotations

import csv
import io
from pathlib import Path
import re
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Tuple, Union

from core.brand_detect import detect_brand, normalize_brand
from core.models import (
    OUTPUT_COLUMNS,
    STATUS_INVALID_SERIAL_FORMAT,
    STATUS_MANUAL_CHECK_NEEDED,
    UNKNOWN_BRAND,
    DeviceRow,
    LookupResult,
)

_READ_ENCODINGS = ("utf-8-sig", "utf-8", "cp1252")
_ASCII_ALNUM_RE = re.compile(r"^[A-Z0-9]+$")
_MIN_SERIAL_LEN = 5
_MAX_SERIAL_LEN = 30
MAX_CSV_SIZE_BYTES = 50 * 1024 * 1024
_FORMULA_TRIGGERS = ("=", "+", "-", "@", "\t", "\r")
_SANITIZED_OUTPUT_COLUMNS = ("Brand", "Error")

_SERIAL_HEADERS = frozenset(
    {
        "serial number",
        "serialnumber",
        "serial no",
        "serial no.",
        "serial",
        "service tag",
        "servicetag",
        "sn",
        "s/n",
        "serials",
        "device serial",
        "device serial number",
    }
)

_BRAND_HEADERS = frozenset(
    {
        "brand",
        "vendor",
        "make",
        "manufacturer",
        "brand name",
    }
)

_PRODUCT_ID_HEADERS = frozenset(
    {
        "product id",
        "productid",
        "product number",
        "product no",
        "product no.",
        "part number",
        "pn",
    }
)


def _normalize_header(text: str) -> str:
    return re.sub(r"[\s_]+", " ", text.strip().lower())


def read_csv_text(
    csv_path: Union[str, Path],
    max_bytes: Optional[int] = None,
) -> str:
    """Read CSV text using utf-8-sig, utf-8, and cp1252 fallback within max_bytes."""
    path = Path(csv_path)
    limit = MAX_CSV_SIZE_BYTES if max_bytes is None else max_bytes
    size = path.stat().st_size
    if size > limit:
        raise ValueError(
            f"Input CSV file {path} exceeds maximum allowed size ({size} > {limit} bytes)"
        )
    raw = path.read_bytes()
    if len(raw) > limit:
        raise ValueError(
            f"Input CSV file {path} exceeds maximum allowed size ({len(raw)} > {limit} bytes)"
        )
    last_error: Optional[UnicodeDecodeError] = None
    for encoding in _READ_ENCODINGS:
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError as exc:
            last_error = exc
    raise UnicodeDecodeError(
        last_error.encoding if last_error else "utf-8",
        raw,
        last_error.start if last_error else 0,
        last_error.end if last_error else 1,
        f"Unable to decode {path} as utf-8-sig, utf-8, or cp1252",
    )


def _detect_columns(
    rows: List[List[str]],
) -> Tuple[bool, int, Optional[int], Optional[int]]:
    """Detect (has_header, serial_idx, brand_idx, product_id_idx) from non-empty rows."""
    first = rows[0]
    normalized = [_normalize_header(cell) for cell in first]

    serial_idx: Optional[int] = None
    brand_idx: Optional[int] = None
    product_id_idx: Optional[int] = None

    for idx, header in enumerate(normalized):
        if serial_idx is None and header in _SERIAL_HEADERS:
            serial_idx = idx
        elif brand_idx is None and header in _BRAND_HEADERS:
            brand_idx = idx
        elif product_id_idx is None and header in _PRODUCT_ID_HEADERS:
            product_id_idx = idx

    # Substring fallback for headers like "Asset Serial Number" or "Primary Service Tag".
    if serial_idx is None:
        for idx, header in enumerate(normalized):
            if "serial" in header or "service tag" in header:
                serial_idx = idx
                break

    if serial_idx is not None:
        return True, serial_idx, brand_idx, product_id_idx

    # Headerless CSV layouts:
    # 1) Single-column list of serials
    if len(first) == 1:
        return False, 0, None, None

    # 2) Index + Serial (+ optional Brand), e.g. "1,SN123" or "1,SN123,"
    if first[0].strip().isdigit() and len(first) >= 2:
        inferred_brand_idx = 2 if len(first) >= 3 else None
        return False, 1, inferred_brand_idx, None

    # 3) Serial + Brand without header, e.g. "ABC1234,Dell"
    if len(first) >= 2:
        _, second_is_brand = normalize_brand(first[1])
        if second_is_brand:
            return False, 0, 1, None

    raise ValueError(
        "Could not detect 'Serial Number' column in CSV header. "
        f"Found columns: {first!r}"
    )


def validate_serial_format(serial: str) -> Tuple[bool, str]:
    """Validate normalized serial string to reject internal asset tags and malformed tokens."""
    if not serial:
        return False, "Empty serial number"
    if "/" in serial or "\\" in serial:
        return False, "Contains '/' or '\\' (internal asset tag or malformed serial)"
    if any(ch.isspace() for ch in serial):
        return False, "Contains whitespace inside serial number"
    if "-" in serial:
        return False, "Contains '-' (internal asset tag or invalid serial format)"
    if not _ASCII_ALNUM_RE.match(serial):
        return False, "Contains invalid non-alphanumeric characters"
    if len(serial) < _MIN_SERIAL_LEN or len(serial) > _MAX_SERIAL_LEN:
        return (
            False,
            f"Implausible serial length ({len(serial)} chars; expected {_MIN_SERIAL_LEN}-{_MAX_SERIAL_LEN})",
        )
    return True, ""


def _resolve_brand_and_status(
    serial: str,
    raw_brand: str,
    is_valid_serial: bool,
    invalid_reason: str,
) -> Tuple[str, str, str, str]:
    """Return (brand, brand_source, precheck_status, precheck_error)."""
    norm_brand, is_supported = normalize_brand(raw_brand)

    if not is_valid_serial:
        resolved_brand = norm_brand if norm_brand else UNKNOWN_BRAND
        brand_source = "supplied" if norm_brand else "invalid"
        return resolved_brand, brand_source, STATUS_INVALID_SERIAL_FORMAT, invalid_reason

    if norm_brand:
        if norm_brand == UNKNOWN_BRAND:
            return (
                UNKNOWN_BRAND,
                "supplied",
                STATUS_MANUAL_CHECK_NEEDED,
                "Brand marked as UNKNOWN in input CSV",
            )
        if is_supported:
            return norm_brand, "supplied", "", ""
        return (
            norm_brand,
            "unsupported",
            STATUS_MANUAL_CHECK_NEEDED,
            f"Unsupported brand: {norm_brand}",
        )

    detected = detect_brand(serial)
    if detected == UNKNOWN_BRAND:
        return (
            UNKNOWN_BRAND,
            "unknown",
            STATUS_MANUAL_CHECK_NEEDED,
            "Could not confidently detect brand from serial format",
        )
    return detected, "detected", "", ""


def load_devices_from_csv(
    csv_path: Union[str, Path],
    max_bytes: Optional[int] = None,
) -> List[DeviceRow]:
    """Read, clean, split, validate, and brand-detect devices from an input CSV."""
    text = read_csv_text(csv_path, max_bytes=max_bytes)
    reader = csv.reader(io.StringIO(text))
    non_empty_rows = [
        row for row in reader if any(cell.strip() for cell in row)
    ]
    if not non_empty_rows:
        return []

    has_header, serial_idx, brand_idx, product_id_idx = _detect_columns(non_empty_rows)
    data_rows = non_empty_rows[1:] if has_header else non_empty_rows

    devices: List[DeviceRow] = []
    for row_offset, row in enumerate(data_rows, start=2 if has_header else 1):
        if serial_idx >= len(row):
            continue
        raw_serial_cell = row[serial_idx]
        if not raw_serial_cell or not raw_serial_cell.strip():
            continue

        raw_brand = row[brand_idx].strip() if (brand_idx is not None and brand_idx < len(row)) else ""
        product_id = (
            row[product_id_idx].strip().upper()
            if (product_id_idx is not None and product_id_idx < len(row))
            else ""
        )

        # Split comma-separated cells into individual serial tokens.
        parts = [part.strip() for part in raw_serial_cell.split(",")]
        split_tokens = [part for part in parts if part]
        for split_idx, token in enumerate(split_tokens):
            normalized_serial = token.upper()
            is_valid, invalid_reason = validate_serial_format(normalized_serial)
            brand, brand_source, pre_status, pre_error = _resolve_brand_and_status(
                serial=normalized_serial,
                raw_brand=raw_brand,
                is_valid_serial=is_valid,
                invalid_reason=invalid_reason,
            )
            devices.append(
                DeviceRow(
                    serial_number=normalized_serial,
                    brand=brand,
                    raw_serial=token,
                    brand_source=brand_source,
                    source_row_index=row_offset,
                    split_index=split_idx,
                    product_id=product_id,
                    precheck_status=pre_status,
                    precheck_error=pre_error,
                )
            )

    return devices


def get_unique_lookup_rows(rows: Sequence[DeviceRow]) -> List[DeviceRow]:
    """Return one DeviceRow per unique (Brand, Serial Number) needing vendor lookup."""
    seen: Dict[str, DeviceRow] = {}
    unique_rows: List[DeviceRow] = []
    for row in rows:
        if not row.needs_lookup:
            continue
        key = row.lookup_key
        if key not in seen:
            seen[key] = row
            unique_rows.append(row)
    return unique_rows


def expand_results_for_rows(
    rows: Sequence[DeviceRow],
    lookup_results: Mapping[str, LookupResult],
) -> List[LookupResult]:
    """Map deduplicated vendor lookup results back to every input row in order."""
    expanded: List[LookupResult] = []
    for row in rows:
        if not row.needs_lookup:
            expanded.append(row.to_precheck_result())
            continue

        matched = lookup_results.get(row.lookup_key) or lookup_results.get(row.serial_number)
        if matched is not None:
            expanded.append(
                LookupResult(
                    serial_number=row.serial_number,
                    brand=matched.brand or row.brand,
                    warranty_start=matched.warranty_start,
                    warranty_end=matched.warranty_end,
                    status=matched.status,
                    error=matched.error,
                )
            )
        else:
            expanded.append(
                LookupResult(
                    serial_number=row.serial_number,
                    brand=row.brand,
                    status=STATUS_MANUAL_CHECK_NEEDED,
                    error="No vendor lookup result available",
                )
            )
    return expanded


def _sanitize_csv_cell(value: str) -> str:
    """Neutralize spreadsheet formula injection by prefixing leading trigger characters with '."""
    if not value:
        return value
    if value.startswith(_FORMULA_TRIGGERS) or value.lstrip(" ").startswith(_FORMULA_TRIGGERS):
        return f"'{value}"
    return value


def write_results_csv(
    output_path: Union[str, Path],
    results: Iterable[LookupResult],
) -> Path:
    """Write LookupResult items to a UTF-8 with BOM CSV with the exact 6 columns."""
    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)

    with target.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(OUTPUT_COLUMNS))
        writer.writeheader()
        for item in results:
            row = item.to_csv_row()
            for col in _SANITIZED_OUTPUT_COLUMNS:
                if col in row and isinstance(row[col], str):
                    row[col] = _sanitize_csv_cell(row[col])
            writer.writerow(row)

    return target
