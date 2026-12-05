# ratelimit

Thread-safe per-tenant token bucket rate limiter and sliding-window quota manager.

## Data Model

- `QuotaPolicy(capacity: int, refill_rate: float, window_limit: int | None = None, window_sec: float | None = None)`
  - `capacity > 0`: initial and maximum burst tokens in the bucket.
  - `refill_rate >= 0`: finite tokens per second added continuously.
  - Optional sliding-window cap: `window_limit > 0` total units allowed across
    any half-open sliding window `(now - window_sec, now]` (`window_sec > 0`).
  - Invalid values raise `ValueError`.
- `Decision(allowed: bool, remaining_tokens: float, window_remaining: int | None, retry_after: float)`
  - `retry_after` is `0.0` when `allowed` is `True`, otherwise the exact seconds
    until `cost` would pass both gates (or `float("inf")` if impossible).
- `TenantStats(allowed: int, rejected: int, consumed_units: int)`

## Public API (`TenantRateLimiter`)

- `TenantRateLimiter(default_policy: QuotaPolicy, *, clock: Callable[[], float] = time.monotonic)`
  Defaults to `time.monotonic`. Each tenant starts with a full bucket
  (`tokens = policy.capacity`) at the timestamp of its first access/configuration.
- `set_policy(tenant_id: str, policy: QuotaPolicy) -> None`
  Sets/updates a tenant's policy and caps current tokens to `policy.capacity`.
- `allow(tenant_id: str, cost: int = 1) -> bool`
  Raises `ValueError` if `cost <= 0`. Atomically checks both gates and consumes
  `cost` units only if both token bucket and sliding window permit it.
- `check(tenant_id: str, cost: int = 1) -> Decision`
  Same atomic semantics as `allow()`, returning full `Decision`.
- `inspect(tenant_id: str) -> Decision`
  Non-mutating snapshot of current capacity/window headroom (`cost=1` readiness,
  does not modify `stats`).
- `stats(tenant_id: str) -> TenantStats`

## Precision & Concurrency Guarantees

1. **Zero TOCTOU overshoot**: Under arbitrary concurrent threads, total
   accepted units in a zero-elapsed burst never exceed `capacity` or
   `window_limit`. Rejected requests never consume tokens or window quota.
2. **Zero float drift**: Token accumulation and window cutoffs use exact
   rational arithmetic (`fractions.Fraction(str(x))` for floats) so decimal
   increments (e.g. `0.1`, `0.2`, `0.3`) and thousands of micro-steps never
   accumulate IEEE-754 rounding drift.
3. **Monotonic clock skew immunity**: If `clock()` jumps backwards relative to
   the tenant's high-water timestamp, effective time is clamped to the high-water
   mark (`max(last_ts, raw_now)`), preserving existing tokens and sliding-window
   order without negative balances or stalled eviction.
