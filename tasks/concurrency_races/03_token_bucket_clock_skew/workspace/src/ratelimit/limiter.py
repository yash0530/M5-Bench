"""Concurrent per-tenant rate limiter & sliding-window quota (buggy initial version)."""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Callable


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
    def __init__(self, policy: QuotaPolicy, now: float) -> None:
        self.policy = policy
        self.tokens: float = float(policy.capacity)
        self.last_ts: float = now
        self.window: deque[tuple[float, int]] = deque()
        self.window_used: int = 0
        self.allowed_count: int = 0
        self.rejected_count: int = 0
        self.consumed_units: int = 0
        self.lock = threading.Lock()


class TenantRateLimiter:
    # Bug 3a: defaults to non-monotonic wall clock time.time.
    def __init__(self, default_policy: QuotaPolicy, *, clock: Callable[[], float] = time.time) -> None:
        self._default_policy = default_policy
        self._clock = clock
        self._tenants: dict[str, _TenantState] = {}
        self._registry_lock = threading.Lock()

    def _get_or_create(self, tenant_id: str, now: float) -> _TenantState:
        with self._registry_lock:
            state = self._tenants.get(tenant_id)
            if state is None:
                state = _TenantState(self._default_policy, now)
                self._tenants[tenant_id] = state
            return state

    def set_policy(self, tenant_id: str, policy: QuotaPolicy) -> None:
        now = float(self._clock())
        state = self._get_or_create(tenant_id, now)
        with state.lock:
            state.policy = policy
            if state.tokens > policy.capacity:
                state.tokens = float(policy.capacity)

    def _refill_and_evict(self, state: _TenantState, now: float) -> None:
        # Bug 2 & 3b: float precision drift + negative elapsed on backwards clock jump.
        elapsed = now - state.last_ts
        state.tokens = min(float(state.policy.capacity), state.tokens + elapsed * state.policy.refill_rate)
        state.last_ts = now
        if state.policy.window_limit is not None and state.policy.window_sec is not None:
            cutoff = now - state.policy.window_sec
            while state.window and state.window[0][0] <= cutoff:
                _, used = state.window.popleft()
                state.window_used -= used

    def allow(self, tenant_id: str, cost: int = 1) -> bool:
        return self.check(tenant_id, cost).allowed

    def check(self, tenant_id: str, cost: int = 1) -> Decision:
        if cost <= 0:
            raise ValueError("cost must be > 0")
        now = float(self._clock())
        state = self._get_or_create(tenant_id, now)

        # Bug 1a: TOCTOU race — check without holding lock across deduction.
        with state.lock:
            self._refill_and_evict(state, now)
            policy = state.policy
            tokens_snapshot = state.tokens
            win_used_snapshot = state.window_used

        time.sleep(0.0001)

        with state.lock:
            if cost > policy.capacity or (policy.window_limit is not None and cost > policy.window_limit):
                state.rejected_count += 1
                win_rem = None if policy.window_limit is None else max(0, policy.window_limit - state.window_used)
                return Decision(False, state.tokens, win_rem, float("inf"))

            if tokens_snapshot < cost:
                state.rejected_count += 1
                wait = float("inf") if policy.refill_rate == 0 else (cost - state.tokens) / policy.refill_rate
                win_rem = None if policy.window_limit is None else max(0, policy.window_limit - state.window_used)
                return Decision(False, state.tokens, win_rem, max(0.0, wait))

            # Bug 1b: deducts token bucket before checking sliding-window limit!
            state.tokens -= cost

            if policy.window_limit is not None and policy.window_sec is not None:
                if win_used_snapshot + cost > policy.window_limit:
                    state.rejected_count += 1
                    win_rem = max(0, policy.window_limit - state.window_used)
                    return Decision(False, state.tokens, win_rem, policy.window_sec)
                state.window.append((now, cost))
                state.window_used += cost

            state.allowed_count += 1
            state.consumed_units += cost
            win_rem = None if policy.window_limit is None else policy.window_limit - state.window_used
            return Decision(True, state.tokens, win_rem, 0.0)

    def inspect(self, tenant_id: str) -> Decision:
        now = float(self._clock())
        state = self._get_or_create(tenant_id, now)
        with state.lock:
            self._refill_and_evict(state, now)
            policy = state.policy
            win_rem = None if policy.window_limit is None else max(0, policy.window_limit - state.window_used)
            ok = state.tokens >= 1 and (win_rem is None or win_rem >= 1)
            return Decision(ok, state.tokens, win_rem, 0.0 if ok else 1.0)

    def stats(self, tenant_id: str) -> TenantStats:
        now = float(self._clock())
        state = self._get_or_create(tenant_id, now)
        with state.lock:
            return TenantStats(state.allowed_count, state.rejected_count, state.consumed_units)
