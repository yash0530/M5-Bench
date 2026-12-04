"""Shared monotonic clock helper (do not modify)."""
from __future__ import annotations

import time
from typing import Protocol


class Clock(Protocol):
    def __call__(self) -> float: ...


class MonotonicClock:
    """Default wall-independent monotonic clock."""

    def __call__(self) -> float:
        return time.monotonic()
