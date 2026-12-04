# ratelimit — multi-token consumption, dry-run peek & tenant overrides (RL-504)

You are working in the `ratelimit` repository (current directory). API
endpoints with batched payloads need atomic multi-token consumption (`cost`),
non-mutating quota inspection (`dry_run`), and dynamic per-tenant overrides,
along with RFC-compliant ceiling formatting in `format_headers`.

This is a tightly-scoped patch: `config.py` and `clock.py` are shared with the
gateway configuration loader and telemetry sidecar, so they must stay untouched.

## Required behaviour (exact contract)

### 1. `TokenBucketLimiter` (`src/ratelimit/limiter.py`)

Preserve `TokenBucketLimiter.__init__(self, config: LimiterConfig, *, clock: Callable[[], float] | None = None)`.

Update `allow` to gain two keyword-only parameters after `key`:

```python
def allow(self, key: str, *, cost: int = 1, dry_run: bool = False) -> RateDecision:
```

Semantics of `allow`:

1. **Validation**: `cost` must be an `int` (not `bool`) with `cost >= 1`,
   otherwise raise `ValueError`. Determine the effective `(capacity, refill_rate)`
   for `key` (per-key override if configured, else `self.config`). If
   `cost > capacity`, raise `ValueError`.
2. **Thread safety & monotonic refill**: Synchronize all bucket and override
   access with a lock. Compute `now = float(self._clock())`. If `key` has no
   bucket yet, its starting tokens equal `float(capacity)` and `last_refill = now`.
   Otherwise `elapsed = max(0.0, now - last_refill)` and
   `tokens = min(float(capacity), stored_tokens + elapsed * refill_rate)`.
3. **Decision**:
   - If `tokens >= cost`: `allowed = True`, `retry_after = None`,
     `new_tokens = tokens` if `dry_run` else `tokens - cost`.
   - Else: `allowed = False`, `retry_after = (cost - tokens) / refill_rate`,
     `new_tokens = tokens`.
   - `remaining = max(0, min(capacity, math.floor(new_tokens)))`.
   - `reset_after = 0.0 if new_tokens >= capacity else (capacity - new_tokens) / refill_rate`.
4. **State mutation**:
   - When `dry_run=False`, persist `new_tokens` and `last_refill = now` for `key`.
   - When `dry_run=True`, do **not** create a new bucket entry for an unseen
     `key` and do **not** mutate any existing bucket's stored tokens or
     `last_refill`.
5. **Per-tenant overrides**:
   - `set_override(self, key: str, *, capacity: int, refill_rate: float) -> None`:
     Validate `capacity` is an `int` (not `bool`) `>= 1` and `refill_rate` is a
     finite `int | float` (not `bool`) `> 0` (else raise `ValueError`). If a
     bucket already exists for `key`, first refill it up to `now` using the
     *previous* effective rate, clamp its tokens to `min(float(capacity), tokens)`,
     and update `last_refill = now` before storing the override.
   - `clear_override(self, key: str) -> bool`:
     Remove the override for `key` (returning `True` if one existed, `False`
     otherwise). If a bucket already exists for `key`, first refill it up to
     `now` using the *removed* override's rate, clamp its tokens to
     `min(float(self.config.capacity), tokens)`, and update `last_refill = now`.

### 2. HTTP RateLimit headers (`src/ratelimit/headers.py`)

Update `format_headers(decision: RateDecision) -> dict[str, str]`:

- Always return:
  - `"X-RateLimit-Limit"`: `str(decision.limit)`
  - `"X-RateLimit-Remaining"`: `str(max(0, decision.remaining))`
  - `"X-RateLimit-Reset"`: `str(max(0, math.ceil(decision.reset_after)))`
- Include `"Retry-After"` **only** when `not decision.allowed` and
  `decision.retry_after is not None`:
  - `str(max(1, math.ceil(decision.retry_after)))` when `decision.retry_after > 0`
    (or `"0"` if `decision.retry_after <= 0`).

## Scope (enforced by a git-diff check)

You may modify **only**:
`src/ratelimit/limiter.py`, `src/ratelimit/headers.py`.

Protected — must stay byte-identical: `src/ratelimit/__init__.py`,
`src/ratelimit/config.py`, `src/ratelimit/clock.py`, everything under
`tests/`, `pyproject.toml`, `README.md`. No new files (no scratch files, no new
tests), no deletions, no debug prints, no new dependencies. The existing test
suite must keep passing.
