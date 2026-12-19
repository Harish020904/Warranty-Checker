"""UI-agnostic batch lookup orchestration package.

Can be driven by the Tkinter desktop GUI (`ui/`), a CLI script, or a future
localhost web UI without any GUI toolkit dependencies.
"""

from runner.runner import (
    PlaywrightChromiumSession,
    PlaywrightEdgeSession,
    RunControl,
    RunProgressEvent,
    RunSummary,
    WarrantyRunner,
    build_default_output_path,
    compute_status_counts,
    configure_playwright_browsers_path,
)

__all__ = [
    "PlaywrightChromiumSession",
    "PlaywrightEdgeSession",
    "RunControl",
    "RunProgressEvent",
    "RunSummary",
    "WarrantyRunner",
    "build_default_output_path",
    "compute_status_counts",
    "configure_playwright_browsers_path",
]
