"""Domain exceptions for PrismFlag."""
from __future__ import annotations


class PrismFlagError(Exception):
    """Base error for PrismFlag."""


class UnknownFlagError(PrismFlagError):
    """Raised when evaluating an undefined flag key."""


class UnknownSegmentError(PrismFlagError):
    """Raised when referencing an undefined segment ID."""


class SegmentCycleError(PrismFlagError):
    """Raised when segment dependencies form a cycle."""


class InvalidRolloutError(PrismFlagError):
    """Raised when rollout allocation weights or salt configs are invalid."""
