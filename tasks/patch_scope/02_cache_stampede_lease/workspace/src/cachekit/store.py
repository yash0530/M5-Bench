"""Shared thread-safe storage backend (do not modify; used by batch-warmer)."""
from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class CacheEntry:
    """Stored value paired with its monotonic expiration timestamp."""

    value: Any
    expires_at: float


class MemoryStore:
    """Thread-safe in-memory key-value store."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._data: dict[str, CacheEntry] = {}

    def get_entry(self, key: str) -> CacheEntry | None:
        with self._lock:
            return self._data.get(key)

    def put_entry(self, key: str, entry: CacheEntry) -> None:
        with self._lock:
            self._data[key] = entry

    def delete(self, key: str) -> bool:
        with self._lock:
            return self._data.pop(key, None) is not None

    def keys(self) -> list[str]:
        with self._lock:
            return list(self._data.keys())

    def clear(self) -> None:
        with self._lock:
            self._data.clear()
