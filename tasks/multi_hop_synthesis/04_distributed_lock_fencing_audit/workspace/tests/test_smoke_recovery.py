"""Smoke tests for basic WAL crash recovery and telemetry snapshot digests."""
from __future__ import annotations

from pathlib import Path

from bastion_lease import (
    FencedStorageEngine,
    LeaseManager,
    audit_wal_history,
    compute_storage_state_digest,
    load_cluster_bounds,
    load_fencing_scenarios,
    recover_cluster,
)
from bastion_lease.cluster_verifier import verify_cluster_consistency
from bastion_lease.replication import verify_primary_follower_parity
from bastion_lease.simulator import TimelineStep, run_cluster_timeline


SPECS_DIR = Path(__file__).resolve().parents[1] / "specs"


def test_smoke_wal_recovery_with_active_lease():
    bounds = load_cluster_bounds(SPECS_DIR / "cluster_bounds.json")
    scenarios = load_fencing_scenarios(SPECS_DIR / "fencing_scenarios.json")
    assert len(scenarios) >= 3
    mgr = LeaseManager(bounds)
    storage = FencedStorageEngine(mgr.wal)

    l1 = mgr.acquire("shard-1", "w1", 5000, 10_000)
    assert l1 is not None
    storage.fenced_write("shard-1", "cfg", "v1", l1.fencing_token, timestamp_ms=10_500)

    rec = recover_cluster(mgr.wal, bounds, 11_000)
    assert rec.recovered_epoch == 2
    assert rec.coordinator.active_lease("shard-1") is not None
    assert rec.storage.read("shard-1", "cfg").value == "v1"
    assert verify_cluster_consistency(rec.coordinator, rec.storage, bounds).ok
    parity = verify_primary_follower_parity(storage, mgr.wal, rec.recovered_epoch)
    assert parity.parity_ok

    snap = compute_storage_state_digest(
        rec.storage.data_snapshot(),
        rec.storage.high_watermarks_snapshot(),
        rec.coordinator.active_leases_snapshot(),
        rec.recovered_epoch,
    )
    assert len(snap.storage_digest) == 64
    assert audit_wal_history(mgr.wal, bounds).ok

    tl = run_cluster_timeline(
        [
            TimelineStep("s1", "acquire", 10_000, "shard-x", "w1", 5000),
            TimelineStep("s2", "guarded_write", 11_000, "shard-x", "w1", key="k1", value="v1"),
            TimelineStep("s3", "crash_recover", 12_000),
        ],
        bounds,
    )
    assert tl.step_outcomes["s1"] == "GRANTED:1"
    assert tl.audit_report.ok
