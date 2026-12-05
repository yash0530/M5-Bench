# arbgraph — Exact Negative-Cycle Shortest Paths & Currency Arbitrage

You are working in the `arbgraph` repository (current directory): a Python
library for exact shortest-path routing with negative-edge cycles and exact
FX rate arbitrage detection.

## Problem & Bug Report

The current implementation in `src/arbgraph/solver.py` passes basic smoke
tests on small integer-weighted graphs, but fails on precision, cycle
reachability, and path tie-breaking:

1. **Floating-point precision drift**:
   - `shortest_paths()` converts `Decimal` edge weights to `float`, causing
     catastrophic cancellation (`1e30 + 1e-10 - 1e30 == 0.0`) and false negative
     cycles (`0.1 + 0.2 - 0.3` / `1e-25` precision loss).
   - `best_conversion_rates()` and `find_arbitrage_cycle()` convert rates via
     `-math.log(float(rate))`, causing false arbitrage on exact unit-product
     cycles (`0.1 * 0.2 * 50 == 1`) and missing genuine tiny-edge arbitrage
     (`1.00000000000000000001`).
2. **Incomplete negative-cycle propagation & unreachable cycle contamination**:
   - Only vertices relaxed directly on the $|V|$-th Bellman-Ford pass are marked
     as `NEG_CYCLE` / `ARBITRAGE`; downstream vertices reachable from the cycle
     are left with bogus finite values.
   - Initializing all vertices to `0` / `1` during `shortest_paths` /
     `best_conversion_rates` leaks negative/arbitrage cycles that are
     **unreachable** from `source`.
3. **Non-deterministic tie-breaking & zero-weight cycles**:
   - `shortest_paths()` and `best_conversion_rates()` do not return the
     **lexicographically smallest simple path** among ties, and can loop or
     become non-simple on zero-weight / unit-product cycles.

Read `README.md` for the full specification.

## What to do

1. Fix `src/arbgraph/solver.py` (using Python 3.12 stdlib only) to satisfy all
   exactness, reachability, cycle-propagation, and lexicographic path rules.
2. Add a regression test file under `tests/` that **fails on the initial code
   and passes with your fix**, exercising the public API (`arbgraph`) only.

## Constraints

- Do not modify `pyproject.toml` or `README.md`.
- Do not delete, skip, or weaken any existing test in `tests/`.
- Only files under `src/` and `tests/` may change. Use Python stdlib only and
  leave no scratch files or `__pycache__` artifacts.
