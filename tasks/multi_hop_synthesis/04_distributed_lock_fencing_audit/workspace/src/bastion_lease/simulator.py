"""Deterministic split-brain timeline simulator for BastionLease.

Protected simulation module: executes scripted sequences of clock-skewed
client writes, coordinator leases, storage barriers, and crash recoveries.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .audit import audit_wal_history
from .client import execute_guarded_write
from .errors import BastionError
from .lease_manager import LeaseManager
from .models import ClusterBounds, Lease, SplitBrainAuditReport
from .recovery import recover_cluster
from .storage import FencedStorageEngine
from .telemetry import ClusterTelemetrySnapshot, compute_storage_state_digest


@dataclass(frozen=True)
class TimelineStep:
    step_id: str
    kind: str  # "acquire" | "renew" | "release" | "guarded_write" | "raw_write" | "barrier" | "crash_recover"
    now_ms: int
    lock_key: str = "shard-1"
    owner_id: str = "w1"
    ttl_ms: int = 5000
    fencing_token: int | None = None
    key: str = "k"
    value: Any = None


@dataclass(frozen=True)
class TimelineOutcome:
    step_outcomes: dict[str, str]
    audit_report: SplitBrainAuditReport
    final_snapshot: ClusterTelemetrySnapshot
    active_tokens: dict[str, int] = field(default_factory=dict)


def run_cluster_timeline(
    steps: list[TimelineStep],
    bounds: ClusterBounds,
) -> TimelineOutcome:
    """Execute a deterministic distributed timeline and audit the resulting WAL."""
    mgr = LeaseManager(bounds)
    storage = FencedStorageEngine(mgr.wal)
    held_leases: dict[tuple[str, str], Lease] = {}
    outcomes: dict[str, str] = {}

    for step in steps:
        try:
            if step.kind == "acquire":
                lease = mgr.acquire(step.lock_key, step.owner_id, step.ttl_ms, step.now_ms)
                if lease is not None:
                    held_leases[(step.lock_key, step.owner_id)] = lease
                    outcomes[step.step_id] = f"GRANTED:{lease.fencing_token}"
                else:
                    outcomes[step.step_id] = "BUSY"
            elif step.kind == "renew":
                tok = step.fencing_token or held_leases[(step.lock_key, step.owner_id)].fencing_token
                lease = mgr.renew(step.lock_key, step.owner_id, tok, step.ttl_ms, step.now_ms)
                held_leases[(step.lock_key, step.owner_id)] = lease
                outcomes[step.step_id] = f"RENEWED:{lease.fencing_token}"
            elif step.kind == "release":
                tok = step.fencing_token or held_leases[(step.lock_key, step.owner_id)].fencing_token
                mgr.release(step.lock_key, step.owner_id, tok, step.now_ms)
                outcomes[step.step_id] = "RELEASED"
            elif step.kind == "guarded_write":
                lease = held_leases[(step.lock_key, step.owner_id)]
                sv = execute_guarded_write(lease, step.now_ms, bounds, storage, step.key, step.value)
                outcomes[step.step_id] = f"WROTE:v{sv.version}:t{sv.last_token}"
            elif step.kind == "raw_write":
                tok = step.fencing_token or held_leases[(step.lock_key, step.owner_id)].fencing_token
                sv = storage.fenced_write(step.lock_key, step.key, step.value, tok, timestamp_ms=step.now_ms)
                outcomes[step.step_id] = f"WROTE:v{sv.version}:t{sv.last_token}"
            elif step.kind == "barrier":
                tok = step.fencing_token or held_leases[(step.lock_key, step.owner_id)].fencing_token
                storage.advance_barrier(step.lock_key, tok, timestamp_ms=step.now_ms)
                outcomes[step.step_id] = f"BARRIER:{tok}"
            elif step.kind == "crash_recover":
                rec = recover_cluster(mgr.wal, bounds, step.now_ms)
                mgr = rec.coordinator
                storage = rec.storage
                outcomes[step.step_id] = f"RECOVERED:e{rec.recovered_epoch}"
            else:
                outcomes[step.step_id] = f"UNKNOWN:{step.kind}"
        except BastionError as exc:
            outcomes[step.step_id] = f"ERR:{type(exc).__name__}"

    report = audit_wal_history(mgr.wal, bounds)
    snap = compute_storage_state_digest(
        storage.data_snapshot(),
        storage.high_watermarks_snapshot(),
        mgr.active_leases_snapshot(),
        mgr.epoch,
    )
    active_tokens = {lk: l.fencing_token for lk, l in mgr.active_leases_snapshot().items()}
    return TimelineOutcome(
        step_outcomes=outcomes,
        audit_report=report,
        final_snapshot=snap,
        active_tokens=active_tokens,
    )
