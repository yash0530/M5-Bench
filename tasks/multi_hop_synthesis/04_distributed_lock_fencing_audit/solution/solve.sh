#!/usr/bin/env bash
# Oracle fix for BastionLease clock-skew, monotonic tokens, storage fencing, and WAL recovery bugs.
set -euo pipefail
PY="${M5BENCH_PYTHON:-python3}"

"$PY" - <<'PYEOF'
from pathlib import Path

Path("src/bastion_lease/clock.py").write_text(
    '''"""Clock-skew holder safety and coordinator cooldown reclaim predicates."""
from __future__ import annotations

from .models import ClusterBounds, Lease


def can_holder_write(lease: Lease, client_now_ms: int, bounds: ClusterBounds) -> bool:
    """Return True if a client at `client_now_ms` can safely issue a fenced write."""
    return client_now_ms + bounds.max_clock_skew_ms < lease.expires_at_ms


def can_renew_lease(lease: Lease, coord_now_ms: int) -> bool:
    """Return True if the coordinator considers `lease` still active for renewal."""
    return coord_now_ms < lease.expires_at_ms


def is_lease_reclaimable(lease: Lease, coord_now_ms: int, bounds: ClusterBounds) -> bool:
    """Return True if cooldown grace period after expiry has elapsed."""
    return coord_now_ms >= lease.expires_at_ms + bounds.reacquire_cooldown_ms
''',
    encoding="utf-8",
)

Path("src/bastion_lease/lease_manager.py").write_text(
    '''"""Distributed lease coordinator with monotonic fencing tokens and WAL persistence."""
from __future__ import annotations

from .clock import can_renew_lease, is_lease_reclaimable
from .errors import (
    InvalidLeaseRequestError,
    LeaseExpiredError,
    LeaseNotFoundError,
    LeaseOwnershipError,
    StaleTokenError,
)
from .models import ClusterBounds, Lease, WALRecordType
from .wal import WriteAheadLog


class LeaseManager:
    """Authoritative lease coordinator backed by a WriteAheadLog."""

    def __init__(
        self,
        bounds: ClusterBounds,
        wal: WriteAheadLog | None = None,
        *,
        epoch: int = 1,
        initial_leases: dict[str, Lease] | None = None,
        max_issued_token: dict[str, int] | None = None,
    ) -> None:
        self.bounds = bounds
        self.wal = wal if wal is not None else WriteAheadLog()
        self.epoch = epoch
        self._active_leases: dict[str, Lease] = dict(initial_leases or {})
        self._max_issued_token: dict[str, int] = dict(max_issued_token or {})

    def _validate_ttl(self, ttl_ms: int) -> None:
        if ttl_ms < self.bounds.min_ttl_ms or ttl_ms > self.bounds.max_ttl_ms:
            raise InvalidLeaseRequestError(
                f"ttl_ms={ttl_ms} outside [{self.bounds.min_ttl_ms}, {self.bounds.max_ttl_ms}]"
            )

    def active_lease(self, lock_key: str) -> Lease | None:
        return self._active_leases.get(lock_key)

    def active_leases_snapshot(self) -> dict[str, Lease]:
        return dict(self._active_leases)

    def max_issued_tokens_snapshot(self) -> dict[str, int]:
        return dict(self._max_issued_token)

    def acquire(
        self,
        lock_key: str,
        owner_id: str,
        ttl_ms: int,
        coord_now_ms: int,
    ) -> Lease | None:
        """Acquire a lease on `lock_key`, or return None if currently held or cooling down."""
        if not lock_key or not owner_id:
            raise InvalidLeaseRequestError("lock_key and owner_id must be non-empty")
        self._validate_ttl(ttl_ms)

        cur = self._active_leases.get(lock_key)
        if cur is not None:
            if not is_lease_reclaimable(cur, coord_now_ms, self.bounds):
                return None
            self.wal.append(
                WALRecordType.EXPIRE,
                lock_key,
                cur.fencing_token,
                self.epoch,
                coord_now_ms,
                owner_id=cur.owner_id,
                expires_at_ms=cur.expires_at_ms,
            )
            self._active_leases.pop(lock_key, None)

        token = self._max_issued_token.get(lock_key, 0) + 1
        self._max_issued_token[lock_key] = token
        lease = Lease(
            lock_key=lock_key,
            owner_id=owner_id,
            fencing_token=token,
            issued_at_ms=coord_now_ms,
            expires_at_ms=coord_now_ms + ttl_ms,
            coordinator_epoch=self.epoch,
        )
        self.wal.append(
            WALRecordType.GRANT,
            lock_key,
            token,
            self.epoch,
            coord_now_ms,
            owner_id=owner_id,
            expires_at_ms=lease.expires_at_ms,
        )
        self._active_leases[lock_key] = lease
        return lease

    def renew(
        self,
        lock_key: str,
        owner_id: str,
        fencing_token: int,
        ttl_ms: int,
        coord_now_ms: int,
    ) -> Lease:
        """Renew an active lease without altering its fencing token."""
        self._validate_ttl(ttl_ms)
        cur = self._active_leases.get(lock_key)
        if cur is None:
            raise LeaseNotFoundError(f"no active lease for {lock_key!r}")
        if cur.fencing_token != fencing_token:
            raise StaleTokenError(f"expected token {cur.fencing_token}, got {fencing_token}")
        if cur.owner_id != owner_id:
            raise LeaseOwnershipError(f"lease owned by {cur.owner_id!r}, not {owner_id!r}")
        if not can_renew_lease(cur, coord_now_ms):
            raise LeaseExpiredError(f"lease {lock_key!r} expired at {cur.expires_at_ms}")

        renewed = Lease(
            lock_key=lock_key,
            owner_id=cur.owner_id,
            fencing_token=cur.fencing_token,
            issued_at_ms=cur.issued_at_ms,
            expires_at_ms=coord_now_ms + ttl_ms,
            coordinator_epoch=self.epoch,
        )
        self.wal.append(
            WALRecordType.RENEW,
            lock_key,
            renewed.fencing_token,
            self.epoch,
            coord_now_ms,
            owner_id=owner_id,
            expires_at_ms=renewed.expires_at_ms,
        )
        self._active_leases[lock_key] = renewed
        return renewed

    def release(
        self,
        lock_key: str,
        owner_id: str,
        fencing_token: int,
        coord_now_ms: int,
    ) -> None:
        """Explicitly release an active lease."""
        cur = self._active_leases.get(lock_key)
        if cur is None:
            raise LeaseNotFoundError(f"no active lease for {lock_key!r}")
        if cur.fencing_token != fencing_token:
            raise StaleTokenError(f"expected token {cur.fencing_token}, got {fencing_token}")
        if cur.owner_id != owner_id:
            raise LeaseOwnershipError(f"lease owned by {cur.owner_id!r}, not {owner_id!r}")
        self._active_leases.pop(lock_key, None)
        self.wal.append(
            WALRecordType.RELEASE,
            lock_key,
            cur.fencing_token,
            self.epoch,
            coord_now_ms,
            owner_id=owner_id,
        )
''',
    encoding="utf-8",
)

