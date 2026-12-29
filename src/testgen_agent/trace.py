"""JSONL trace writer with recursive redaction.

Each trace line is ``{"ts": <UTC ISO>, "run_id": ..., "event": ..., **fields}``.
Secrets (API keys, authorization headers, passwords) are redacted before they
ever reach disk. Token counters (``prompt_tokens``, ``completion_tokens``,
``total_tokens``) are intentionally NOT redacted.
"""

from __future__ import annotations

import json
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REDACTED = "[REDACTED]"

_SENSITIVE_KEYS = frozenset({"api_key", "authorization", "secret", "password", "llm_api_key"})
_SECRET_PATTERN = re.compile(r"sk-[A-Za-z0-9_-]{8,}")


def _is_sensitive_key(key: Any) -> bool:
    if not isinstance(key, str):
        return False
    lowered = key.strip().lower()
    if lowered in _SENSITIVE_KEYS:
        return True
    if lowered.endswith("api_key") or lowered.endswith("_secret") or lowered.endswith("_password"):
        return True
    if "authorization" in lowered:
        return True
    return False


def _redact_string(value: str) -> str:
    return _SECRET_PATTERN.sub(REDACTED, value)


def redact(obj: Any) -> Any:
    """Recursively redact secrets from dicts/lists/strings.

    Values under keys such as ``api_key``, ``authorization``, ``secret``,
    ``password`` or ``llm_api_key`` become ``"[REDACTED]"``; string values
    matching ``sk-[A-Za-z0-9_-]{8,}`` are replaced as well.
    """
    if isinstance(obj, dict):
        result: dict[Any, Any] = {}
        for key, value in obj.items():
            if _is_sensitive_key(key):
                result[key] = REDACTED
            else:
                result[key] = redact(value)
        return result
    if isinstance(obj, list):
        return [redact(item) for item in obj]
    if isinstance(obj, tuple):
        return [redact(item) for item in obj]
    if isinstance(obj, str):
        return _redact_string(obj)
    return obj


class TraceWriter:
    """Append-only JSONL trace writer for one run."""

    def __init__(self, path: "str | Path", run_id: str) -> None:
        self.path = Path(path)
        self.run_id = run_id
        if self.path.parent and not self.path.parent.exists():
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._handle = open(self.path, "a", encoding="utf-8")
        self._closed = False

    def emit(self, event: str, **fields: Any) -> dict[str, Any]:
        """Append one JSON line and flush it; returns the written record."""
        record: dict[str, Any] = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "run_id": self.run_id,
            "event": event,
        }
        for key, value in fields.items():
            record[key] = REDACTED if _is_sensitive_key(key) else redact(value)
        line = json.dumps(record, ensure_ascii=False, default=str)
        with self._lock:
            if self._closed:
                raise ValueError("TraceWriter is closed")
            self._handle.write(line + "\n")
            self._handle.flush()
        return record

    def close(self) -> None:
        with self._lock:
            if not self._closed:
                self._closed = True
                try:
                    self._handle.flush()
                finally:
                    self._handle.close()

    def __enter__(self) -> "TraceWriter":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()


__all__ = ["TraceWriter", "redact", "REDACTED"]
