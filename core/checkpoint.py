"""Atomic per-serial JSON checkpoint manager keyed by input source."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import tempfile
from typing import Dict, Iterable, Optional, Union

from core.logger import get_data_dir
from core.models import LookupResult

CHECKPOINT_FILENAME = "warranty_checkpoint.json"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def make_source_key(input_source: Union[str, Path]) -> str:
    """Create a canonical normalized key for an input CSV path or identifier."""
    text = str(input_source).strip()
    if not text:
        return "default"
    try:
        resolved = str(Path(text).resolve())
    except OSError:
        resolved = text
    return os.path.normcase(resolved)


def make_result_key(serial_number: str, brand: str) -> str:
    """Create a stable key for one serial+brand lookup within a source."""
    return f"{(brand or '').strip()}::{(serial_number or '').strip().upper()}"


class CheckpointManager:
    """Persists completed LookupResults after every serial for crash/stop resume."""

    def __init__(
        self,
        checkpoint_path: Optional[Union[str, Path]] = None,
        base_dir: Optional[Union[str, Path]] = None,
    ) -> None:
        if checkpoint_path is not None:
            self.path = Path(checkpoint_path)
        else:
            root = Path(base_dir) if base_dir is not None else get_data_dir()
            self.path = root / CHECKPOINT_FILENAME

        self._data: Dict[str, object] = {"version": 1, "sources": {}}
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if isinstance(loaded, dict) and isinstance(loaded.get("sources"), dict):
            self._data = loaded

    def _atomic_write(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(self._data, indent=2, ensure_ascii=False)
        fd, tmp_name = tempfile.mkstemp(
            dir=str(self.path.parent),
            prefix=f".{self.path.stem}.",
            suffix=".tmp",
        )
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, self.path)
        except Exception:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
            raise

    def save_result(
        self,
        input_source: Union[str, Path],
        result: LookupResult,
    ) -> None:
        """Persist one LookupResult immediately to disk for the given input source."""
        source_key = make_source_key(input_source)
        sources = self._data.setdefault("sources", {})
        assert isinstance(sources, dict)

        entry = sources.setdefault(
            source_key,
            {
                "input_source": str(input_source),
                "updated_at": _utc_now_iso(),
                "results": {},
            },
        )
        results = entry.setdefault("results", {})
        results[make_result_key(result.serial_number, result.brand)] = result.to_dict()
        entry["input_source"] = str(input_source)
        entry["updated_at"] = _utc_now_iso()
        self._atomic_write()

    def get_results(
        self,
        input_source: Union[str, Path],
        exclude_statuses: Iterable[str] = (),
    ) -> Dict[str, LookupResult]:
        """Return saved LookupResults keyed by 'Brand::SERIAL' for an input source."""
        source_key = make_source_key(input_source)
        sources = self._data.get("sources", {})
        if not isinstance(sources, dict):
            return {}
        entry = sources.get(source_key)
        if not isinstance(entry, dict):
            return {}
        raw_results = entry.get("results", {})
        if not isinstance(raw_results, dict):
            return {}

        excluded = set(exclude_statuses)
        restored: Dict[str, LookupResult] = {}
        for key, item in raw_results.items():
            if not isinstance(item, dict):
                continue
            try:
                res = LookupResult.from_dict(item)
            except ValueError:
                continue
            if res.status in excluded:
                continue
            restored[key] = res
        return restored

    def get_result(
        self,
        input_source: Union[str, Path],
        serial_number: str,
        brand: str,
    ) -> Optional[LookupResult]:
        """Fetch a single saved result for (input_source, serial_number, brand) if present."""
        results = self.get_results(input_source)
        return results.get(make_result_key(serial_number, brand))

    def clear_source(self, input_source: Union[str, Path]) -> None:
        """Remove saved checkpoint state for a single input source."""
        source_key = make_source_key(input_source)
        sources = self._data.get("sources", {})
        if isinstance(sources, dict) and source_key in sources:
            del sources[source_key]
            self._atomic_write()