Path("src/bastion_lease/storage.py").write_text(
    '''"""Fenced key-value storage backend with per-lock watermarks, CAS, and atomic batches."""
from __future__ import annotations

from typing import Any

from .errors import CasConflictError, InvalidStorageOpError, StaleTokenError
from .models import BatchWriteOp, StoredValue, WALRecordType
from .wal import WriteAheadLog


class FencedStorageEngine:
    """In-memory fenced KV store enforcing monotonic per-lock fencing tokens."""

    def __init__(
        self,
        wal: WriteAheadLog | None = None,
        *,
        epoch: int = 1,
        initial_data: dict[tuple[str, str], StoredValue] | None = None,
        initial_watermarks: dict[str, int] | None = None,
    ) -> None:
        self.wal = wal
        self.epoch = epoch
        self._data: dict[tuple[str, str], StoredValue] = dict(initial_data or {})
        self._high_watermark: dict[str, int] = dict(initial_watermarks or {})

    def high_watermark(self, lock_key: str) -> int:
        return self._high_watermark.get(lock_key, 0)

    def high_watermarks_snapshot(self) -> dict[str, int]:
        return dict(self._high_watermark)

    def data_snapshot(self) -> dict[tuple[str, str], StoredValue]:
        return dict(self._data)

    def read(self, lock_key: str, key: str) -> StoredValue | None:
        return self._data.get((lock_key, key))

    def _require_fresh_token(self, lock_key: str, fencing_token: int) -> None:
        if fencing_token <= 0:
            raise StaleTokenError("fencing_token must be positive")
        hwm = self._high_watermark.get(lock_key, 0)
        if fencing_token < hwm:
            raise StaleTokenError(f"stale token {fencing_token} < high watermark {hwm}")

    def advance_barrier(self, lock_key: str, fencing_token: int, timestamp_ms: int = 0) -> int:
        """Advance the per-lock fencing watermark without mutating keys."""
        self._require_fresh_token(lock_key, fencing_token)
        self._high_watermark[lock_key] = fencing_token
        if self.wal is not None:
            self.wal.append(WALRecordType.STORAGE_BARRIER, lock_key, fencing_token, self.epoch, timestamp_ms)
        return fencing_token

    def fenced_write(
        self,
        lock_key: str,
        key: str,
        value: Any,
        fencing_token: int,
        timestamp_ms: int = 0,
    ) -> StoredValue:
        """Write `(lock_key, key)` if `fencing_token >= high_watermark[lock_key]`."""
        self._require_fresh_token(lock_key, fencing_token)
        cur = self._data.get((lock_key, key))
        new_ver = (cur.version + 1) if cur is not None else 1
        sv = StoredValue(value=value, version=new_ver, last_token=fencing_token)
        self._data[(lock_key, key)] = sv
        self._high_watermark[lock_key] = fencing_token
        if self.wal is not None:
            self.wal.append(
                WALRecordType.STORAGE_COMMIT,
                lock_key,
                fencing_token,
                self.epoch,
                timestamp_ms,
                payload=(("PUT", key, value),),
            )
        return sv

    def fenced_delete(
        self,
        lock_key: str,
        key: str,
        fencing_token: int,
        timestamp_ms: int = 0,
    ) -> bool:
        """Delete `(lock_key, key)` if `fencing_token >= high_watermark[lock_key]`."""
        self._require_fresh_token(lock_key, fencing_token)
        existed = (lock_key, key) in self._data
        self._data.pop((lock_key, key), None)
        self._high_watermark[lock_key] = fencing_token
        if self.wal is not None:
            self.wal.append(
                WALRecordType.STORAGE_COMMIT,
                lock_key,
                fencing_token,
                self.epoch,
                timestamp_ms,
                payload=(("DELETE", key, None),),
            )
        return existed

    def fenced_cas(
        self,
        lock_key: str,
        key: str,
        expected_version: int,
        new_value: Any,
        fencing_token: int,
        timestamp_ms: int = 0,
    ) -> StoredValue:
        """Compare-and-swap guarded by per-lock fencing token BEFORE version check."""
        self._require_fresh_token(lock_key, fencing_token)
        cur = self._data.get((lock_key, key))
        cur_ver = cur.version if cur is not None else 0
        if cur_ver != expected_version:
            raise CasConflictError(f"expected version {expected_version}, got {cur_ver}")
        sv = StoredValue(value=new_value, version=cur_ver + 1, last_token=fencing_token)
        self._data[(lock_key, key)] = sv
        self._high_watermark[lock_key] = fencing_token
        if self.wal is not None:
            self.wal.append(
                WALRecordType.STORAGE_COMMIT,
                lock_key,
                fencing_token,
                self.epoch,
                timestamp_ms,
                payload=(("PUT", key, new_value),),
            )
        return sv

    def fenced_batch_write(
        self,
        lock_key: str,
        ops: tuple[BatchWriteOp, ...],
        fencing_token: int,
        timestamp_ms: int = 0,
    ) -> dict[str, StoredValue | None]:
        """Execute a multi-key batch atomically under `fencing_token`."""
        self._require_fresh_token(lock_key, fencing_token)
        if not ops:
            raise InvalidStorageOpError("batch ops must be non-empty")

        staged: dict[str, StoredValue | None] = {}
        results: dict[str, StoredValue | None] = {}
        wal_payload: list[tuple[str, str, Any]] = []

        def _get_cur(k: str) -> StoredValue | None:
            if k in staged:
                return staged[k]
            return self._data.get((lock_key, k))

        for op in ops:
            if op.op_type == "PUT":
                cur = _get_cur(op.key)
                sv = StoredValue(op.value, (cur.version + 1) if cur else 1, fencing_token)
                staged[op.key] = sv
                results[op.key] = sv
                wal_payload.append(("PUT", op.key, op.value))
            elif op.op_type == "DELETE":
                staged[op.key] = None
                results[op.key] = None
                wal_payload.append(("DELETE", op.key, None))
            elif op.op_type == "CAS":
                cur = _get_cur(op.key)
                cur_ver = cur.version if cur else 0
                if op.expected_version is None or cur_ver != op.expected_version:
                    raise CasConflictError(f"CAS conflict on {op.key!r}")
                sv = StoredValue(op.value, cur_ver + 1, fencing_token)
                staged[op.key] = sv
                results[op.key] = sv
                wal_payload.append(("PUT", op.key, op.value))
            else:
                raise InvalidStorageOpError(f"unsupported op_type {op.op_type!r}")

        for k, sv in staged.items():
            if sv is None:
                self._data.pop((lock_key, k), None)
            else:
                self._data[(lock_key, k)] = sv

        self._high_watermark[lock_key] = fencing_token
        if self.wal is not None:
            self.wal.append(
                WALRecordType.STORAGE_COMMIT,
                lock_key,
                fencing_token,
                self.epoch,
                timestamp_ms,
                payload=tuple(wal_payload),
            )
        return results
''',
    encoding="utf-8",
)

