"""UI-agnostic warranty lookup runner orchestrating CSV, checkpoints, delays, and adapters."""

from __future__ import annotations

from dataclasses import dataclass, field
import logging
import os
from pathlib import Path
import random
import sys
import threading
import time
from typing import Any, Callable, Dict, Iterable, List, Optional, Protocol, Union

from core.checkpoint import CheckpointManager
from core.config_loader import get_vendor_config
from core.logger import get_app_dir
from core.csv_io import (
    expand_results_for_rows,
    get_unique_lookup_rows,
    load_devices_from_csv,
    write_results_csv,
)
from core.models import (
    STATUS_CAPTCHA_SKIPPED,
    STATUS_ERROR,
    STATUS_INVALID_SERIAL_FORMAT,
    STATUS_MANUAL_CHECK_NEEDED,
    STATUS_NOT_FOUND,
    STATUS_OK,
    STATUS_PRODUCT_ID_NOT_AVAILABLE,
    DeviceRow,
    LookupResult,
)
from vendors import CaptchaHandler, get_adapter, has_adapter

ALL_STATUS_ORDER = (
    STATUS_OK,
    STATUS_PRODUCT_ID_NOT_AVAILABLE,
    STATUS_NOT_FOUND,
    STATUS_INVALID_SERIAL_FORMAT,
    STATUS_CAPTCHA_SKIPPED,
    STATUS_MANUAL_CHECK_NEEDED,
    STATUS_ERROR,
)


class BrowserSession(Protocol):
    """Minimal per-vendor browser page provider for WarrantyRunner."""

    def get_page(self, brand: str) -> Any:
        """Return a reusable Playwright-compatible Page for ``brand``."""

    def close(self) -> None:
        """Release browser and Playwright resources."""


def _normalize_browser_channel(channel: Optional[str]) -> Optional[str]:
    """Return None for Playwright's built-in Chromium, or explicit channel name."""
    cleaned = (channel or "").strip().lower()
    if cleaned in ("", "chromium", "none", "default"):
        return None
    return (channel or "").strip()


def configure_playwright_browsers_path() -> Optional[Path]:
    """Point PLAYWRIGHT_BROWSERS_PATH to a bundled ms-playwright directory when present."""
    existing = os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "").strip()
    if existing and existing != "0":
        existing_path = Path(existing)
        if existing_path.exists() and any(existing_path.glob("chromium-*")):
            return existing_path

    app_dir = get_app_dir()
    candidates = [
        app_dir / "ms-playwright",
        app_dir / "_internal" / "ms-playwright",
    ]
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "ms-playwright")

    for candidate in candidates:
        if candidate.exists() and any(candidate.glob("chromium-*")):
            os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(candidate)
            return candidate
    return None


class PlaywrightChromiumSession:
    """Manages one headed Playwright Chromium context with one reusable Page per vendor."""

    def __init__(
        self,
        channel: Optional[str] = "chromium",
        headless: bool = False,
        viewport: Optional[Dict[str, int]] = None,
        logger: Optional[logging.Logger] = None,
    ) -> None:
        self._channel = _normalize_browser_channel(channel)
        self._headless = bool(headless)
        self._viewport = viewport or {"width": 1366, "height": 850}
        self._logger = logger
        self._pw: Any = None
        self._browser: Any = None
        self._context: Any = None
        self._pages: Dict[str, Any] = {}

    def _ensure_context(self) -> None:
        if self._context is not None:
            return
        configure_playwright_browsers_path()
        from playwright.sync_api import sync_playwright

        self._pw = sync_playwright().start()
        launch_kwargs: Dict[str, Any] = {
            "headless": self._headless,
        }
        if self._channel:
            launch_kwargs["channel"] = self._channel
        if self._logger is not None:
            engine_label = self._channel or "chromium"
            self._logger.info(
                f"Launching Playwright browser (engine={engine_label!r}, headless={self._headless})"
            )
        self._browser = self._pw.chromium.launch(**launch_kwargs)
        self._context = self._browser.new_context(viewport=self._viewport)

    def get_page(self, brand: str) -> Any:
        self._ensure_context()
        page = self._pages.get(brand)
        if page is not None:
            try:
                if not page.is_closed():
                    return page
            except Exception:
                pass
        page = self._context.new_page()
        self._pages[brand] = page
        return page

    def close(self) -> None:
        self._pages.clear()
        if self._context is not None:
            try:
                self._context.close()
            except Exception:
                pass
            self._context = None
        if self._browser is not None:
            try:
                self._browser.close()
            except Exception:
                pass
            self._browser = None
        if self._pw is not None:
            try:
                self._pw.stop()
            except Exception:
                pass
        self._pw = None


