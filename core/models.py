"""Core data models, status constants, and output schema definitions."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Dict

from core.dates import normalize_date

SUPPORTED_BRANDS = ("Dell", "Lenovo", "HP", "Acer", "Apple")
UNKNOWN_BRAND = "UNKNOWN"

STATUS_OK = "OK"
STATUS_PRODUCT_ID_NOT_AVAILABLE = "PRODUCT ID NOT AVAILABLE"
STATUS_NOT_FOUND = "NOT FOUND"
STATUS_INVALID_SERIAL_FORMAT = "INVALID SERIAL FORMAT"
STATUS_CAPTCHA_SKIPPED = "CAPTCHA SKIPPED"
STATUS_MANUAL_CHECK_NEEDED = "MANUAL CHECK NEEDED"
STATUS_ERROR = "ERROR"

VALID_STATUSES = frozenset(
    {
        STATUS_OK,
        STATUS_PRODUCT_ID_NOT_AVAILABLE,
        STATUS_NOT_FOUND,
        STATUS_INVALID_SERIAL_FORMAT,
        STATUS_CAPTCHA_SKIPPED,
        STATUS_MANUAL_CHECK_NEEDED,
        STATUS_ERROR,
    }
)

OUTPUT_COLUMNS = (
    "Serial Number",
    "Brand",
    "Warranty Start",
    "Warranty End",
    "Status",
    "Error",
)

START_DATE_MISSING_MSG = "start date not shown by vendor"


class CaptchaAction(str, Enum):
    """User choice when a vendor page presents a CAPTCHA or bot challenge."""

    CONTINUE = "CONTINUE"
    SKIP = "SKIP"


@dataclass
class DeviceRow:
    """Represents one normalized device row parsed from the input CSV."""

    serial_number: str
    brand: str = UNKNOWN_BRAND
    raw_serial: str = ""
    brand_source: str = ""
    source_row_index: int = 0
    split_index: int = 0
    product_id: str = ""
    precheck_status: str = ""
    precheck_error: str = ""

    def __post_init__(self) -> None:
        self.serial_number = self.serial_number.strip().upper()
        if not self.raw_serial:
            self.raw_serial = self.serial_number
        self.brand = self.brand.strip() if self.brand else UNKNOWN_BRAND
        if self.precheck_status and self.precheck_status not in VALID_STATUSES:
            raise ValueError(f"Invalid precheck status: {self.precheck_status!r}")

    @property
    def needs_lookup(self) -> bool:
        """Return True if this row requires an online vendor lookup."""
        return not self.precheck_status and self.brand in SUPPORTED_BRANDS

    @property
    def lookup_key(self) -> str:
        """Return deduplication key for vendor lookups and checkpoints."""
        return f"{self.brand}::{self.serial_number}"

    def to_precheck_result(self) -> "LookupResult":
        """Build a LookupResult for rows already resolved during CSV validation."""
        status = self.precheck_status or STATUS_MANUAL_CHECK_NEEDED
        error = self.precheck_error or "Manual verification required"
        return LookupResult(
            serial_number=self.serial_number,
            brand=self.brand,
            warranty_start="",
            warranty_end="",
            status=status,
            error=error,
        )


@dataclass
class LookupResult:
    """Normalized warranty lookup outcome for one serial number."""

    serial_number: str
    brand: str
    warranty_start: str = ""
    warranty_end: str = ""
    status: str = STATUS_ERROR
    error: str = ""

    def __post_init__(self) -> None:
        self.serial_number = (self.serial_number or "").strip().upper()
        self.brand = (self.brand or "").strip() or UNKNOWN_BRAND
        self.status = (self.status or "").strip()
        self.error = (self.error or "").strip()

        if self.status not in VALID_STATUSES:
            raise ValueError(
                f"Invalid status {self.status!r}. Expected one of: {sorted(VALID_STATUSES)}"
            )

        if self.status == STATUS_OK:
            self.warranty_start = normalize_date(self.warranty_start)
            self.warranty_end = normalize_date(self.warranty_end)
            if self.warranty_end and not self.warranty_start:
                self.error = START_DATE_MISSING_MSG
        else:
            self.warranty_start = ""
            self.warranty_end = ""
            if not self.error:
                self.error = self.status.lower().capitalize()

    def to_csv_row(self) -> Dict[str, str]:
        """Return a dict keyed strictly by OUTPUT_COLUMNS."""
        return {
            "Serial Number": self.serial_number,
            "Brand": self.brand,
            "Warranty Start": self.warranty_start,
            "Warranty End": self.warranty_end,
            "Status": self.status,
            "Error": self.error,
        }

    def to_dict(self) -> Dict[str, str]:
        """Serialize for JSON checkpoint storage."""
        return {
            "serial_number": self.serial_number,
            "brand": self.brand,
            "warranty_start": self.warranty_start,
            "warranty_end": self.warranty_end,
            "status": self.status,
            "error": self.error,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, str]) -> "LookupResult":
        """Deserialize from JSON checkpoint storage."""
        return cls(
            serial_number=str(data.get("serial_number", "")),
            brand=str(data.get("brand", UNKNOWN_BRAND)),
            warranty_start=str(data.get("warranty_start", "")),
            warranty_end=str(data.get("warranty_end", "")),
            status=str(data.get("status", STATUS_ERROR)),
            error=str(data.get("error", "")),
        )
