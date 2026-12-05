# sweepline — Exact Mixed-Boundary Interval Union & Weighted Skyline

You are working in the `sweepline` repository (current directory): a Python
library for exact 1D interval set algebra and weighted overlap skylines.

## Problem & Bug Report

The current implementation in `src/sweepline/intervals.py` passes basic smoke
tests on simple half-open `[a, b)` intervals, but fails on edge cases and large
inputs:

1. **Boundary & degenerate interval bugs**:
   - Zero-width point intervals `[a, a]` (`start == end`, `left_closed=True`,
     `right_closed=True`) are dropped instead of representing the singleton `{a}`.
   - Empty degenerate intervals (`[a, a)`, `(a, a]`, `(a, a)`) are not handled
     consistently.
   - Adjacent intervals are merged incorrectly across open/closed boundaries
     (e.g., `(1, 2)` and `(2, 3)` must stay separate, whereas `(1, 2)`, `[2, 2]`,
     and `(2, 3)` must merge into `(1, 3)`).
2. **Weighted skyline bugs**:
   - `weighted_skyline()` uses an $O(n^2)$ scan that times out on `n = 100,000`.
   - Zero-weight cancellations (e.g., `[1, 5]` weight `1` + `[3, 3]` weight `-1`)
     and point spikes (`[1, 5)` weight `2` + `[3, 3]` weight `5`) are miscomputed,
     and adjacent equal-weight regions are not canonically merged.

Read `README.md` for the full mathematical specification of `Interval`,
`union_intervals`, `weighted_skyline`, `total_measure`, and `max_overlap`.

## What to do

1. Fix `src/sweepline/intervals.py` (using Python 3.12 stdlib only) so all
   functions are exact and run in $O(n \log n)$ time for $n = 100{,}000$.
2. Add a regression test file under `tests/` that **fails on the initial code
   and passes with your fix**, exercising the public API (`sweepline`) only.

## Constraints

- Do not modify `pyproject.toml` or `README.md`.
- Do not delete, skip, or weaken any existing test in `tests/`.
- Only files under `src/` and `tests/` may change. Use Python stdlib only and
  leave no scratch files or `__pycache__` artifacts.
