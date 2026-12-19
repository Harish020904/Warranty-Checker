"""Application entry point for Bulk Warranty Checker."""

from __future__ import annotations

import os
from pathlib import Path
import sys
import tkinter as tk
from tkinter import messagebox

from core.logger import close_logger, get_data_dir, get_logger
from runner.runner import configure_playwright_browsers_path
from ui.app import run_app


LOAD_LIBRARY_SEARCH_DEFAULT_DIRS = 0x00001000


def _configure_safe_dll_directories() -> bool:
    """Restrict Windows DLL search order to safe default directories (BIN-06)."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        return bool(ctypes.windll.kernel32.SetDefaultDllDirectories(0x00001000))
    except Exception:
        return False


def _configure_win11_dpi_awareness() -> None:
    """Enable Per-Monitor V2 DPI scaling on Windows 11 before Tk initialization."""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
        if not ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            import ctypes

            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass


def _configure_frozen_playwright_env() -> None:
    """Point Playwright to bundled Chromium binaries next to the portable executable."""
    configure_playwright_browsers_path()


def main() -> int:
    _configure_safe_dll_directories()
    _configure_win11_dpi_awareness()
    _configure_frozen_playwright_env()
    initial_csv: Path | None = None
    if len(sys.argv) > 1 and sys.argv[1].strip():
        candidate = Path(sys.argv[1].strip())
        if candidate.exists():
            initial_csv = candidate
    try:
        run_app(initial_csv=initial_csv)
        return 0
    except Exception as exc:
        logger = get_logger(base_dir=get_data_dir())
        logger.exception("Fatal startup error")
        close_logger(logger)
        try:
            err_root = tk.Tk()
            err_root.withdraw()
            messagebox.showerror("Bulk Warranty Checker Error", str(exc))
            err_root.destroy()
        except Exception:
            pass
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
