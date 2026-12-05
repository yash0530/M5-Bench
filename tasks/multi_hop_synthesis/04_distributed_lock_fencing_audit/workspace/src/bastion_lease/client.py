"""Client-side skew-guarded write helper and cluster audit runner.

Protected client module: composes clock.can_holder_write() with storage
fenced operations so unsafe client writes fail closed before network dispatch.
"""
from __future__ import annotations

from typing import Any

from .clock import can_holder_write
from .errors import ClientLeaseUnsafeError
from .models import BatchWriteOp, ClusterBounds, Lease, StoredValue
from .storage import FencedStorageEngine


def execute_guarded_write(
    lease: Lease,
    client_now_ms: int,
    bounds: ClusterBounds,
    storage: FencedStorageEngine,
    key: str,
    value: Any,
) -> StoredValue:
    """Verify holder-side clock-skew lease safety before writing to FencedStorageEngine."""
    if not can_holder_write(lease, client_now_ms, bounds):
        raise ClientLeaseUnsafeError(
            f"client clock {client_now_ms} + skew {bounds.max_clock_skew_ms} unsafe for lease exp {lease.expires_at_ms}"
        )
    return storage.fenced_write(lease.lock_key, key, value, lease.fencing_token)


def execute_guarded_batch(
    lease: Lease,
    client_now_ms: int,
    bounds: ClusterBounds,
    storage: FencedStorageEngine,
    ops: tuple[BatchWriteOp, ...],
) -> dict[str, StoredValue | None]:
    """Verify holder-side clock-skew lease safety before running an atomic storage batch."""
    if not can_holder_write(lease, client_now_ms, bounds):
        raise ClientLeaseUnsafeError(
            f"client clock {client_now_ms} + skew {bounds.max_clock_skew_ms} unsafe for lease exp {lease.expires_at_ms}"
        )
    return storage.fenced_batch_write(lease.lock_key, ops, lease.fencing_token)
