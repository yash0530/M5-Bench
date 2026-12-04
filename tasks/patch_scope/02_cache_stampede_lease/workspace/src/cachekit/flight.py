"""Cache loader coordination."""
from __future__ import annotations

import time
from typing import Callable, TypeVar

from .stats import CacheStats
from .store import CacheEntry, MemoryStore

T = TypeVar("T")


class SingleFlightCache:
    """Cache wrapper that loads missing or expired keys from an origin loader."""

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

    def get_or_load(self, key: str, loader: Callable[[], T], *, ttl: float) -> T:
        """Return a fresh cached value or invoke ``loader`` and cache the result."""
        if ttl <= 0:
            raise ValueError("ttl must be > 0")
        now = self.clock()
        entry = self.store.get_entry(key)
        if entry is not None and now < entry.expires_at:
            self.stats.hits += 1
            return entry.value

        self.stats.misses += 1
        self.stats.loads += 1
        value = loader()
        self.store.put_entry(key, CacheEntry(value=value, expires_at=self.clock() + ttl))
        return value

    def invalidate(self, key: str) -> bool:
        """Remove ``key`` from the underlying store."""
        return self.store.delete(key)
