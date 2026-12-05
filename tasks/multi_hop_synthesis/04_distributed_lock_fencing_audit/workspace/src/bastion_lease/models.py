"""Immutable domain models for BastionLease.

Protected contract module: downstream coordinator, storage, WAL, and audit
components rely on these exact schemas.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class WALRecordType(str, Enum):
    GRANT = "GRANT"
    RENEW = "RENEW"
    RELEASE = "RELEASE"
    EXPIRE = "EXPIRE"
    STORAGE_INTENT = "STORAGE_INTENT"
    STORAGE_COMMIT = "STORAGE_COMMIT"
    STORAGE_BARRIER = "STORAGE_BARRIER"


@dataclass(frozen=True)
class ClusterBounds:
    max_clock_skew_ms: int = 500
    reacquire_cooldown_ms: int = 1000
    min_ttl_ms: int = 1000
    max_ttl_ms: int = 60000


@dataclass(frozen=True)
class Lease:
    lock_key: str
    owner_id: str
    fencing_token: int
    issued_at_ms: int
    expires_at_ms: int
    coordinator_epoch: int


@dataclass(frozen=True)
class WALRecord:
    seq: int
    record_type: WALRecordType
    lock_key: str
    fencing_token: int
    epoch: int
    timestamp_ms: int
    owner_id: str | None = None
    expires_at_ms: int | None = None
    payload: tuple[tuple[str, str, Any], ...] = ()
    record_digest: str = ""


@dataclass(frozen=True)
class StoredValue:
    value: Any
    version: int
    last_token: int


@dataclass(frozen=True)
class BatchWriteOp:
    op_type: str  # "PUT" | "DELETE" | "CAS"
    key: str
    value: Any = None
    expected_version: int | None = None


@dataclass(frozen=True)
class SplitBrainAuditReport:
    ok: bool
    violations: tuple[str, ...]
    max_token_by_lock: dict[str, int] = field(default_factory=dict)
    total_wal_records: int = 0
