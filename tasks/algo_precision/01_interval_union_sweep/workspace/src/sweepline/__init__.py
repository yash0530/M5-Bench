"""sweepline: Exact mixed-boundary interval union and weighted skyline engine."""

from .intervals import (
    Interval,
    max_overlap,
    total_measure,
    union_intervals,
    weighted_skyline,
)

__all__ = [
    "Interval",
    "union_intervals",
    "weighted_skyline",
    "total_measure",
    "max_overlap",
]
