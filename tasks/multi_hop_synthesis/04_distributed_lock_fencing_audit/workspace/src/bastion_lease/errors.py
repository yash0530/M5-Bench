"""Domain exceptions for BastionLease."""
from __future__ import annotations


class BastionError(Exception):
    """Base exception for BastionLease."""


class InvalidLeaseRequestError(BastionError):
    """Raised when TTL bounds or lock identifiers are invalid."""


class LeaseNotFoundError(BastionError):
    """Raised when renewing or releasing an unheld lock key."""


class LeaseOwnershipError(BastionError):
    """Raised when a non-owner attempts to renew or release a lease."""


class LeaseExpiredError(BastionError):
    """Raised when attempting to renew an already expired lease."""


class StaleTokenError(BastionError):
    """Raised when an operation presents a fencing token behind the active/watermark token."""


class CasConflictError(BastionError):
    """Raised when compare-and-swap expected_version mismatches."""


class InvalidStorageOpError(BastionError):
    """Raised when a storage batch operation is malformed."""


class ClientLeaseUnsafeError(BastionError):
    """Raised when a client attempts a fenced write outside its clock-skew safety bound."""


class RecoveryCorruptionError(BastionError):
    """Raised when WAL replay detects a fencing monotonicity or checksum violation."""
