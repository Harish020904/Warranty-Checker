"""Plain-text local file logging and frozen-exe path resolution."""

from __future__ import annotations

import logging
import os
from pathlib import Path
import sys
import tempfile
from typing import Optional

LOG_FILENAME = "warranty_checker.log"


def get_app_dir() -> Path:
    """Return directory next to the .exe when frozen, else current working directory."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path.cwd()


def _is_program_files_path(path: Path) -> bool:
    """Return True when ``path`` sits under Windows Program Files directories."""
    resolved = os.path.normcase(str(path.resolve()))
    for env_key in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
        pf = os.environ.get(env_key, "").strip()
        if pf:
            pf_norm = os.path.normcase(str(Path(pf).resolve()))
            if resolved == pf_norm or resolved.startswith(pf_norm + os.sep):
                return True
    return False


def _is_dir_writable(path: Path) -> bool:
    """Probe actual filesystem write access with a temporary file."""
    try:
        path.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=str(path), prefix=".wc_probe_")
        os.close(fd)
        Path(tmp_name).unlink(missing_ok=True)
        return True
    except OSError:
        return False


def get_data_dir() -> Path:
    """Return per-user LocalAppData dir when installed read-only / Program Files, else get_app_dir()."""
    override = os.environ.get("WARRANTY_CHECKER_DATA_DIR", "").strip()
    if override:
        return Path(override)

    app_dir = get_app_dir()
    if not _is_program_files_path(app_dir) and _is_dir_writable(app_dir):
        return app_dir

    local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
    base = Path(local_app_data) if local_app_data else (Path.home() / "AppData" / "Local")
    return base / "Bulk Warranty Checker"


def get_logger(
    name: str = "warranty_checker",
    log_path: Optional[Path] = None,
    base_dir: Optional[Path] = None,
    level: int = logging.INFO,
) -> logging.Logger:
    """Create or retrieve a plain-text file logger writing to warranty_checker.log."""
    target_path = Path(log_path) if log_path else (Path(base_dir) if base_dir else get_data_dir()) / LOG_FILENAME
    target_path.parent.mkdir(parents=True, exist_ok=True)

    logger = logging.getLogger(name)
    logger.setLevel(level)
    logger.propagate = False

    resolved_target = str(target_path.resolve())
    for handler in logger.handlers:
        if isinstance(handler, logging.FileHandler) and getattr(handler, "baseFilename", "") == resolved_target:
            return logger

    # Replace stale file handlers if logger name is reused with a different path.
    close_logger(logger)

    file_handler = logging.FileHandler(target_path, mode="a", encoding="utf-8")
    file_handler.setLevel(level)
    file_handler.setFormatter(
        logging.Formatter(
            fmt="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )
    logger.addHandler(file_handler)
    return logger


def close_logger(logger: logging.Logger) -> None:
    """Flush and close all handlers attached to a logger."""
    for handler in list(logger.handlers):
        try:
            handler.flush()
            handler.close()
        finally:
            logger.removeHandler(handler)
