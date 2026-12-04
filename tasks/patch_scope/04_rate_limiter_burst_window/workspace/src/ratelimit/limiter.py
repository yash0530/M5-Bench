"""Token-bucket rate limiter."""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable

from .clock import MonotonicClock
from .config import LimiterConfig, RateDecision


@dataclass
class _Bucket:
    tokens: float
    last_refill: float


class TokenBucketLimiter:
    """Per-key token bucket rate limiter."""

    def __init__(
        self,
        config: LimiterConfig,
        *,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.config = config
        self._clock: Callable[[], float] = clock if clock is not None else MonotonicClock()
        self._buckets: dict[str, _Bucket] = {}

    def allow(self, key: str) -> RateDecision:
        """Consume 1 token for ``key`` if available."""
        now = float(self._clock())
        capacity = self.config.capacity
        rate = self.config.refill_rate

        bucket = self._buckets.get(key)
        if bucket is None:
            tokens = float(capacity)
        else:
            elapsed = max(0.0, now - bucket.last_refill)
            tokens = min(float(capacity), bucket.tokens + elapsed * rate)

        if tokens >= 1.0:
            new_tokens = tokens - 1.0
            allowed = True
            retry_after = None
        else:
            new_tokens = tokens
            allowed = False
            retry_after = (1.0 - tokens) / rate

        self._buckets[key] = _Bucket(tokens=new_tokens, last_refill=now)
        remaining = max(0, math.floor(new_tokens))
        reset_after = (capacity - new_tokens) / rate if new_tokens < capacity else 0.0
        return RateDecision(
            allowed=allowed,
            limit=capacity,
            remaining=remaining,
            reset_after=reset_after,
            retry_after=retry_after,
        )
