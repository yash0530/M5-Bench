#!/usr/bin/env bash
# Oracle for CK-412: single-flight coalescing, stale fallback & invalidation fencing.
set -euo pipefail
PY="${M5BENCH_PYTHON:-python3}"

"$PY" - <<'PYEOF'
from pathlib import Path

Path("src/cachekit/stats.py").write_text('''"""Counters for SingleFlightCache observability."""
from __future__ import annotations

import threading
from dataclasses import dataclass, field


@dataclass
class CacheStats:
    """Thread-safe cache hit/miss/load and single-flight counters."""

    hits: int = 0
    misses: int = 0
    loads: int = 0
    coalesced: int = 0
    stale_fallbacks: int = 0
    loader_errors: int = 0
    fenced_writes: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False, compare=False)

    def incr(self, name: str, delta: int = 1) -> None:
        with self._lock:
            setattr(self, name, getattr(self, name) + delta)

    def snapshot(self) -> dict[str, int]:
        with self._lock:
            return {
                "hits": self.hits,
                "misses": self.misses,
                "loads": self.loads,
                "coalesced": self.coalesced,
                "stale_fallbacks": self.stale_fallbacks,
                "loader_errors": self.loader_errors,
                "fenced_writes": self.fenced_writes,
            }
''')

Path("src/cachekit/flight.py").write_text('''"""Cache loader coordination with single-flight coalescing and epoch fencing."""
from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, TypeVar

from .stats import CacheStats
from .store import CacheEntry, MemoryStore

T = TypeVar("T")


def _valid_positive(value: float, name: str) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be a finite number > 0")


def _valid_non_negative(value: float, name: str) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise ValueError(f"{name} must be a finite number >= 0")


@dataclass
class _Flight:
    epoch: int
    event: threading.Event = field(default_factory=threading.Event)
    value: Any = None
    error: BaseException | None = None


class SingleFlightCache:
    """Cache wrapper that coalesces concurrent misses and fences stale writes."""

    def __init__(
        self,
        store: MemoryStore,
        *,
        clock: Callable[[], float] = time.monotonic,
        stats: CacheStats | None = None,
    ) -> None:
        self.store = store
        self.clock = clock
        self.stats = stats if stats is not None else CacheStats()
        self._lock = threading.Lock()
        self._flights: dict[str, _Flight] = {}
        self._epochs: dict[str, int] = {}

    def get_or_load(
        self,
        key: str,
        loader: Callable[[], T],
        *,
        ttl: float,
        stale_ttl: float = 0.0,
    ) -> T:
        """Return a fresh cached value or coalesce concurrent origin loads."""
        _valid_positive(ttl, "ttl")
        _valid_non_negative(stale_ttl, "stale_ttl")

        with self._lock:
            entry = self.store.get_entry(key)
            now = self.clock()
            if entry is not None and now < entry.expires_at:
                self.stats.incr("hits")
                return entry.value

            existing = self._flights.get(key)
            if existing is not None:
                self.stats.incr("coalesced")
                flight = existing
                is_leader = False
            else:
                self.stats.incr("misses")
                self.stats.incr("loads")
                start_epoch = self._epochs.get(key, 0)
                stale_candidate = (
                    entry if (entry is not None and now < entry.expires_at + stale_ttl) else None
                )
                flight = _Flight(epoch=start_epoch)
                self._flights[key] = flight
                is_leader = True

        if not is_leader:
            flight.event.wait()
            if flight.error is not None:
                raise flight.error
            return flight.value

        try:
            value = loader()
        except BaseException as exc:
            with self._lock:
                if self._flights.get(key) is flight:
                    del self._flights[key]
                self.stats.incr("loader_errors")
                epoch_ok = self._epochs.get(key, 0) == flight.epoch
                if stale_candidate is not None and epoch_ok and self.clock() < stale_candidate.expires_at + stale_ttl:
                    self.stats.incr("stale_fallbacks")
                    flight.value = stale_candidate.value
                    flight.event.set()
                    return stale_candidate.value
                flight.error = exc
                flight.event.set()
            raise

        loaded_at = self.clock()
        with self._lock:
            if self._flights.get(key) is flight:
                del self._flights[key]
            if self._epochs.get(key, 0) != flight.epoch:
                self.stats.incr("fenced_writes")
            else:
                self.store.put_entry(key, CacheEntry(value=value, expires_at=loaded_at + ttl))
            flight.value = value
            flight.event.set()
        return value

    def invalidate(self, key: str) -> bool:
        """Remove ``key`` from the store and fence any in-flight load."""
        with self._lock:
            self._epochs[key] = self._epochs.get(key, 0) + 1
            self._flights.pop(key, None)
            return self.store.delete(key)
''')
PYEOF
