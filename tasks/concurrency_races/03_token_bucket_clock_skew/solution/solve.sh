#!/usr/bin/env bash
set -euo pipefail
PY="${M5BENCH_PYTHON:-python3}"

cat > src/ratelimit/limiter.py <<'PYEOF'
"""Concurrent per-tenant rate limiter & sliding-window quota with exact rational time."""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from typing import Callable


def _to_fraction(value: int | float | Fraction | Decimal) -> Fraction:
    if isinstance(value, Fraction):
        return value
    if isinstance(value, (int, Decimal)):
        return Fraction(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"value must be finite, got {value!r}")
        return Fraction(str(value))
    raise TypeError(f"unsupported numeric type: {type(value).__name__}")


@dataclass(frozen=True)
class QuotaPolicy:
    capacity: int
    refill_rate: float
    window_limit: int | None = None
    window_sec: float | None = None

    def __post_init__(self) -> None:
        if self.capacity <= 0:
            raise ValueError("capacity must be > 0")
        if not math.isfinite(self.refill_rate) or self.refill_rate < 0:
            raise ValueError("refill_rate must be finite and >= 0")
        if self.window_limit is not None:
            if self.window_limit <= 0:
                raise ValueError("window_limit must be > 0")
            if self.window_sec is None or not math.isfinite(self.window_sec) or self.window_sec <= 0:
                raise ValueError("window_sec must be finite and > 0 when window_limit is set")


@dataclass(frozen=True)
class Decision:
    allowed: bool
    remaining_tokens: float
    window_remaining: int | None
    retry_after: float


@dataclass(frozen=True)
class TenantStats:
    allowed: int
    rejected: int
    consumed_units: int


class _TenantState:
    def __init__(self, policy: QuotaPolicy, now: Fraction) -> None:
        self.policy = policy
        self.tokens: Fraction = Fraction(policy.capacity)
        self.last_ts: Fraction = now
        self.window: deque[tuple[Fraction, int]] = deque()
        self.window_used: int = 0
        self.allowed_count: int = 0
        self.rejected_count: int = 0
        self.consumed_units: int = 0
        self.lock = threading.Lock()


