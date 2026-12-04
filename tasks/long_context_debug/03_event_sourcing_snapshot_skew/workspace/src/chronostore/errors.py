"""Domain exceptions for ChronoStore."""
from __future__ import annotations


class ChronoStoreError(Exception):
    """Base error for all ChronoStore operations."""


class ConcurrencyConflictError(ChronoStoreError):
    """Raised when expected_version does not match the stream head version."""


class AggregateInvariantError(ChronoStoreError):
    """Raised when a command violates aggregate business invariants."""


class SnapshotIntegrityError(ChronoStoreError):
    """Raised when a persisted SnapshotRecord fails SHA-256 verification."""


class UnknownEventSchemaError(ChronoStoreError):
    """Raised when an event lacks a required schema field or migration."""
