#!/usr/bin/env bash
# Oracle for RL-504: multi-token cost, dry_run, tenant overrides & header ceiling formatting.
set -euo pipefail
PY="${M5BENCH_PYTHON:-python3}"

"$PY" - <<'PYEOF'
from pathlib import Path

Path("src/ratelimit/headers.py").write_text('''"""HTTP RateLimit header formatting."""
from __future__ import annotations

import math

from .config import RateDecision


def format_headers(decision: RateDecision) -> dict[str, str]:
    """Format standard rate-limit response headers with ceiling timers."""
    headers = {
        "X-RateLimit-Limit": str(decision.limit),
        "X-RateLimit-Remaining": str(max(0, decision.remaining)),
        "X-RateLimit-Reset": str(max(0, math.ceil(decision.reset_after))),
    }
    if not decision.allowed and decision.retry_after is not None:
        retry_val = max(1, math.ceil(decision.retry_after)) if decision.retry_after > 0 else 0
        headers["Retry-After"] = str(retry_val)
    return headers
''')

Path("src/ratelimit/limiter.py").write_text('''"""Thread-safe token-bucket rate limiter with cost, dry-run, and overrides."""
from __future__ import annotations

import math
import threading
from dataclasses import dataclass
from typing import Callable

from .clock import MonotonicClock
from .config import LimiterConfig, RateDecision


@dataclass
class _Bucket:
    tokens: float
    last_refill: float


def _validate_int_ge1(value: int, name: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{name} must be an int >= 1")


def _validate_pos_float(value: float, name: str) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be a finite number > 0")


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
        self._lock = threading.Lock()
        self._buckets: dict[str, _Bucket] = {}
        self._overrides: dict[str, tuple[int, float]] = {}

    def _policy(self, key: str) -> tuple[int, float]:
        return self._overrides.get(key, (self.config.capacity, float(self.config.refill_rate)))

    def _refill_tokens(self, key: str, capacity: int, rate: float, now: float) -> float:
        bucket = self._buckets.get(key)
        if bucket is None:
            return float(capacity)
        elapsed = max(0.0, now - bucket.last_refill)
        return min(float(capacity), bucket.tokens + elapsed * rate)

    def set_override(self, key: str, *, capacity: int, refill_rate: float) -> None:
        """Install or update a per-key quota override."""
        _validate_int_ge1(capacity, "capacity")
        _validate_pos_float(refill_rate, "refill_rate")
        with self._lock:
            now = float(self._clock())
            if key in self._buckets:
                prev_cap, prev_rate = self._policy(key)
                tokens = self._refill_tokens(key, prev_cap, prev_rate, now)
                self._buckets[key] = _Bucket(tokens=min(float(capacity), tokens), last_refill=now)
            self._overrides[key] = (capacity, float(refill_rate))

    def clear_override(self, key: str) -> bool:
        """Remove a per-key quota override if present."""
        with self._lock:
            if key not in self._overrides:
                return False
            now = float(self._clock())
            prev_cap, prev_rate = self._overrides.pop(key)
            if key in self._buckets:
                tokens = self._refill_tokens(key, prev_cap, prev_rate, now)
                self._buckets[key] = _Bucket(
                    tokens=min(float(self.config.capacity), tokens),
                    last_refill=now,
                )
            return True

    def allow(self, key: str, *, cost: int = 1, dry_run: bool = False) -> RateDecision:
        """Evaluate or consume ``cost`` tokens for ``key``."""
        _validate_int_ge1(cost, "cost")
        with self._lock:
            capacity, rate = self._policy(key)
            if cost > capacity:
                raise ValueError("cost exceeds bucket capacity")

            now = float(self._clock())
            tokens = self._refill_tokens(key, capacity, rate, now)

            if tokens >= cost:
                new_tokens = tokens if dry_run else (tokens - cost)
                allowed = True
                retry_after = None
            else:
                new_tokens = tokens
                allowed = False
                retry_after = (cost - tokens) / rate

            if not dry_run:
                self._buckets[key] = _Bucket(tokens=new_tokens, last_refill=now)

            remaining = max(0, min(capacity, math.floor(new_tokens)))
            reset_after = 0.0 if new_tokens >= capacity else (capacity - new_tokens) / rate
            return RateDecision(
                allowed=allowed,
                limit=capacity,
                remaining=remaining,
                reset_after=reset_after,
                retry_after=retry_after,
            )
''')
PYEOF
