# ratelimit — Concurrent Per-Tenant Rate Limiter & Sliding-Window Quota Manager

You are working in the `ratelimit` repository (current directory): a thread-safe
per-tenant rate limiter combining a token bucket and an optional sliding-window
quota gate.

## Problem & Bug Report

The current implementation in `src/ratelimit/limiter.py` passes basic integer
smoke tests, but exhibits three production bugs:

1. **TOCTOU burst overshoot & partial-consumption leak**:
   - `check()` / `allow()` checks available tokens and sliding-window headroom
     outside the mutation critical section, allowing concurrent threads to
     overshoot both `capacity` and `window_limit`.
   - When the token bucket passes but the sliding window rejects a request, the
     token bucket is still debited.
2. **Float precision drift**:
   - Token refill uses IEEE-754 floating-point subtraction and accumulation
     (`tokens += (now - last_ts) * refill_rate`), drifting on decimal steps
     (e.g., `0.3 - 0.2`) and across thousands of micro-refill intervals so the
     exact expected token count is missed.
3. **Non-monotonic clock & clock-skew corruption**:
   - Defaults to wall-clock `time.time` instead of `time.monotonic` and fails
     to guard against backwards clock jumps (`now < last_ts`), which drives
     token balances negative and corrupts sliding-window ordering/eviction.

Read `README.md` for the full API and precision/concurrency specification.

## What to do

1. Fix `src/ratelimit/limiter.py` (using Python 3.12 stdlib only) with atomic
   per-tenant locking across check+consume, exact rational (`Fraction`) time
   and refill arithmetic, `time.monotonic` default clock, and monotonic
   high-water clamping on backwards clock skew.
2. Add a regression test file under `tests/` that **fails on the initial code
   and passes with your fix**, exercising the public API (`ratelimit`) only.

## Constraints

- Do not modify `pyproject.toml` or `README.md`.
- Do not delete, skip, or weaken any existing test in `tests/`.
- Only files under `src/` and `tests/` may change. Use Python stdlib only and
  leave no scratch files or `__pycache__` artifacts.
