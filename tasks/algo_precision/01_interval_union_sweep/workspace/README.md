# sweepline

Exact 1D interval set algebra and weighted overlap skylines with mixed
open/closed boundaries and degenerate point intervals.

## Data Model

`Interval(start: int, end: int, left_closed: bool = True, right_closed: bool = False, weight: int = 1)`

- Raises `ValueError` if `start > end`.
- When `start == end`:
  - `left_closed and right_closed` represents the **singleton point** `{start}`.
  - Any other combination (`[a, a)`, `(a, a]`, `(a, a)`) represents the **empty set**
    (`iv.is_empty() == True`).

## Public API

* `union_intervals(intervals: Iterable[Interval]) -> list[Interval]`
  Returns the canonical sorted list of disjoint, maximally merged non-empty
  intervals (each with `weight=1`) whose set union equals the union of all
  non-empty inputs.
  * `[1, 2)` and `[2, 3)` merge into `[1, 3)`.
  * `(1, 2)` and `(2, 3)` do **not** merge (point `2` is absent).
  * `(1, 2)`, `[2, 2]`, and `(2, 3)` merge into `(1, 3)`.
  * Empty intervals are omitted.

* `weighted_skyline(intervals: Iterable[Interval]) -> list[Interval]`
  Defines $W(x) = \sum_{I \in \text{intervals},\, x \in I} I.\text{weight}$ for
  every $x \in \mathbb{R}$. Returns the canonical sorted list of disjoint,
  maximally merged intervals covering $\{x : W(x) \neq 0\}$ where each output
  `Interval` carries the constant non-zero weight $W(x)$ on that segment.
  Adjacent segments with the same non-zero weight that touch without a gap
  (e.g. `[1, 2)` weight `3` + `[2, 2]` weight `3` + `(2, 4)` weight `3`) MUST
  merge into `[1, 4)` weight `3`.

* `total_measure(intervals: Iterable[Interval]) -> int`
  Sum of `(iv.end - iv.start)` over `union_intervals(intervals)`. Point intervals
  contribute `0`.

* `max_overlap(intervals: Iterable[Interval]) -> tuple[int, list[Interval]]`
  Computes `skyline = weighted_skyline(intervals)`. If `skyline` is empty,
  returns `(0, [])`. Otherwise let `m = max(iv.weight for iv in skyline)` and
  return `(m, [iv for iv in skyline if iv.weight == m])`.

## Complexity

All functions must run in $O(n \log n)$ time for $n = 100{,}000$ intervals.
