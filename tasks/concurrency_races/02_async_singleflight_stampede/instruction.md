# singleflight — Ref-Counted Shielded Asyncio Request Coalescer

You are working in the `singleflight` repository (current directory): an
`asyncio` singleflight request coalescer that deduplicates concurrent in-flight
calls for the same key.

## Problem & Bug Report

The current implementation in `src/singleflight/group.py` passes basic smoke
tests, but fails under concurrent bursts, caller cancellations, and transient
failures:

1. **Thundering-herd race**:
   - `do()` / `do_with_info()` yields across an `await` boundary between
     checking `self._flights` and registering a new flight, allowing concurrent
     callers arriving in the same burst to launch duplicate `fn()` executions.
2. **Cancellation propagation leak**:
   - Waiters directly `await` the shared underlying `asyncio.Task` without
     shielding or reference counting. Cancelling waiter 1 cancels the shared
     task and breaks waiter 2 with `CancelledError`.
   - Conversely, if *all* waiters cancel, the orphaned flight must cancel
     cleanly and detach from `_flights`.
3. **Stale error caching**:
   - Failed flights leave exceptions cached (e.g. in `_error_cache`), causing
     subsequent `do(key, fn)` calls to keep receiving the stale exception
     instead of starting a fresh flight.

Read `README.md` for the full API and concurrency specification.

## What to do

1. Fix `src/singleflight/group.py` (using Python 3.12 stdlib only) with
   atomic synchronous flight registration, ref-counted shielded flights, and
   non-cached transient error propagation.
2. Add a regression test file under `tests/` that **fails on the initial code
   and passes with your fix**, exercising the public API (`singleflight`) only
   using deterministic `asyncio.Event` gates (no flaky timing sleeps).

## Constraints

- Do not modify `pyproject.toml` or `README.md`.
- Do not delete, skip, or weaken any existing test in `tests/`.
- Only files under `src/` and `tests/` may change. Use Python stdlib only and
  leave no scratch files or `__pycache__` artifacts.
