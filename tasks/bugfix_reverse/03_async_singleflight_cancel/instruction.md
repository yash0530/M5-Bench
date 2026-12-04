# coalesce — one reader timing out cancels everyone (and the cache never warms)

You are working in the `coalesce` repository (current directory): the
single-flight TTL cache the API gateway puts in front of the slow tenant-config
service (see `docs/ADR-007-coalescing.md` and the contract in the
`src/coalesce/cache.py` module docstring).

## Incident

Since the gateway started wrapping lookups in
`asyncio.wait_for(cache.get(key, loader), timeout=0.25)` we see cascades:

- When the *first* reader of a key times out, every other reader that was
  coalesced onto the same load fails with `CancelledError`, although their own
  deadlines had not expired.
- The upstream fetch is abandoned, so nothing lands in the cache and the next
  wave of readers hits the config service again (thundering herd).
- Admins also report that `invalidate(tenant)` issued while a fetch is in
  flight doesn't stick: new readers keep joining the stale fetch and its old
  value gets cached for the full TTL.

## What to do

1. Fix `src/coalesce/` so the documented contract holds (cancellation is
   isolated per caller, the shared load runs to completion and caches on
   success, errors are shared but never cached, `invalidate()` detaches an
   in-flight load). Keep the public API and `stats` counters' meaning intact.
2. Add a regression test to the repository test suite under `tests/` that
   **fails on the current code and passes with your fix**. Use only the public
   API (`CoalescingCache`, its public methods and `stats`). Tests must be
   deterministic (use `asyncio.Event` gates, not sleeps/timing races) and must
   run with plain pytest (no pytest-asyncio; use `asyncio.run`).

## Constraints

- Do not delete, skip, or weaken existing tests; the existing suite must keep
  passing.
- Do not modify `pyproject.toml` or anything under `docs/`; don't add
  `conftest.py` files or new dependencies.
- Only files under `src/` and `tests/` may change. Leave no scratch files.
