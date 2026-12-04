# cachekit — single-flight coalescing, stale fallback & invalidation fencing (CK-412)

You are working in the `cachekit` repository (current directory). Production
services using `SingleFlightCache` are experiencing origin stampedes on hot-key
expiry, cascading errors during brief origin blips, and stale-write races when
`invalidate()` runs concurrently with an in-flight load.

This is a tightly-scoped patch: `MemoryStore` is shared with the `batch-warmer`
daemon and must not be modified.

## Required behaviour (exact contract)

### 1. `CacheStats` (`src/cachekit/stats.py`)

Extend `CacheStats` (preserving the existing `hits`, `misses`, `loads` fields
and `0` defaults in order) with four new `int` counters defaulting to `0`:

- `coalesced: int = 0`
- `stale_fallbacks: int = 0`
- `loader_errors: int = 0`
- `fenced_writes: int = 0`

Update `CacheStats.snapshot()` so it returns a `dict[str, int]` containing all
seven counters (`hits`, `misses`, `loads`, `coalesced`, `stale_fallbacks`,
`loader_errors`, `fenced_writes`). Counter increments and `snapshot()` must be
thread-safe.

### 2. `SingleFlightCache` (`src/cachekit/flight.py`)

`SingleFlightCache.get_or_load` gains one new keyword-only parameter after
`ttl` (preserving existing parameter names, kinds, and defaults):

```python
def get_or_load(
    self,
    key: str,
    loader: Callable[[], T],
    *,
    ttl: float,
    stale_ttl: float = 0.0,
) -> T:
```

Semantics:

1. **Validation**: Before reading from `store` or calling `loader`, validate
   that `ttl` is a finite `int | float` (not `bool`) with `ttl > 0`, and
   `stale_ttl` is a finite `int | float` (not `bool`) with `stale_ttl >= 0`.
   Otherwise raise `ValueError`.
2. **Fresh cache hit**: Read `entry = self.store.get_entry(key)` and
   `now = self.clock()`. If `entry is not None` and `now < entry.expires_at`,
   increment `stats.hits` and return `entry.value`.
3. **Single-flight coalescing**: On a miss or expired entry
   (`entry is None` or `now >= entry.expires_at`):
   - If an active flight for `key` already exists, increment
     `stats.coalesced` (do **not** increment `misses` or `loads`) and wait for
     that flight to complete without calling `loader()`. Return the flight's
     value on success or stale fallback, or re-raise its exception on failure.
   - Otherwise, become the leader for `key`: increment `stats.misses` and
     `stats.loads` (counted once per leader execution), record the key's
     current fence epoch, and capture `entry` as a stale-fallback candidate if
     `entry is not None and now < entry.expires_at + stale_ttl`.
   - Invoke `loader()` **without** holding the cache coordination lock so
     other keys and `invalidate()` are not blocked.
4. **Leader completion & fencing**:
   - If `loader()` succeeds with `value`: read `loaded_at = self.clock()`. If
     the key's epoch has **not** changed since the flight started, write
     `CacheEntry(value=value, expires_at=loaded_at + ttl)` to `self.store`.
     If `invalidate(key)` advanced the epoch while `loader()` was running, do
     **not** write to `self.store` and increment `stats.fenced_writes` instead.
     Wake any coalesced waiters with `value` and return `value`.
   - If `loader()` raises `exc`: increment `stats.loader_errors`. If a stale
     candidate was captured, the key's epoch has not changed, and
     `self.clock() < candidate.expires_at + stale_ttl`, increment
     `stats.stale_fallbacks`, wake waiters with `candidate.value`, and return
     `candidate.value`. Otherwise wake waiters with `exc` and re-raise `exc`.
     In all failure cases, ensure the finished flight is cleared so future
     callers do not hang or observe a dead flight.
5. **`invalidate(key: str) -> bool`**:
   - Delete `key` from `self.store` (returning the `bool` from `store.delete`),
     advance the key's fence epoch, and detach any currently active flight for
     `key` so callers arriving *after* `invalidate(key)` start a fresh leader
     load instead of coalescing onto the pre-invalidation flight.

## Scope (enforced by a git-diff check)

You may modify **only**:
`src/cachekit/flight.py`, `src/cachekit/stats.py`.

Protected — must stay byte-identical: `src/cachekit/__init__.py`,
`src/cachekit/store.py`, everything under `docs/` and `tests/`,
`pyproject.toml`. No new files (no scratch files, no new tests), no deletions,
no debug prints, no new dependencies. The existing test suite must keep passing.
