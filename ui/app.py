"""Tkinter desktop UI for Bulk Warranty Checker.

Keeps all lookup, CSV, checkpoint, and browser logic inside `core/`, `vendors/`,
and `runner/` so another UI (e.g. a localhost web app) can reuse them directly.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
import queue
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Any, Dict, List, Optional

from core.checkpoint import CheckpointManager
from core.config_loader import load_config, resolve_config_path
from core.logger import close_logger, get_app_dir, get_data_dir, get_logger
from core.models import (
    LookupResult,
    STATUS_CAPTCHA_SKIPPED,
    STATUS_ERROR,
    STATUS_INVALID_SERIAL_FORMAT,
    STATUS_MANUAL_CHECK_NEEDED,
    STATUS_NOT_FOUND,
    STATUS_OK,
    STATUS_PRODUCT_ID_NOT_AVAILABLE,
)
from runner.runner import (
    RunControl,
    RunProgressEvent,
    RunSummary,
    WarrantyRunner,
    build_default_output_path,
    compute_status_counts,
)
from vendors.base import CaptchaAction


class _CaptchaModal(tk.Toplevel):
    """Modal prompt shown when a vendor page pauses for user CAPTCHA solving."""

    def __init__(
        self,
        parent: tk.Tk,
        brand: str,
        serial: str,
        message: str,
        on_choice: Any,
    ) -> None:
        super().__init__(parent)
        self._on_choice = on_choice
        self._chosen = False

        self.title(f"CAPTCHA Required — {brand} ({serial})")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()
        try:
            self.attributes("-topmost", True)
        except tk.TclError:
            pass

        frame = ttk.Frame(self, padding=16)
        frame.pack(fill="both", expand=True)

        header = ttk.Label(
            frame,
            text=f"Verification / CAPTCHA Required ({brand} — {serial})",
            font=("Segoe UI", 11, "bold"),
        )
        header.pack(anchor="w", pady=(0, 8))

        body_text = (
            f"{message}\n\n"
            "1. Switch to the Chromium browser window and solve the CAPTCHA.\n"
            "2. Once the page finishes or is ready, click 'Continue' below.\n"
            "   Or click 'Skip this serial' to mark it CAPTCHA SKIPPED and move on."
        )
        lbl = ttk.Label(frame, text=body_text, wraplength=460, justify="left")
        lbl.pack(anchor="w", pady=(0, 14))

        btn_row = ttk.Frame(frame)
        btn_row.pack(fill="x", anchor="e")

        skip_btn = ttk.Button(
            btn_row,
            text="Skip this serial",
            command=lambda: self._choose(CaptchaAction.SKIP),
        )
        skip_btn.pack(side="right", padx=(8, 0))

        cont_btn = ttk.Button(
            btn_row,
            text="Continue",
            command=lambda: self._choose(CaptchaAction.CONTINUE),
        )
        cont_btn.pack(side="right")
        cont_btn.focus_set()

        self.bind("<Return>", lambda _e: self._choose(CaptchaAction.CONTINUE))
        self.bind("<Escape>", lambda _e: self._choose(CaptchaAction.SKIP))
        self.protocol("WM_DELETE_WINDOW", lambda: self._choose(CaptchaAction.SKIP))
        self.update_idletasks()

        # Center over parent window if visible.
        px = parent.winfo_rootx() + max(0, (parent.winfo_width() - self.winfo_width()) // 2)
        py = parent.winfo_rooty() + max(0, (parent.winfo_height() - self.winfo_height()) // 2)
        self.geometry(f"+{px}+{py}")

    def _choose(self, action: CaptchaAction) -> None:
        if self._chosen:
            return
        self._chosen = True
        try:
            self.grab_release()
        except tk.TclError:
            pass
        self.destroy()
        self._on_choice(action)


class WarrantyCheckerApp:
    """Tkinter desktop window driving WarrantyRunner on a worker thread."""

    _COUNTER_SPECS = (
        ("TOTAL", "Total Rows"),
        (STATUS_OK, "OK"),
        (STATUS_PRODUCT_ID_NOT_AVAILABLE, "Product ID Needed"),
        (STATUS_NOT_FOUND, "Not Found"),
        (STATUS_INVALID_SERIAL_FORMAT, "Invalid Format"),
        (STATUS_CAPTCHA_SKIPPED, "CAPTCHA Skipped"),
        (STATUS_MANUAL_CHECK_NEEDED, "Manual Check"),
        (STATUS_ERROR, "Error"),
    )

    def __init__(
        self,
        root: tk.Tk,
        config: Dict[str, Any],
        checkpoint_manager: CheckpointManager,
        logger: Optional[logging.Logger] = None,
        initial_csv: Optional[Path] = None,
    ) -> None:
        self.root = root
        self.config = config
        self.checkpoint_manager = checkpoint_manager
        self.logger = logger

        self.root.title("Bulk Warranty Checker")
        self.root.geometry("1040x680")
        self.root.minsize(860, 560)
        self._apply_window_icon()
        self._apply_win11_window_style()

        self._ui_queue: "queue.Queue[tuple[str, Any]]" = queue.Queue()
        self._worker_thread: Optional[threading.Thread] = None
        self._run_control: Optional[RunControl] = None
        self._active_captcha: Optional[tuple[threading.Event, Dict[str, CaptchaAction], Optional[_CaptchaModal]]] = None
        self._closing_after_stop = False
        self._last_output_csv: Optional[Path] = None

        self.csv_var = tk.StringVar()
        self.out_dir_var = tk.StringVar()
        self.resume_var = tk.BooleanVar(value=True)
        self.progress_label_var = tk.StringVar(value="Select an input CSV to begin.")
        self.status_bar_var = tk.StringVar(
            value=f"Config: {resolve_config_path()} | Log: {get_data_dir() / 'warranty_checker.log'}"
        )
        self.counter_vars: Dict[str, tk.StringVar] = {
            key: tk.StringVar(value="0") for key, _ in self._COUNTER_SPECS
        }

        self._build_ui()
        self.root.bind("<Alt-s>", lambda _e: self._start_run())
        self.root.bind("<Alt-S>", lambda _e: self._start_run())
        if initial_csv is not None and Path(initial_csv).exists():
            init_path = Path(initial_csv).resolve()
            self.csv_var.set(str(init_path))
            self.out_dir_var.set(str(init_path.parent))
            self.open_out_btn.configure(state="normal")
            self._refresh_preview()
            self.start_btn.focus_set()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(100, self._poll_queue)

    def _apply_window_icon(self) -> None:
        candidates = [
            get_app_dir() / "assets" / "WarrantyChecker.ico",
            Path(__file__).resolve().parent.parent / "assets" / "WarrantyChecker.ico",
        ]
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.insert(1, Path(meipass) / "assets" / "WarrantyChecker.ico")
        for ico in candidates:
            if ico.exists():
                try:
                    self.root.iconbitmap(default=str(ico))
                except tk.TclError:
                    pass
                break

    def _apply_win11_window_style(self) -> None:
        """Apply Windows 11 DWM rounded corner preference and native theme when available."""
        try:
            style = ttk.Style(self.root)
            if "vista" in style.theme_names():
                style.theme_use("vista")
        except tk.TclError:
            pass

        if sys.platform != "win32":
            return
        try:
            import ctypes

            win_ver = sys.getwindowsversion()
            if getattr(win_ver, "build", 0) < 22000:
                if self.logger is not None:
                    self.logger.warning(
                        "Detected Windows build %s (< 22000); application targets Windows 11.",
                        getattr(win_ver, "build", "unknown"),
                    )
                return

            self.root.update_idletasks()
            hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id())
            if hwnd:
                # DWMWA_WINDOW_CORNER_PREFERENCE = 33, DWMWCP_ROUND = 2
                pref = ctypes.c_int(2)
                ctypes.windll.dwmapi.DwmSetWindowAttribute(
                    ctypes.c_void_p(hwnd),
                    33,
                    ctypes.byref(pref),
                    ctypes.sizeof(pref),
                )
        except Exception:
            pass

    def _build_ui(self) -> None:
        outer = ttk.Frame(self.root, padding=12)
        outer.pack(fill="both", expand=True)

        # File & Output selection
        files_frame = ttk.LabelFrame(outer, text="Input & Output", padding=10)
        files_frame.pack(fill="x", pady=(0, 8))
        files_frame.columnconfigure(1, weight=1)

        ttk.Label(files_frame, text="Input CSV:").grid(row=0, column=0, sticky="w", padx=(0, 8), pady=3)
        self.csv_entry = ttk.Entry(files_frame, textvariable=self.csv_var)
        self.csv_entry.grid(row=0, column=1, sticky="ew", pady=3)
        self.csv_browse_btn = ttk.Button(files_frame, text="Browse CSV...", command=self._browse_csv)
        self.csv_browse_btn.grid(row=0, column=2, padx=(8, 0), pady=3)

        ttk.Label(files_frame, text="Output Folder:").grid(row=1, column=0, sticky="w", padx=(0, 8), pady=3)
        self.out_entry = ttk.Entry(files_frame, textvariable=self.out_dir_var)
        self.out_entry.grid(row=1, column=1, sticky="ew", pady=3)
        self.out_browse_btn = ttk.Button(files_frame, text="Browse Folder...", command=self._browse_out_dir)
        self.out_browse_btn.grid(row=1, column=2, padx=(8, 0), pady=3)

        opts_row = ttk.Frame(files_frame)
        opts_row.grid(row=2, column=0, columnspan=3, sticky="ew", pady=(6, 0))
        self.resume_chk = ttk.Checkbutton(
            opts_row,
            text="Resume from checkpoint (skip already completed serials for this CSV)",
            variable=self.resume_var,
            command=self._refresh_preview,
        )
        self.resume_chk.pack(side="left")

        self.clear_ckpt_btn = ttk.Button(
            opts_row,
            text="Clear Saved Checkpoint",
            command=self._clear_checkpoint_for_csv,
        )
        self.clear_ckpt_btn.pack(side="right")

        # Controls + Progress
        ctrl_frame = ttk.Frame(outer)
        ctrl_frame.pack(fill="x", pady=(0, 8))

        self.start_btn = ttk.Button(ctrl_frame, text="Start Lookup", command=self._start_run)
        self.start_btn.pack(side="left", padx=(0, 6))

        self.pause_btn = ttk.Button(ctrl_frame, text="Pause", command=self._toggle_pause, state="disabled")
        self.pause_btn.pack(side="left", padx=(0, 6))

        self.stop_btn = ttk.Button(ctrl_frame, text="Stop", command=self._stop_run, state="disabled")
        self.stop_btn.pack(side="left", padx=(0, 12))

        self.open_out_btn = ttk.Button(
            ctrl_frame,
            text="Open Output Folder",
            command=self._open_output_folder,
            state="disabled",
        )
        self.open_out_btn.pack(side="right")

        self.progressbar = ttk.Progressbar(ctrl_frame, mode="determinate", maximum=100)
        self.progressbar.pack(side="left", fill="x", expand=True, padx=(0, 12))

        # Counters strip
        counts_frame = ttk.LabelFrame(outer, text="Live Summary", padding=8)
        counts_frame.pack(fill="x", pady=(0, 8))
        for idx, (key, title) in enumerate(self._COUNTER_SPECS):
            counts_frame.columnconfigure(idx, weight=1)
            cell = ttk.Frame(counts_frame, padding=(4, 2))
            cell.grid(row=0, column=idx, sticky="ew")
            ttk.Label(cell, text=title, font=("Segoe UI", 8)).pack()
            ttk.Label(cell, textvariable=self.counter_vars[key], font=("Segoe UI", 12, "bold")).pack()

        # Progress label
        ttk.Label(outer, textvariable=self.progress_label_var, font=("Segoe UI", 9, "bold")).pack(
            anchor="w", pady=(0, 4)
        )

        # Per-row table
        table_frame = ttk.Frame(outer)
        table_frame.pack(fill="both", expand=True, pady=(0, 6))

        columns = ("row_num", "serial", "brand", "start", "end", "status", "error")
        self.tree = ttk.Treeview(table_frame, columns=columns, show="headings", selectmode="browse")
        self.tree.heading("row_num", text="#")
        self.tree.heading("serial", text="Serial Number")
        self.tree.heading("brand", text="Brand")
        self.tree.heading("start", text="Warranty Start")
        self.tree.heading("end", text="Warranty End")
        self.tree.heading("status", text="Status")
        self.tree.heading("error", text="Error")

        self.tree.column("row_num", width=44, anchor="center", stretch=False)
        self.tree.column("serial", width=155, anchor="w")
        self.tree.column("brand", width=90, anchor="center", stretch=False)
        self.tree.column("start", width=105, anchor="center", stretch=False)
        self.tree.column("end", width=105, anchor="center", stretch=False)
        self.tree.column("status", width=190, anchor="w")
        self.tree.column("error", width=290, anchor="w")

        yscroll = ttk.Scrollbar(table_frame, orient="vertical", command=self.tree.yview)
        xscroll = ttk.Scrollbar(table_frame, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=yscroll.set, xscrollcommand=xscroll.set)

        self.tree.grid(row=0, column=0, sticky="nsew")
        yscroll.grid(row=0, column=1, sticky="ns")
        xscroll.grid(row=1, column=0, sticky="ew")
        table_frame.rowconfigure(0, weight=1)
        table_frame.columnconfigure(0, weight=1)

        self.tree.tag_configure("OK", foreground="#146c2e")
        self.tree.tag_configure("WARN", foreground="#995700")
        self.tree.tag_configure("FAIL", foreground="#a51d24")
        self.tree.tag_configure("PENDING", foreground="#444444")

        # Bottom bar
        ttk.Label(outer, textvariable=self.status_bar_var, font=("Segoe UI", 8), foreground="#555555").pack(
            anchor="w"
        )

    def _is_running(self) -> bool:
        return self._worker_thread is not None and self._worker_thread.is_alive()

    def _set_controls_state(self, running: bool) -> None:
        self.start_btn.configure(state="disabled" if running else "normal")
        self.csv_browse_btn.configure(state="disabled" if running else "normal")
        self.out_browse_btn.configure(state="disabled" if running else "normal")
        self.clear_ckpt_btn.configure(state="disabled" if running else "normal")
        self.resume_chk.configure(state="disabled" if running else "normal")
        self.csv_entry.configure(state="disabled" if running else "normal")
        self.out_entry.configure(state="disabled" if running else "normal")

        self.pause_btn.configure(state="normal" if running else "disabled", text="Pause")
        self.stop_btn.configure(state="normal" if running else "disabled")

    def _browse_csv(self) -> None:
        initial = str(get_app_dir())
        path_str = filedialog.askopenfilename(
            title="Select Device Serial Numbers CSV",
            initialdir=initial,
            filetypes=[("CSV files", "*.csv"), ("All files", "*.*")],
        )
        if not path_str:
            return
        csv_path = Path(path_str)
        self.csv_var.set(str(csv_path))
        if not self.out_dir_var.get().strip():
            self.out_dir_var.set(str(csv_path.parent))
        self.open_out_btn.configure(state="normal")
        self._refresh_preview()

    def _browse_out_dir(self) -> None:
        current = self.out_dir_var.get().strip() or str(get_app_dir())
        chosen = filedialog.askdirectory(title="Select Output Folder", initialdir=current)
        if chosen:
            self.out_dir_var.set(chosen)
            self.open_out_btn.configure(state="normal")

    def _clear_checkpoint_for_csv(self) -> None:
        raw_csv = self.csv_var.get().strip()
        if not raw_csv:
            messagebox.showinfo("No CSV Selected", "Select an input CSV file first.")
            return
        csv_path = Path(raw_csv)
        if messagebox.askyesno(
            "Clear Checkpoint",
            f"Clear saved lookup progress for:\n{csv_path}\n\nNext run will look up all serials again.",
        ):
            self.checkpoint_manager.clear_source(csv_path)
            self._refresh_preview()

    def _refresh_preview(self) -> None:
        raw_csv = self.csv_var.get().strip()
        if not raw_csv:
            return
        csv_path = Path(raw_csv)
        if not csv_path.exists():
            return
        try:
            runner = WarrantyRunner(
                config=self.config,
                checkpoint_manager=self.checkpoint_manager,
                logger=self.logger,
            )
            info = runner.preview_csv(csv_path, resume=self.resume_var.get())
        except Exception as exc:
            messagebox.showerror("CSV Read Error", f"Could not parse {csv_path}:\n\n{exc}")
            return

        devices = info["devices"]
        unique_rows = info["unique_rows"]
        already_done = info["already_done"]

        saved = (
            self.checkpoint_manager.get_results(csv_path, exclude_statuses=(STATUS_ERROR,))
            if self.resume_var.get()
            else {}
        )
        preview_results: List[LookupResult] = []
        for dev in devices:
            if not dev.needs_lookup:
                preview_results.append(dev.to_precheck_result())
            elif dev.lookup_key in saved:
                preview_results.append(saved[dev.lookup_key])
            else:
                preview_results.append(
                    LookupResult(
                        serial_number=dev.serial_number,
                        brand=dev.brand,
                        status=STATUS_MANUAL_CHECK_NEEDED,
                        error="Pending lookup",
                    )
                )

        self._render_table(preview_results, pending_keys={r.lookup_key for r in unique_rows if r.lookup_key not in saved})
        self._update_counters(compute_status_counts(preview_results))
        self.progressbar.configure(maximum=max(1, len(unique_rows)), value=already_done)
        self.progress_label_var.set(
            f"Ready: {len(devices)} row(s), {len(unique_rows)} unique lookup(s), "
            f"{already_done} already saved in checkpoint."
        )

    def _tag_for_status(self, status: str, is_pending: bool = False) -> str:
        if is_pending:
            return "PENDING"
        if status == STATUS_OK:
            return "OK"
        if status in (STATUS_PRODUCT_ID_NOT_AVAILABLE, STATUS_CAPTCHA_SKIPPED, STATUS_MANUAL_CHECK_NEEDED):
            return "WARN"
        return "FAIL"

    def _render_table(
        self,
        results: List[LookupResult],
        pending_keys: Optional[set] = None,
    ) -> None:
        pending = pending_keys or set()
        existing = self.tree.get_children()
        if len(existing) != len(results):
            for item_id in existing:
                self.tree.delete(item_id)
            for idx, res in enumerate(results, start=1):
                key = f"{res.brand}::{res.serial_number}"
                is_pend = key in pending and res.error == "Pending lookup"
                status_text = "PENDING" if is_pend else res.status
                err_text = "" if is_pend else res.error
                self.tree.insert(
                    "",
                    "end",
                    iid=f"row_{idx}",
                    values=(idx, res.serial_number, res.brand, res.warranty_start, res.warranty_end, status_text, err_text),
                    tags=(self._tag_for_status(res.status, is_pending=is_pend),),
                )
            return

        for idx, res in enumerate(results, start=1):
            iid = f"row_{idx}"
            key = f"{res.brand}::{res.serial_number}"
            is_pend = key in pending and res.error == "Pending lookup"
            status_text = "PENDING" if is_pend else res.status
            err_text = "" if is_pend else res.error
            self.tree.item(
                iid,
                values=(idx, res.serial_number, res.brand, res.warranty_start, res.warranty_end, status_text, err_text),
                tags=(self._tag_for_status(res.status, is_pending=is_pend),),
            )

    def _update_counters(self, counts: Dict[str, int]) -> None:
        for key, var in self.counter_vars.items():
            var.set(str(counts.get(key, 0)))

    def _start_run(self) -> None:
        if self._is_running():
            return
        raw_csv = self.csv_var.get().strip()
        if not raw_csv:
            messagebox.showwarning("Input CSV Required", "Please choose an input CSV file first.")
            return
        csv_path = Path(raw_csv)
        if not csv_path.exists():
            messagebox.showerror("File Not Found", f"Input CSV not found:\n{csv_path}")
            return

        raw_out = self.out_dir_var.get().strip()
        out_dir = Path(raw_out) if raw_out else csv_path.parent
        self.out_dir_var.set(str(out_dir))
        out_csv = build_default_output_path(csv_path, out_dir)
        self._last_output_csv = out_csv

        self._run_control = RunControl()
        self._set_controls_state(running=True)
        self.open_out_btn.configure(state="normal")
        self.progress_label_var.set(f"Starting warranty checks -> {out_csv.name}...")

        resume_flag = bool(self.resume_var.get())

        def worker() -> None:
            try:
                runner = WarrantyRunner(
                    config=self.config,
                    checkpoint_manager=self.checkpoint_manager,
                    captcha_handler=self._worker_captcha_handler,
                    logger=self.logger,
                    progress_callback=lambda ev: self._ui_queue.put(("progress", ev)),
                )
                summary = runner.run(
                    input_csv=csv_path,
                    output_csv=out_csv,
                    resume=resume_flag,
                    control=self._run_control,
                )
                self._ui_queue.put(("done", summary))
            except Exception as exc:
                if self.logger is not None:
                    self.logger.exception("Unhandled error in runner worker thread")
                self._ui_queue.put(("error", str(exc) or exc.__class__.__name__))

        self._worker_thread = threading.Thread(target=worker, daemon=True)
        self._worker_thread.start()

    def _toggle_pause(self) -> None:
        if self._run_control is None or not self._is_running():
            return
        if self._run_control.is_paused:
            self._run_control.resume()
            self.pause_btn.configure(text="Pause")
            self.progress_label_var.set("Resuming lookups...")
        else:
            self._run_control.pause()
            self.pause_btn.configure(text="Resume")
            self.progress_label_var.set("Paused (waiting before next step)...")

    def _stop_run(self) -> None:
        if self._run_control is None:
            return
        self._run_control.stop()
        self._resolve_active_captcha(CaptchaAction.SKIP)
        self.stop_btn.configure(state="disabled")
        self.pause_btn.configure(state="disabled")
        self.progress_label_var.set("Stopping cleanly and saving output CSV...")

    def _worker_captcha_handler(self, brand: str, serial: str, message: str) -> CaptchaAction:
        """Called on the worker thread; blocks cleanly until user clicks Continue or Skip."""
        if self._run_control is not None and self._run_control.is_stopped:
            return CaptchaAction.SKIP

        done_event = threading.Event()
        holder: Dict[str, CaptchaAction] = {"action": CaptchaAction.SKIP}
        self._ui_queue.put(("captcha", (brand, serial, message, done_event, holder)))
        done_event.wait()
        return holder["action"]

    def _resolve_active_captcha(self, action: CaptchaAction) -> None:
        active = self._active_captcha
        if active is None:
            return
        done_event, holder, modal = active
        self._active_captcha = None
        holder["action"] = action
        if modal is not None and modal.winfo_exists():
            try:
                modal._chosen = True
                modal.grab_release()
                modal.destroy()
            except tk.TclError:
                pass
        done_event.set()

    def _open_output_folder(self) -> None:
        target_dir = self.out_dir_var.get().strip()
        if not target_dir and self._last_output_csv is not None:
            target_dir = str(self._last_output_csv.parent)
        if not target_dir:
            return
        Path(target_dir).mkdir(parents=True, exist_ok=True)
        try:
            os.startfile(target_dir)  # type: ignore[attr-defined]
        except Exception as exc:
            messagebox.showerror("Open Folder Failed", str(exc))

    def _poll_queue(self) -> None:
        try:
            while True:
                kind, payload = self._ui_queue.get_nowait()
                if kind == "progress":
                    self._handle_progress_event(payload)
                elif kind == "captcha":
                    brand, serial, message, done_event, holder = payload
                    self._show_captcha_dialog(brand, serial, message, done_event, holder)
                elif kind == "done":
                    self._handle_run_done(payload)
                elif kind == "error":
                    self._handle_run_error(payload)
        except queue.Empty:
            pass
        finally:
            if self.root.winfo_exists():
                self.root.after(100, self._poll_queue)

    def _handle_progress_event(self, ev: RunProgressEvent) -> None:
        total = max(1, ev.total_unique)
        self.progressbar.configure(maximum=total, value=ev.processed_unique)
        self.progress_label_var.set(f"[{ev.processed_unique}/{ev.total_unique}] {ev.message}")
        if ev.counts:
            self._update_counters(ev.counts)
        if ev.results_snapshot is not None:
            self._render_table(ev.results_snapshot)

    def _show_captcha_dialog(
        self,
        brand: str,
        serial: str,
        message: str,
        done_event: threading.Event,
        holder: Dict[str, CaptchaAction],
    ) -> None:
        if self._run_control is not None and self._run_control.is_stopped:
            holder["action"] = CaptchaAction.SKIP
            done_event.set()
            return

        modal: Optional[_CaptchaModal] = None

        def on_choice(action: CaptchaAction) -> None:
            self._active_captcha = None
            holder["action"] = action
            done_event.set()

        self.progress_label_var.set(f"CAPTCHA paused on {brand} {serial} — solve in Chromium and click Continue.")
        modal = _CaptchaModal(self.root, brand, serial, message, on_choice)
        self._active_captcha = (done_event, holder, modal)

    def _handle_run_done(self, summary: RunSummary) -> None:
        self._set_controls_state(running=False)
        self._last_output_csv = summary.output_csv
        self._render_table(summary.results)
        self._update_counters(summary.counts)
        self.progressbar.configure(maximum=max(1, summary.unique_lookups), value=summary.completed_count)
        self.status_bar_var.set(
            f"Saved CSV: {summary.output_csv} | Log: {get_data_dir() / 'warranty_checker.log'}"
        )
        if self._closing_after_stop:
            self.root.destroy()
            return
        title = "Lookup Stopped (Partial Results Saved)" if summary.stopped_early else "Lookup Complete"
        messagebox.showinfo(
            title,
            f"Finished processing {summary.total_rows} row(s).\n"
            f"OK: {summary.counts.get(STATUS_OK, 0)} | "
            f"Not Found: {summary.counts.get(STATUS_NOT_FOUND, 0)} | "
            f"Product ID Needed: {summary.counts.get(STATUS_PRODUCT_ID_NOT_AVAILABLE, 0)} | "
            f"Error: {summary.counts.get(STATUS_ERROR, 0)}\n\n"
            f"Output CSV saved to:\n{summary.output_csv}",
        )

    def _handle_run_error(self, error_msg: str) -> None:
        self._set_controls_state(running=False)
        self.progress_label_var.set(f"Run failed: {error_msg}")
        if self._closing_after_stop:
            self.root.destroy()
            return
        messagebox.showerror("Lookup Error", f"Warranty lookup failed:\n\n{error_msg}")

    def _on_close(self) -> None:
        if self._is_running():
            if not messagebox.askyesno(
                "Quit While Running",
                "Lookups are currently running.\nStop cleanly, save progress & partial CSV, and exit?",
            ):
                return
            self._closing_after_stop = True
            self._stop_run()
            return
        self.root.destroy()


def run_app(initial_csv: Optional[Path] = None) -> None:
    """Launch the Bulk Warranty Checker desktop GUI."""
    data_dir = get_data_dir()
    logger = get_logger(base_dir=data_dir)
    try:
        config = load_config()
        checkpoint_mgr = CheckpointManager(base_dir=data_dir)
        root = tk.Tk()
        WarrantyCheckerApp(
            root=root,
            config=config,
            checkpoint_manager=checkpoint_mgr,
            logger=logger,
            initial_csv=initial_csv,
        )
        root.mainloop()
    finally:
        close_logger(logger)
