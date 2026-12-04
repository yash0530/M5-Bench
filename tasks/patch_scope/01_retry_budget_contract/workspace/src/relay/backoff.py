"""Backoff schedules shared by relay and the batch uploader (do not fork)."""
from __future__ import annotations

from typing import Callable


def exponential(attempt: int, base: float, cap: float) -> float:
    """Delay before retry number ``attempt`` (1-based): ``base * 2**(attempt-1)`` capped at ``cap``."""
    if attempt < 1:
        raise ValueError("attempt is 1-based")
    return min(cap, base * (2 ** (attempt - 1)))


def full_jitter(delay: float, rng: Callable[[], float]) -> float:
    """AWS-style "full jitter": uniform in ``[0, delay)``.

    NOTE: the uploader relies on this exact formula for its golden schedules.
    """
    return rng() * delay
