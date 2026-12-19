"""Abstract VendorAdapter interface decoupled from GUI and web UI layers."""

from __future__ import annotations

from abc import ABC, abstractmethod
import logging
from typing import Any, Callable, Dict, Optional

from core.dates import normalize_date
from core.models import CaptchaAction, LookupResult

CaptchaHandler = Callable[[str, str, str], CaptchaAction]


class VendorAdapter(ABC):
    """Base contract for per-vendor public warranty lookup adapters."""

    brand: str = ""

    @abstractmethod
    def lookup(
        self,
        serial: str,
        page: Any,
        config: Dict[str, Any],
        captcha_handler: Optional[CaptchaHandler] = None,
        logger: Optional[logging.Logger] = None,
    ) -> LookupResult:
        """Look up warranty dates for one normalized serial via a Playwright page."""

    def build_result(
        self,
        serial: str,
        status: str,
        warranty_start: str = "",
        warranty_end: str = "",
        error: str = "",
        date_hint: Optional[str] = None,
    ) -> LookupResult:
        """Construct a validated LookupResult with dd-mm-yyyy date normalization."""
        norm_start = normalize_date(warranty_start, date_hint=date_hint) if warranty_start else ""
        norm_end = normalize_date(warranty_end, date_hint=date_hint) if warranty_end else ""
        return LookupResult(
            serial_number=serial,
            brand=self.brand,
            warranty_start=norm_start,
            warranty_end=norm_end,
            status=status,
            error=error,
        )

    def request_captcha_action(
        self,
        serial: str,
        captcha_handler: Optional[CaptchaHandler],
        message: str = "CAPTCHA detected. Please solve it in the browser, then click Continue.",
    ) -> CaptchaAction:
        """Ask the caller UI (desktop or web) whether to continue or skip this serial."""
        if captcha_handler is None:
            return CaptchaAction.SKIP
        action = captcha_handler(self.brand, serial, message)
        if isinstance(action, CaptchaAction):
            return action
        if isinstance(action, str):
            try:
                return CaptchaAction(action.strip().upper())
            except ValueError:
                return CaptchaAction.SKIP
        return CaptchaAction.SKIP

    @staticmethod
    def log_info(logger: Optional[logging.Logger], message: str) -> None:
        if logger is not None:
            logger.info(message)

    @staticmethod
    def log_warning(logger: Optional[logging.Logger], message: str) -> None:
        if logger is not None:
            logger.warning(message)

    @staticmethod
    def log_error(logger: Optional[logging.Logger], message: str) -> None:
        if logger is not None:
            logger.error(message)