# Backwards-compatible alias for any external callers importing PlaywrightEdgeSession.
PlaywrightEdgeSession = PlaywrightChromiumSession


class RunControl:
    """Thread-safe pause, resume, and stop coordination for a lookup run."""

    def __init__(self) -> None:
        self._stop_event = threading.Event()
        self._resume_event = threading.Event()
        self._resume_event.set()

    @property
    def is_stopped(self) -> bool:
        return self._stop_event.is_set()

    @property
    def is_paused(self) -> bool:
        return not self._resume_event.is_set() and not self._stop_event.is_set()

    def pause(self) -> None:
        if not self._stop_event.is_set():
            self._resume_event.clear()

    def resume(self) -> None:
        self._resume_event.set()

    def stop(self) -> None:
        self._stop_event.set()
        self._resume_event.set()

    def wait_if_paused(self, poll_sec: float = 0.2) -> bool:
        """Block while paused. Return False if stopped, True when active."""
        while not self._stop_event.is_set():
            if self._resume_event.wait(timeout=poll_sec):
                return not self._stop_event.is_set()
        return False

    def sleep_interruptible(self, seconds: float, poll_sec: float = 0.2) -> bool:
        """Sleep for ``seconds`` while honoring pause/stop. Return False if stopped."""
        remaining = max(0.0, float(seconds))
        while remaining > 0.0:
            if not self.wait_if_paused(poll_sec=poll_sec):
                return False
            step = min(remaining, poll_sec)
            if self._stop_event.wait(timeout=step):
                return False
            remaining -= step
        return not self._stop_event.is_set()


@dataclass
class RunProgressEvent:
    """Progress update emitted by WarrantyRunner for any UI subscriber."""

    kind: str
    message: str
    processed_unique: int
    total_unique: int
    lookup_key: str = ""
    result: Optional[LookupResult] = None
    counts: Dict[str, int] = field(default_factory=dict)
    results_snapshot: Optional[List[LookupResult]] = None


@dataclass
class RunSummary:
    """Final outcome summary returned by WarrantyRunner.run()."""

    input_csv: Path
    output_csv: Path
    total_rows: int
    unique_lookups: int
    resumed_count: int
    completed_count: int
    stopped_early: bool
    counts: Dict[str, int]
    results: List[LookupResult]


ProgressCallback = Callable[[RunProgressEvent], None]
SessionFactory = Callable[[Dict[str, Any], Optional[logging.Logger]], BrowserSession]


def build_default_output_path(
    input_csv: Union[str, Path],
    output_dir: Optional[Union[str, Path]] = None,
) -> Path:
    """Compute default output CSV path inside ``output_dir`` (or next to input CSV)."""
    src = Path(input_csv)
    target_dir = Path(output_dir) if output_dir else src.parent
    return target_dir / f"{src.stem}_warranty_results.csv"


def compute_status_counts(results: Iterable[LookupResult]) -> Dict[str, int]:
    """Return status counts across all output rows including total."""
    counts: Dict[str, int] = {"TOTAL": 0}
    for status in ALL_STATUS_ORDER:
        counts[status] = 0
    for item in results:
        counts["TOTAL"] += 1
        counts[item.status] = counts.get(item.status, 0) + 1
    return counts


