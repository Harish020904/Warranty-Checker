"""Core non-UI modules for Bulk Warranty Checker."""

__version__ = "0.1.0"

from core.brand_detect import detect_brand, normalize_brand
from core.checkpoint import CheckpointManager
from core.config_loader import get_vendor_config, load_config, resolve_config_path
from core.csv_io import (
    expand_results_for_rows,
    get_unique_lookup_rows,
    load_devices_from_csv,
    validate_serial_format,
    write_results_csv,
)
from core.dates import normalize_date, parse_date
from core.logger import close_logger, get_app_dir, get_data_dir, get_logger
from core.models import (
    OUTPUT_COLUMNS,
    START_DATE_MISSING_MSG,
    STATUS_CAPTCHA_SKIPPED,
    STATUS_ERROR,
    STATUS_INVALID_SERIAL_FORMAT,
    STATUS_MANUAL_CHECK_NEEDED,
    STATUS_NOT_FOUND,
    STATUS_OK,
    STATUS_PRODUCT_ID_NOT_AVAILABLE,
    SUPPORTED_BRANDS,
    UNKNOWN_BRAND,
    VALID_STATUSES,
    CaptchaAction,
    DeviceRow,
    LookupResult,
)

__all__ = [
    "__version__",
    "CaptchaAction",
    "CheckpointManager",
    "DeviceRow",
    "LookupResult",
    "OUTPUT_COLUMNS",
    "START_DATE_MISSING_MSG",
    "STATUS_CAPTCHA_SKIPPED",
    "STATUS_ERROR",
    "STATUS_INVALID_SERIAL_FORMAT",
    "STATUS_MANUAL_CHECK_NEEDED",
    "STATUS_NOT_FOUND",
    "STATUS_OK",
    "STATUS_PRODUCT_ID_NOT_AVAILABLE",
    "SUPPORTED_BRANDS",
    "UNKNOWN_BRAND",
    "VALID_STATUSES",
    "close_logger",
    "detect_brand",
    "expand_results_for_rows",
    "get_app_dir",
    "get_data_dir",
    "get_logger",
    "get_unique_lookup_rows",
    "get_vendor_config",
    "load_config",
    "load_devices_from_csv",
    "normalize_brand",
    "normalize_date",
    "parse_date",
    "resolve_config_path",
    "validate_serial_format",
    "write_results_csv",
]
