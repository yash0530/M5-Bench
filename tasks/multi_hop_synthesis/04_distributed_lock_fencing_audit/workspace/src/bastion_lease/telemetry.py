"""Deterministic cluster state snapshot & telemetry digest generator.

Protected telemetry module: produces canonical SHA-256 digests over
storage state, active leases, and high-watermark tokens.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from .models import Lease, StoredValue


@dataclass(frozen=True)
class ClusterTelemetrySnapshot:
    coordinator_epoch: int
    active_lease_count: int
    high_watermarks: dict[str, int]
    storage_digest: str


def compute_storage_state_digest(
    data: dict[tuple[str, str], StoredValue],
    high_watermarks: dict[str, int],
    active_leases: dict[str, Lease],
    coordinator_epoch: int,
) -> ClusterTelemetrySnapshot:
    """Compute canonical SHA-256 digest of cluster lease + storage state."""
    kv_entries = [
        [lk, k, sv.value, sv.version, sv.last_token]
        for (lk, k), sv in sorted(data.items())
    ]
    lease_entries = [
        {
            "lock_key": lk,
            "owner_id": l.owner_id,
            "fencing_token": l.fencing_token,
            "expires_at_ms": l.expires_at_ms,
            "epoch": l.coordinator_epoch,
        }
        for lk, l in sorted(active_leases.items())
    ]
    payload = {
        "coordinator_epoch": coordinator_epoch,
        "high_watermarks": dict(sorted(high_watermarks.items())),
        "leases": lease_entries,
        "kv": kv_entries,
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return ClusterTelemetrySnapshot(
        coordinator_epoch=coordinator_epoch,
        active_lease_count=len(active_leases),
        high_watermarks=dict(sorted(high_watermarks.items())),
        storage_digest=hashlib.sha256(raw).hexdigest(),
    )
