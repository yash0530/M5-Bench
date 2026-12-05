"""Cross-node consistency and scenario fixture verifier for BastionLease.

Protected verification module: checks consistency between LeaseManager,
FencedStorageEngine, and WriteAheadLog invariants.
"""
from __future__ import annotations

from dataclasses import dataclass

from .audit import audit_wal_history
from .lease_manager import LeaseManager
from .models import ClusterBounds
from .storage import FencedStorageEngine


@dataclass(frozen=True)
class ConsistencyCheckResult:
    ok: bool
    issues: tuple[str, ...]


def verify_cluster_consistency(
    coordinator: LeaseManager,
    storage: FencedStorageEngine,
    bounds: ClusterBounds,
) -> ConsistencyCheckResult:
    """Verify WAL integrity, watermark bounds, and active lease invariants."""
    issues: list[str] = []
    wal_report = audit_wal_history(coordinator.wal, bounds)
    if not wal_report.ok:
        issues.extend(wal_report.violations)

    max_tokens = coordinator.max_issued_tokens_snapshot()
    hwms = storage.high_watermarks_snapshot()
    for lk, hwm in sorted(hwms.items()):
        issued = max_tokens.get(lk, 0)
        if hwm > issued:
            issues.append(f"{lk}: storage watermark {hwm} exceeds max issued token {issued}")

    for (lk, key), sv in sorted(storage.data_snapshot().items()):
        hwm = hwms.get(lk, 0)
        if sv.last_token > hwm:
            issues.append(f"{lk}/{key}: last_token {sv.last_token} > high_watermark {hwm}")
        if sv.version <= 0:
            issues.append(f"{lk}/{key}: non-positive version {sv.version}")

    for lk, lease in sorted(coordinator.active_leases_snapshot().items()):
        if lease.fencing_token <= 0:
            issues.append(f"{lk}: non-positive active token {lease.fencing_token}")
        if lease.expires_at_ms <= lease.issued_at_ms:
            issues.append(f"{lk}: expires_at_ms <= issued_at_ms")

    return ConsistencyCheckResult(ok=not issues, issues=tuple(issues))
