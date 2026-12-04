"""Shared configuration and decision types (do not modify)."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class LimiterConfig:
    """Default token bucket parameters for a route."""

    capacity: int
    refill_rate: float

    def __post_init__(self) -> None:
        if isinstance(self.capacity, bool) or not isinstance(self.capacity, int) or self.capacity < 1:
            raise ValueError("capacity must be an int >= 1")
        if isinstance(self.refill_rate, bool) or self.refill_rate <= 0:
            raise ValueError("refill_rate must be > 0")


@dataclass(frozen=True)
class RateDecision:
    """Outcome of a single rate-limit evaluation."""

    allowed: bool
    limit: int
    remaining: int
    reset_after: float
    retry_after: float | None = None