class WarrantyRunner:
    """Executes bulk warranty lookups across registered vendor adapters."""

    def __init__(
        self,
        config: Dict[str, Any],
        checkpoint_manager: CheckpointManager,
        captcha_handler: Optional[CaptchaHandler] = None,
        logger: Optional[logging.Logger] = None,
        progress_callback: Optional[ProgressCallback] = None,
        session_factory: Optional[SessionFactory] = None,
        sleep_rng: Optional[Callable[[float, float], float]] = None,
    ) -> None:
        self.config = config
        self.checkpoint_manager = checkpoint_manager
        self.captcha_handler = captcha_handler
        self.logger = logger
        self.progress_callback = progress_callback
        self._session_factory = session_factory or self._default_session_factory
        self._sleep_rng = sleep_rng or random.uniform

    @staticmethod
    def _default_session_factory(
        config: Dict[str, Any],
        logger: Optional[logging.Logger],
    ) -> BrowserSession:
        browser_cfg = config.get("browser", {}) if isinstance(config.get("browser"), dict) else {}
        return PlaywrightChromiumSession(
            channel=str(browser_cfg.get("channel") or "chromium"),
            headless=bool(browser_cfg.get("headless", False)),
            logger=logger,
        )

    def _log_info(self, message: str) -> None:
        if self.logger is not None:
            self.logger.info(message)

    def _log_warning(self, message: str) -> None:
        if self.logger is not None:
            self.logger.warning(message)

    def _emit(self, event: RunProgressEvent) -> None:
        if self.progress_callback is not None:
            self.progress_callback(event)

    def preview_csv(
        self,
        input_csv: Union[str, Path],
        resume: bool = True,
    ) -> Dict[str, Any]:
        """Parse input CSV and report row counts and resumable checkpoint count."""
        src = Path(input_csv)
        devices = load_devices_from_csv(src)
        unique_rows = get_unique_lookup_rows(devices)
        saved: Dict[str, LookupResult] = {}
        if resume and unique_rows:
            saved = self.checkpoint_manager.get_results(
                src, exclude_statuses=(STATUS_ERROR,)
            )
        already_done = sum(1 for row in unique_rows if row.lookup_key in saved)
        return {
            "devices": devices,
            "unique_rows": unique_rows,
            "total_rows": len(devices),
            "unique_count": len(unique_rows),
            "already_done": already_done,
        }

    def run(
        self,
        input_csv: Union[str, Path],
        output_dir: Optional[Union[str, Path]] = None,
        output_csv: Optional[Union[str, Path]] = None,
        resume: bool = True,
        control: Optional[RunControl] = None,
    ) -> RunSummary:
        """Run or resume lookups for ``input_csv`` and write the output CSV."""
        src = Path(input_csv)
        out_path = (
            Path(output_csv)
            if output_csv is not None
            else build_default_output_path(src, output_dir=output_dir)
        )
        run_ctrl = control or RunControl()

        devices: List[DeviceRow] = load_devices_from_csv(src)
        unique_rows = get_unique_lookup_rows(devices)
        total_unique = len(unique_rows)

        lookup_map: Dict[str, LookupResult] = {}
        resumed_count = 0
        if resume and unique_rows:
            saved = self.checkpoint_manager.get_results(
                src, exclude_statuses=(STATUS_ERROR,)
            )
            for row in unique_rows:
                if row.lookup_key in saved:
                    lookup_map[row.lookup_key] = saved[row.lookup_key]
                    resumed_count += 1

        processed_unique = resumed_count
        initial_results = expand_results_for_rows(devices, lookup_map)
        self._log_info(
            f"Run started for {src} -> {out_path} "
            f"(rows={len(devices)}, unique={total_unique}, resumed={resumed_count})"
        )
        self._emit(
            RunProgressEvent(
                kind="loaded",
                message=(
                    f"Loaded {len(devices)} row(s), {total_unique} unique lookup(s), "
                    f"{resumed_count} resumed from checkpoint."
                ),
                processed_unique=processed_unique,
                total_unique=total_unique,
                counts=compute_status_counts(initial_results),
                results_snapshot=initial_results,
            )
        )

        pending_rows = [row for row in unique_rows if row.lookup_key not in lookup_map]
        consecutive_failures: Dict[str, int] = {}
        vendor_stopped: Dict[str, bool] = {}
        last_lookup_ts: Dict[str, float] = {}
        stopped_early = False

        session: Optional[BrowserSession] = None
        try:
            for row in pending_rows:
                if not run_ctrl.wait_if_paused():
                    stopped_early = True
                    break

                brand = row.brand
                serial = row.serial_number
                vendor_cfg = get_vendor_config(self.config, brand)

                if vendor_stopped.get(brand):
                    limit = int(vendor_cfg.get("consecutive_failure_limit", 4))
                    result = LookupResult(
                        serial_number=serial,
                        brand=brand,
                        status=STATUS_MANUAL_CHECK_NEEDED,
                        error=f"Stopped {brand} after {limit} consecutive failures",
                    )
                    lookup_map[row.lookup_key] = result
                    processed_unique += 1
                    snapshot = expand_results_for_rows(devices, lookup_map)
                    self._emit(
                        RunProgressEvent(
                            kind="row_done",
                            message=f"{brand} {serial}: {result.status} ({result.error})",
                            processed_unique=processed_unique,
                            total_unique=total_unique,
                            lookup_key=row.lookup_key,
                            result=result,
                            counts=compute_status_counts(snapshot),
                            results_snapshot=snapshot,
                        )
                    )
                    continue

                if not vendor_cfg.get("enabled", True):
                    result = LookupResult(
                        serial_number=serial,
                        brand=brand,
                        status=STATUS_MANUAL_CHECK_NEEDED,
                        error=f"Vendor {brand} is disabled in config",
                    )
                    lookup_map[row.lookup_key] = result
                    processed_unique += 1
                    snapshot = expand_results_for_rows(devices, lookup_map)
                    self._emit(
                        RunProgressEvent(
                            kind="row_done",
                            message=f"{brand} {serial}: {result.status} ({result.error})",
                            processed_unique=processed_unique,
                            total_unique=total_unique,
                            lookup_key=row.lookup_key,
                            result=result,
                            counts=compute_status_counts(snapshot),
                            results_snapshot=snapshot,
                        )
                    )
                    continue

                if not has_adapter(brand):
                    result = LookupResult(
                        serial_number=serial,
                        brand=brand,
                        status=STATUS_MANUAL_CHECK_NEEDED,
                        error=f"Vendor adapter not implemented yet for {brand}",
                    )
                    lookup_map[row.lookup_key] = result
                    processed_unique += 1
                    snapshot = expand_results_for_rows(devices, lookup_map)
                    self._emit(
                        RunProgressEvent(
                            kind="row_done",
                            message=f"{brand} {serial}: {result.status} ({result.error})",
                            processed_unique=processed_unique,
                            total_unique=total_unique,
                            lookup_key=row.lookup_key,
                            result=result,
                            counts=compute_status_counts(snapshot),
                            results_snapshot=snapshot,
                        )
                    )
                    continue

                if brand in last_lookup_ts:
                    min_delay = float(vendor_cfg.get("min_delay_sec", 3))
                    max_delay = float(vendor_cfg.get("max_delay_sec", 8))
                    desired_delay = max(0.0, float(self._sleep_rng(min_delay, max_delay)))
                    elapsed = time.monotonic() - last_lookup_ts[brand]
                    wait_sec = desired_delay - elapsed
                    if wait_sec > 0.0:
                        self._emit(
                            RunProgressEvent(
                                kind="delay",
                                message=f"{brand}: waiting {wait_sec:.1f}s before checking {serial}...",
                                processed_unique=processed_unique,
                                total_unique=total_unique,
                                lookup_key=row.lookup_key,
                                counts=compute_status_counts(
                                    expand_results_for_rows(devices, lookup_map)
                                ),
                            )
                        )
                        if not run_ctrl.sleep_interruptible(wait_sec):
                            stopped_early = True
                            break

                self._emit(
                    RunProgressEvent(
                        kind="row_start",
                        message=f"Checking {brand} serial {serial}...",
                        processed_unique=processed_unique,
                        total_unique=total_unique,
                        lookup_key=row.lookup_key,
                        counts=compute_status_counts(
                            expand_results_for_rows(devices, lookup_map)
                        ),
                    )
                )

                try:
                    if session is None:
                        session = self._session_factory(self.config, self.logger)
                    adapter = get_adapter(brand)
                    page = session.get_page(brand)
                    result = adapter.lookup(
                        serial,
                        page,
                        vendor_cfg,
                        captcha_handler=self.captcha_handler,
                        logger=self.logger,
                    )
                except Exception as exc:
                    err_text = str(exc) or exc.__class__.__name__
                    self._log_warning(f"{brand} {serial} lookup raised error: {err_text}")
                    result = LookupResult(
                        serial_number=serial,
                        brand=brand,
                        status=STATUS_ERROR,
                        error=err_text,
                    )

                last_lookup_ts[brand] = time.monotonic()
                lookup_map[row.lookup_key] = result
                processed_unique += 1

                # Save after every attempted serial so crashes/closes resume cleanly.
                # On resume, STATUS_ERROR rows are excluded so transient failures can retry.
                self.checkpoint_manager.save_result(src, result)
                self._log_info(
                    f"Result {brand} {serial}: status={result.status} "
                    f"start={result.warranty_start} end={result.warranty_end} error={result.error!r}"
                )

                if result.status == STATUS_ERROR:
                    consecutive_failures[brand] = consecutive_failures.get(brand, 0) + 1
                    limit = int(vendor_cfg.get("consecutive_failure_limit", 4))
                    if consecutive_failures[brand] >= limit:
                        vendor_stopped[brand] = True
                        warn_msg = (
                            f"{brand}: reached {limit} consecutive errors; stopping {brand} lookups "
                            "and marking remaining rows MANUAL CHECK NEEDED."
                        )
                        self._log_warning(warn_msg)
                        self._emit(
                            RunProgressEvent(
                                kind="vendor_stopped",
                                message=warn_msg,
                                processed_unique=processed_unique,
                                total_unique=total_unique,
                                lookup_key=row.lookup_key,
                                counts=compute_status_counts(
                                    expand_results_for_rows(devices, lookup_map)
                                ),
                            )
                        )
                else:
                    consecutive_failures[brand] = 0

                snapshot = expand_results_for_rows(devices, lookup_map)
                self._emit(
                    RunProgressEvent(
                        kind="row_done",
                        message=f"{brand} {serial}: {result.status}"
                        + (f" ({result.warranty_start or '-'} -> {result.warranty_end})" if result.status == STATUS_OK else (f" - {result.error}" if result.error else "")),
                        processed_unique=processed_unique,
                        total_unique=total_unique,
                        lookup_key=row.lookup_key,
                        result=result,
                        counts=compute_status_counts(snapshot),
                        results_snapshot=snapshot,
                    )
                )

            if run_ctrl.is_stopped:
                stopped_early = True

        finally:
            if session is not None:
                session.close()

            for row in unique_rows:
                if row.lookup_key not in lookup_map:
                    reason = (
                        f"Stopped {row.brand} after consecutive failures"
                        if vendor_stopped.get(row.brand)
                        else "Stopped before lookup completed"
                    )
                    lookup_map[row.lookup_key] = LookupResult(
                        serial_number=row.serial_number,
                        brand=row.brand,
                        status=STATUS_MANUAL_CHECK_NEEDED,
                        error=reason,
                    )

            final_results = expand_results_for_rows(devices, lookup_map)
            write_results_csv(out_path, final_results)
            final_counts = compute_status_counts(final_results)

        done_msg = (
            f"Run stopped early. Partial results saved to {out_path}."
            if stopped_early
            else f"Finished all {total_unique} unique lookup(s). Output saved to {out_path}."
        )
        self._log_info(done_msg)
        self._emit(
            RunProgressEvent(
                kind="stopped" if stopped_early else "finished",
                message=done_msg,
                processed_unique=processed_unique,
                total_unique=total_unique,
                counts=final_counts,
                results_snapshot=final_results,
            )
        )

        return RunSummary(
            input_csv=src,
            output_csv=out_path,
            total_rows=len(devices),
            unique_lookups=total_unique,
            resumed_count=resumed_count,
            completed_count=processed_unique,
            stopped_early=stopped_early,
            counts=final_counts,
            results=final_results,
        )
