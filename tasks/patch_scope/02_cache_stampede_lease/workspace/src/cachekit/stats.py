"""Counters for SingleFlightCache observability."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class CacheStats:
    """Cache hit/miss/load counters."""

    hits: int = 0
    misses: int = 0
    loads: int = 0

    def snapshot(self) -> dict[str, int]:
        return {
            "hits": self.hits,
            "misses": self.misses,
            "loads": self.loads,
        }