class TenantRateLimiter:
    def __init__(self, default_policy: QuotaPolicy, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._default_policy = default_policy
        self._clock = clock
        self._tenants: dict[str, _TenantState] = {}
        self._registry_lock = threading.Lock()

    def _now(self) -> Fraction:
        return _to_fraction(self._clock())

    def _get_or_create(self, tenant_id: str, raw_now: Fraction) -> _TenantState:
        with self._registry_lock:
            state = self._tenants.get(tenant_id)
            if state is None:
                state = _TenantState(self._default_policy, raw_now)
                self._tenants[tenant_id] = state
            return state

    @staticmethod
    def _advance_locked(state: _TenantState, raw_now: Fraction) -> Fraction:
        # Clamp backwards clock jumps to the tenant's monotonic high-water timestamp.
        now = raw_now if raw_now >= state.last_ts else state.last_ts
        elapsed = now - state.last_ts
        if elapsed > 0:
            rate = _to_fraction(state.policy.refill_rate)
            cap = Fraction(state.policy.capacity)
            state.tokens = min(cap, state.tokens + elapsed * rate)
            state.last_ts = now
        if state.policy.window_limit is not None and state.policy.window_sec is not None:
            win_sec = _to_fraction(state.policy.window_sec)
            cutoff = now - win_sec
            while state.window and state.window[0][0] <= cutoff:
                _, used = state.window.popleft()
                state.window_used -= used
        return now

    @staticmethod
    def _compute_retry_after(state: _TenantState, now: Fraction, cost: int) -> float:
        policy = state.policy
        if cost > policy.capacity:
            return float("inf")
        if policy.window_limit is not None and cost > policy.window_limit:
            return float("inf")

        token_wait = 0.0
        if state.tokens < cost:
            rate = _to_fraction(policy.refill_rate)
            if rate == 0:
                return float("inf")
            token_wait = float((Fraction(cost) - state.tokens) / rate)

        win_wait = 0.0
        if policy.window_limit is not None and policy.window_sec is not None:
            if state.window_used + cost > policy.window_limit:
                win_sec = _to_fraction(policy.window_sec)
                needed = (state.window_used + cost) - policy.window_limit
                freed = 0
                evict_ts: Fraction | None = None
                for ts, used in state.window:
                    freed += used
                    if freed >= needed:
                        evict_ts = ts
                        break
                if evict_ts is None:
                    return float("inf")
                win_wait = max(0.0, float((evict_ts + win_sec) - now))

        return max(token_wait, win_wait)

    def set_policy(self, tenant_id: str, policy: QuotaPolicy) -> None:
        raw_now = self._now()
        state = self._get_or_create(tenant_id, raw_now)
        with state.lock:
            self._advance_locked(state, raw_now)
            state.policy = policy
            cap = Fraction(policy.capacity)
            if state.tokens > cap:
                state.tokens = cap

    def allow(self, tenant_id: str, cost: int = 1) -> bool:
        return self.check(tenant_id, cost).allowed

    def check(self, tenant_id: str, cost: int = 1) -> Decision:
        if cost <= 0:
            raise ValueError("cost must be > 0")
        raw_now = self._now()
        state = self._get_or_create(tenant_id, raw_now)

        with state.lock:
            now = self._advance_locked(state, raw_now)
            policy = state.policy

            tokens_ok = cost <= policy.capacity and state.tokens >= cost
            window_ok = (
                policy.window_limit is None
                or (cost <= policy.window_limit and state.window_used + cost <= policy.window_limit)
            )

            if tokens_ok and window_ok:
                state.tokens -= cost
                if policy.window_limit is not None:
                    state.window.append((now, cost))
                    state.window_used += cost
                state.allowed_count += 1
                state.consumed_units += cost
                win_rem = None if policy.window_limit is None else policy.window_limit - state.window_used
                return Decision(True, float(state.tokens), win_rem, 0.0)

            state.rejected_count += 1
            win_rem = None if policy.window_limit is None else max(0, policy.window_limit - state.window_used)
            retry_after = self._compute_retry_after(state, now, cost)
            return Decision(False, float(state.tokens), win_rem, retry_after)

    def inspect(self, tenant_id: str) -> Decision:
        raw_now = self._now()
        state = self._get_or_create(tenant_id, raw_now)
        with state.lock:
            now = self._advance_locked(state, raw_now)
            policy = state.policy
            win_rem = None if policy.window_limit is None else max(0, policy.window_limit - state.window_used)
            tokens_ok = state.tokens >= 1
            window_ok = win_rem is None or win_rem >= 1
            ok = tokens_ok and window_ok
            retry_after = 0.0 if ok else self._compute_retry_after(state, now, 1)
            return Decision(ok, float(state.tokens), win_rem, retry_after)

    def stats(self, tenant_id: str) -> TenantStats:
        raw_now = self._now()
        state = self._get_or_create(tenant_id, raw_now)
        with state.lock:
            return TenantStats(state.allowed_count, state.rejected_count, state.consumed_units)
PYEOF

cat > tests/test_regression.py <<'PYEOF'
"""Regression tests for TOCTOU burst, decimal precision drift, and backwards clock skew."""

import threading

from ratelimit import QuotaPolicy, TenantRateLimiter


class FakeClock:
    def __init__(self, start: float = 0.0) -> None:
        self.t = start

    def __call__(self) -> float:
        return self.t


def test_concurrent_burst_does_not_overshoot():
    clock = FakeClock(0.0)
    limiter = TenantRateLimiter(QuotaPolicy(capacity=10, refill_rate=0.0), clock=clock)
    barrier = threading.Barrier(20)
    allowed = []
    lock = threading.Lock()

    def hit():
        barrier.wait(timeout=3.0)
        ok = limiter.allow("t")
        with lock:
            allowed.append(ok)

    threads = [threading.Thread(target=hit, daemon=True) for _ in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=4.0)
    assert allowed.count(True) == 10


def test_decimal_refill_and_clock_skew_safety():
    clock = FakeClock(0.0)
    limiter = TenantRateLimiter(QuotaPolicy(capacity=10, refill_rate=10.0), clock=clock)
    assert limiter.allow("p", cost=10) is True
    clock.t = 0.2
    assert limiter.allow("p", cost=2) is True
    clock.t = 0.3
    assert limiter.allow("p", cost=1) is True

    # Backwards clock jump must not drive tokens negative.
    clock.t = -50.0
    assert limiter.inspect("p").remaining_tokens >= 0.0
PYEOF