Path("src/bastion_lease/recovery.py").write_text(
    '''"""Crash-recovery WAL replayer for BastionLease coordinator & storage nodes."""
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
''',
    encoding="utf-8",
)
PYEOF

cat > tests/test_regression_fencing_audit.py <<'PYEOF'
"""Regression tests for BastionLease skew bounds, fencing tokens, and WAL recovery."""
from pathlib import Path

import pytest

from bastion_lease import (
    BatchWriteOp,
    CasConflictError,
    FencedStorageEngine,
    Lease,
    LeaseManager,
    StaleTokenError,
    WALRecordType,
    can_holder_write,
    is_lease_reclaimable,
    load_cluster_bounds,
    recover_cluster,
)

SPECS_DIR = Path(__file__).resolve().parents[1] / "specs"


def test_clock_skew_cooldown_and_multi_key_fencing():
    bounds = load_cluster_bounds(SPECS_DIR / "cluster_bounds.json")
    lease = Lease("s1", "w1", 1, 10_000, 15_000, 1)
    assert not can_holder_write(lease, 14_500, bounds)
    assert not is_lease_reclaimable(lease, 15_999, bounds)
    assert is_lease_reclaimable(lease, 16_000, bounds)

    mgr = LeaseManager(bounds)
    storage = FencedStorageEngine(mgr.wal)
    l1 = mgr.acquire("s1", "w1", 5000, 10_000)
    assert l1 is not None
    l1_r = mgr.renew("s1", "w1", 1, 5000, 14_000)
    assert l1_r.fencing_token == 1

    l2 = mgr.acquire("s1", "w2", 5000, 20_000)
    assert l2 is not None and l2.fencing_token == 2
    storage.fenced_write("s1", "k1", "a", 2)
    with pytest.raises(StaleTokenError):
        storage.fenced_write("s1", "k_new", "zombie", 1)

    with pytest.raises(CasConflictError):
        storage.fenced_batch_write(
            "s1",
            (BatchWriteOp("PUT", "k1", "b"), BatchWriteOp("CAS", "k2", "c", expected_version=99)),
            2,
        )
    assert storage.read("s1", "k1").value == "a"


def test_wal_crash_recovery_preserves_tokens_and_discards_intents():
    bounds = load_cluster_bounds(SPECS_DIR / "cluster_bounds.json")
    mgr = LeaseManager(bounds)
    storage = FencedStorageEngine(mgr.wal)
    l1 = mgr.acquire("s1", "w1", 5000, 10_000)
    assert l1 is not None
    storage.advance_barrier("s1", 1, timestamp_ms=10_100)
    mgr.wal.append(WALRecordType.STORAGE_INTENT, "s1", 1, mgr.epoch, 10_200, payload=(("PUT", "dirty", "x"),))
    mgr.release("s1", "w1", 1, 10_300)

    rec = recover_cluster(mgr.wal, bounds, 11_000)
    assert rec.storage.read("s1", "dirty") is None
    assert rec.storage.high_watermark("s1") == 1
    l2 = rec.coordinator.acquire("s1", "w2", 5000, 11_100)
    assert l2 is not None and l2.fencing_token == 2
PYEOF
