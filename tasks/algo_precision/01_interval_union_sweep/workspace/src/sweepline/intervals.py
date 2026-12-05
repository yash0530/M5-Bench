"""Interval union and weighted skyline operations (naive initial implementation)."""

from __future__ import annotations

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
    """Merge intervals (buggy: drops zero-width points and ignores open boundary gaps)."""
    # Bug 1: treats any start == end as empty, dropping [a, a] point intervals.
    active = [
        Interval(iv.start, iv.end, iv.left_closed, iv.right_closed, 1)
        for iv in intervals
        if iv.start < iv.end
    ]
    if not active:
        return []
    active.sort(key=lambda x: (x.start, x.end))
    merged: list[Interval] = [active[0]]
    for iv in active[1:]:
        cur = merged[-1]
        # Bug 2: merges whenever iv.start <= cur.end even for (1, 2) and (2, 3)!
        if iv.start <= cur.end:
            if iv.end > cur.end:
                merged[-1] = Interval(cur.start, iv.end, cur.left_closed, iv.right_closed, 1)
            elif iv.end == cur.end:
                merged[-1] = Interval(
                    cur.start, cur.end, cur.left_closed, cur.right_closed or iv.right_closed, 1
                )
        else:
            merged.append(iv)
    return merged


def weighted_skyline(intervals: Iterable[Interval]) -> list[Interval]:
    """Compute weighted skyline via naive O(n^2) segment evaluation (buggy & slow)."""
    items = [iv for iv in intervals if iv.start < iv.end and iv.weight != 0]
    if not items:
        return []
    coords = sorted({iv.start for iv in items} | {iv.end for iv in items})
    out: list[Interval] = []
    # O(n^2) scan over elementary open intervals only (misses point spikes & is O(n^2)).
    for i in range(len(coords) - 1):
        a, b = coords[i], coords[i + 1]
        w = 0
        for iv in items:
            if iv.start <= a and b <= iv.end:
                w += iv.weight
        if w != 0:
            if out and out[-1].end == a and out[-1].weight == w:
                prev = out[-1]
                out[-1] = Interval(prev.start, b, prev.left_closed, False, w)
            else:
                out.append(Interval(a, b, True, False, w))
    return out


def total_measure(intervals: Iterable[Interval]) -> int:
    return sum(iv.end - iv.start for iv in union_intervals(intervals))


def max_overlap(intervals: Iterable[Interval]) -> tuple[int, list[Interval]]:
    skyline = weighted_skyline(intervals)
    if not skyline:
        return 0, []
    m = max(iv.weight for iv in skyline)
    return m, [iv for iv in skyline if iv.weight == m]
