"""Smoke tests for basic lease acquire, renew, and release."""
from __future__ import annotations

from pathlib import Path

from bastion_lease import LeaseManager, audit_wal_history, load_cluster_bounds
from bastion_lease.deadlock_audit import detect_lock_order_inversions, summarize_lock_contention


SPECS_DIR = Path(__file__).resolve().parents[1] / "specs"


def test_smoke_acquire_and_release_happy_path():
    bounds = load_cluster_bounds(SPECS_DIR / "cluster_bounds.json")
    mgr = LeaseManager(bounds)

    l1 = mgr.acquire("shard-1", "w1", 5000, 10_000)
    assert l1 is not None
    assert l1.fencing_token == 1
    assert mgr.acquire("shard-1", "w2", 5000, 11_000) is None

    mgr.release("shard-1", "w1", l1.fencing_token, 12_000)
    assert mgr.active_lease("shard-1") is None
    report = audit_wal_history(mgr.wal, bounds)
    assert report.ok, report.violations
    stats = summarize_lock_contention(mgr.wal)
    assert stats["shard-1"].grant_count == 1 and stats["shard-1"].release_count == 1
    assert detect_lock_order_inversions(mgr.wal) == []
