#!/usr/bin/env bash
set -euo pipefail
PY="${M5BENCH_PYTHON:-python3}"

cat > src/sweepline/intervals.py <<'PYEOF'
"""Exact O(n log n) interval union and weighted skyline sweep-line engine."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Iterable


@dataclass(frozen=True)
class Interval:
    start: int
    end: int
    left_closed: bool = True
    right_closed: bool = False
    weight: int = 1

    def __post_init__(self) -> None:
        if self.start > self.end:
            raise ValueError(f"start ({self.start}) must be <= end ({self.end})")

    def is_empty(self) -> bool:
        return self.start == self.end and not (self.left_closed and self.right_closed)


def union_intervals(intervals: Iterable[Interval]) -> list[Interval]:
    """Return canonical sorted disjoint union of all non-empty intervals in O(n log n)."""
    active = [
        Interval(iv.start, iv.end, iv.left_closed, iv.right_closed, 1)
        for iv in intervals
        if not iv.is_empty()
    ]
    if not active:
        return []

    active.sort(key=lambda x: (x.start, 0 if x.left_closed else 1, x.end, 0 if x.right_closed else 1))
    merged: list[Interval] = [active[0]]

    for iv in active[1:]:
        cur = merged[-1]
        if iv.start < cur.end:
            if iv.end > cur.end:
                merged[-1] = Interval(cur.start, iv.end, cur.left_closed, iv.right_closed, 1)
            elif iv.end == cur.end:
                merged[-1] = Interval(
                    cur.start, cur.end, cur.left_closed, cur.right_closed or iv.right_closed, 1
                )
        elif iv.start == cur.end:
            if cur.right_closed or iv.left_closed:
                if iv.end > cur.end:
                    merged[-1] = Interval(cur.start, iv.end, cur.left_closed, iv.right_closed, 1)
                else:
                    merged[-1] = Interval(
                        cur.start, cur.end, cur.left_closed, cur.right_closed or iv.right_closed, 1
                    )
            else:
                merged.append(iv)
        else:
            merged.append(iv)

    return merged


def weighted_skyline(intervals: Iterable[Interval]) -> list[Interval]:
    """Compute exact weighted overlap skyline in O(n log n) via event sweep."""
    start_closed: dict[int, int] = defaultdict(int)
    start_open: dict[int, int] = defaultdict(int)
    end_closed: dict[int, int] = defaultdict(int)
    end_open: dict[int, int] = defaultdict(int)
    point_w: dict[int, int] = defaultdict(int)
    coords_set: set[int] = set()

    for iv in intervals:
        if iv.is_empty() or iv.weight == 0:
            continue
        w = iv.weight
        if iv.start == iv.end:
            point_w[iv.start] += w
            coords_set.add(iv.start)
        else:
            coords_set.add(iv.start)
            coords_set.add(iv.end)
            if iv.left_closed:
                start_closed[iv.start] += w
            else:
                start_open[iv.start] += w
            if iv.right_closed:
                end_closed[iv.end] += w
            else:
                end_open[iv.end] += w

    if not coords_set:
        return []

    out: list[Interval] = []
    cur_open = 0
    active_start: int | None = None
    active_lc = False
    active_w = 0

    for x in sorted(coords_set):
        eo = end_open.get(x, 0)
        ec = end_closed.get(x, 0)
        sc = start_closed.get(x, 0)
        so = start_open.get(x, 0)
        pw = point_w.get(x, 0)

        w_x = cur_open - eo + sc + pw
        next_open = cur_open - eo - ec + sc + so

        if active_start is not None:
            if w_x == active_w:
                if next_open != active_w:
                    out.append(Interval(active_start, x, active_lc, True, active_w))
                    if next_open != 0:
                        active_start = x
                        active_lc = False
                        active_w = next_open
                    else:
                        active_start = None
                        active_w = 0
                cur_open = next_open
                continue
            out.append(Interval(active_start, x, active_lc, False, active_w))
            active_start = None
            active_w = 0

        if w_x != 0:
            if next_open == w_x:
                active_start = x
                active_lc = True
                active_w = w_x
            else:
                out.append(Interval(x, x, True, True, w_x))
                if next_open != 0:
                    active_start = x
                    active_lc = False
                    active_w = next_open
        elif next_open != 0:
            active_start = x
            active_lc = False
            active_w = next_open

        cur_open = next_open

    return out


def total_measure(intervals: Iterable[Interval]) -> int:
    return sum(iv.end - iv.start for iv in union_intervals(intervals))


def max_overlap(intervals: Iterable[Interval]) -> tuple[int, list[Interval]]:
    skyline = weighted_skyline(intervals)
    if not skyline:
        return 0, []
    m = max(iv.weight for iv in skyline)
    return m, [iv for iv in skyline if iv.weight == m]
PYEOF

cat > tests/test_regression.py <<'PYEOF'
"""Regression tests for mixed boundaries, zero-width points, and skyline cancellations."""

from sweepline import Interval, max_overlap, union_intervals, weighted_skyline


def test_point_intervals_and_open_boundaries():
    # Open intervals (1, 2) and (2, 3) do not touch; [2, 2] bridges them.
    assert union_intervals([Interval(1, 2, False, False), Interval(2, 3, False, False)]) == [
        Interval(1, 2, False, False),
        Interval(2, 3, False, False),
    ]
    assert union_intervals(
        [Interval(1, 2, False, False), Interval(2, 2, True, True), Interval(2, 3, False, False)]
    ) == [Interval(1, 3, False, False)]
    # Empty degenerate intervals must be dropped, while [5, 5] is kept.
    assert union_intervals(
        [Interval(4, 4, True, False), Interval(4, 4, False, True), Interval(5, 5, True, True)]
    ) == [Interval(5, 5, True, True)]


def test_skyline_point_spikes_and_cancellations():
    ivs = [
        Interval(1, 5, True, True, weight=2),
        Interval(3, 3, True, True, weight=5),
        Interval(4, 4, True, True, weight=-2),
    ]
    assert weighted_skyline(ivs) == [
        Interval(1, 3, True, False, 2),
        Interval(3, 3, True, True, 7),
        Interval(3, 4, False, False, 2),
        Interval(4, 5, False, True, 2),
    ]
    assert max_overlap(ivs) == (7, [Interval(3, 3, True, True, 7)])
PYEOF
