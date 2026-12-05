"""WAL follower log-shipping and state-digest parity verification.

Protected replication module: ships committed WAL prefixes to a standby
storage follower and verifies deterministic state convergence.
"""
from __future__ import annotations

from dataclasses import dataclass

from .errors import RecoveryCorruptionError
from .recovery import recover_storage
from .storage import FencedStorageEngine
from .telemetry import compute_storage_state_digest
from .wal import WriteAheadLog


@dataclass(frozen=True)
class ReplicationCheckResult:
    parity_ok: bool
    primary_digest: str
    follower_digest: str
    replayed_records: int


def replicate_wal_to_follower(wal: WriteAheadLog) -> FencedStorageEngine:
    """Reconstruct a standby storage engine from the primary WAL."""
    return recover_storage(wal)


def verify_primary_follower_parity(
    primary_storage: FencedStorageEngine,
    wal: WriteAheadLog,
    coordinator_epoch: int,
) -> ReplicationCheckResult:
    """Confirm that recovering a follower from `wal` matches `primary_storage` state."""
    follower = replicate_wal_to_follower(wal)
    p_snap = compute_storage_state_digest(
        primary_storage.data_snapshot(),
        primary_storage.high_watermarks_snapshot(),
        {},
        coordinator_epoch,
    )
    f_snap = compute_storage_state_digest(
        follower.data_snapshot(),
        follower.high_watermarks_snapshot(),
        {},
        coordinator_epoch,
    )
    if p_snap.high_watermarks != f_snap.high_watermarks:
        raise RecoveryCorruptionError(
            f"watermark drift between primary {p_snap.high_watermarks} and follower {f_snap.high_watermarks}"
        )
    return ReplicationCheckResult(
        parity_ok=(p_snap.storage_digest == f_snap.storage_digest),
        primary_digest=p_snap.storage_digest,
        follower_digest=f_snap.storage_digest,
        replayed_records=len(wal.records()),
    )
