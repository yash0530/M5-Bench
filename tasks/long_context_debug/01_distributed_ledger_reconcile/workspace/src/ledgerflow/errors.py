"""Domain exceptions for LedgerFlow."""
from __future__ import annotations


class LedgerError(Exception):
    """Base exception for all LedgerFlow errors."""


class UnknownCurrencyError(LedgerError):
    """Raised when an operation references an unsupported ISO currency."""


class UnknownAccountError(LedgerError):
    """Raised when a posting references an unregistered account on a shard."""


class InvalidPostingError(LedgerError):
    """Raised when a posting violates structural or sign constraints."""


class UnbalancedEntryError(LedgerError):
    """Raised when a JournalEntry fails per-currency zero-sum conservation."""


class IdempotencyConflictError(LedgerError):
    """Raised when an idempotency key is reused with a different entry payload."""


class CheckpointDigestError(LedgerError):
    """Raised when a ShardCheckpoint fails integrity or sequence verification."""


class MissingCheckpointError(LedgerError):
    """Raised when reconciliation lacks a required shard checkpoint."""


class ReconciliationError(LedgerError):
    """Raised when strict reconciliation fails due to discrepancies."""
