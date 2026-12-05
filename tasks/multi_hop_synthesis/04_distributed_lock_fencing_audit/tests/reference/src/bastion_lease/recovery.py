"""Crash-recovery WAL replayer for BastionLease coordinator & storage nodes."""
from __future__ import annotations

from dataclasses import dataclass

from .errors import RecoveryCorruptionError
from .lease_manager import LeaseManager
from .models import ClusterBounds, Lease, StoredValue, WALRecordType
from .storage import FencedStorageEngine
from .wal import WriteAheadLog


@dataclass(frozen=True)
class RecoveredCluster:
    coordinator: LeaseManager
    storage: FencedStorageEngine
    recovered_epoch: int


def recover_coordinator(
    wal: WriteAheadLog,
    bounds: ClusterBounds,
    recovery_now_ms: int,
) -> LeaseManager:
    """Reconstruct LeaseManager from WAL after coordinator crash."""
    wal.verify_integrity()
    active: dict[str, Lease] = {}
    max_tokens: dict[str, int] = {}
    max_epoch = 0

    for rec in wal.records():
        max_epoch = max(max_epoch, rec.epoch)
        lk = rec.lock_key
        if rec.record_type in (
            WALRecordType.GRANT,
            WALRecordType.RENEW,
            WALRecordType.RELEASE,
            WALRecordType.EXPIRE,
        ):
            max_tokens[lk] = max(max_tokens.get(lk, 0), rec.fencing_token)

        if rec.record_type is WALRecordType.GRANT:
            active[lk] = Lease(
                lock_key=lk,
                owner_id=rec.owner_id or "",
                fencing_token=rec.fencing_token,
                issued_at_ms=rec.timestamp_ms,
                expires_at_ms=rec.expires_at_ms or 0,
                coordinator_epoch=rec.epoch,
            )
        elif rec.record_type is WALRecordType.RENEW:
            prev = active.get(lk)
            if prev is not None:
                active[lk] = Lease(
                    lock_key=lk,
                    owner_id=prev.owner_id,
                    fencing_token=rec.fencing_token,
                    issued_at_ms=prev.issued_at_ms,
                    expires_at_ms=rec.expires_at_ms or prev.expires_at_ms,
                    coordinator_epoch=rec.epoch,
                )
        elif rec.record_type in (WALRecordType.RELEASE, WALRecordType.EXPIRE):
            active.pop(lk, None)

    return LeaseManager(
        bounds=bounds,
        wal=wal,
        epoch=max_epoch + 1,
        initial_leases=active,
        max_issued_token=max_tokens,
    )


def recover_storage(wal: WriteAheadLog) -> FencedStorageEngine:
    """Reconstruct FencedStorageEngine from WAL after storage node crash."""
    wal.verify_integrity()
    data: dict[tuple[str, str], StoredValue] = {}
    hwm: dict[str, int] = {}
    max_epoch = 0

    for rec in wal.records():
        max_epoch = max(max_epoch, rec.epoch)
        lk = rec.lock_key
        if rec.record_type is WALRecordType.STORAGE_BARRIER:
            cur_hwm = hwm.get(lk, 0)
            if rec.fencing_token < cur_hwm:
                raise RecoveryCorruptionError(
                    f"WAL seq={rec.seq} stale barrier token {rec.fencing_token} < {cur_hwm}"
                )
            hwm[lk] = rec.fencing_token
        elif rec.record_type is WALRecordType.STORAGE_COMMIT:
            cur_hwm = hwm.get(lk, 0)
            if rec.fencing_token < cur_hwm:
                raise RecoveryCorruptionError(
                    f"WAL seq={rec.seq} stale token {rec.fencing_token} < {cur_hwm}"
                )
            hwm[lk] = rec.fencing_token
            for op_type, key, value in rec.payload:
                if op_type == "PUT":
                    prev = data.get((lk, key))
                    ver = (prev.version + 1) if prev is not None else 1
                    data[(lk, key)] = StoredValue(value=value, version=ver, last_token=rec.fencing_token)
                elif op_type == "DELETE":
                    data.pop((lk, key), None)

    return FencedStorageEngine(
        wal=wal,
        epoch=max_epoch + 1,
        initial_data=data,
        initial_watermarks=hwm,
    )


def recover_cluster(
    wal: WriteAheadLog,
    bounds: ClusterBounds,
    recovery_now_ms: int,
) -> RecoveredCluster:
    """Recover both LeaseManager and FencedStorageEngine from a shared WAL."""
    coord = recover_coordinator(wal, bounds, recovery_now_ms)
    storage = recover_storage(wal)
    return RecoveredCluster(
        coordinator=coord,
        storage=storage,
        recovered_epoch=coord.epoch,
    )
