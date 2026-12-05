"""Hidden ground-truth cross-module verification tests for BastionLease."""
from __future__ import annotations

from pathlib import Path

import pytest

from bastion_lease import (
    BatchWriteOp,
    CasConflictError,
    ClientLeaseUnsafeError,
    FencedStorageEngine,
    Lease,
    LeaseManager,
    RecoveryCorruptionError,
    StaleTokenError,
    WALRecordType,
    audit_wal_history,
    can_holder_write,
    execute_guarded_write,
    is_lease_reclaimable,
    load_cluster_bounds,
    recover_cluster,
)
from bastion_lease.cluster_verifier import verify_cluster_consistency
from bastion_lease.replication import verify_primary_follower_parity


SPECS_DIR = Path.cwd() / "specs"


def test_hop1_clock_skew_and_cooldown_exact_boundaries():
    bounds = load_cluster_bounds(SPECS_DIR / "cluster_bounds.json")
    lease = Lease("shard-1", "w1", fencing_token=1, issued_at_ms=10_000, expires_at_ms=15_000, coordinator_epoch=1)

    assert can_holder_write(lease, 14_499, bounds) is True
    assert can_holder_write(lease, 14_500, bounds) is False

    assert is_lease_reclaimable(lease, 15_999, bounds) is False
    assert is_lease_reclaimable(lease, 16_000, bounds) is True


def test_hop2_lease_renewal_preserves_token_and_release_checks_token():
    bounds = load_cluster_bounds(SPECS_DIR / "cluster_bounds.json")
    mgr = LeaseManager(bounds)

    l1 = mgr.acquire("shard-1", "w1", 5000, 10_000)
    assert l1 is not None and l1.fencing_token == 1

    # Renewal extends expires_at_ms WITHOUT incrementing fencing_token
    l1_ren = mgr.renew("shard-1", "w1", 1, 5000, 14_000)
    assert l1_ren.fencing_token == 1
    assert l1_ren.expires_at_ms == 19_000

    # Clean release followed by new acquire MUST allocate token=2 (not reset to 1!)
    mgr.release("shard-1", "w1", 1, 14_500)
    l2 = mgr.acquire("shard-1", "w1", 5000, 14_501)
    assert l2 is not None and l2.fencing_token == 2

    # Stale release from old w1 instance with token=1 MUST raise StaleTokenError and leave l2 active
    with pytest.raises(StaleTokenError):
        mgr.release("shard-1", "w1", 1, 14_600)
    assert mgr.active_lease("shard-1") == l2
    assert audit_wal_history(mgr.wal, bounds).ok


def test_hop3_storage_per_lock_watermark_cas_order_and_atomic_batch():
    bounds = load_cluster_bounds(SPECS_DIR / "cluster_bounds.json")
    mgr = LeaseManager(bounds)
    storage = FencedStorageEngine(mgr.wal)

    l1 = mgr.acquire("shard-1", "w1", 5000, 10_000)
    assert l1 is not None
    execute_guarded_write(l1, 12_000, bounds, storage, "key_a", "v1")

    # Unsafe client write at exact skew boundary must fail closed
    with pytest.raises(ClientLeaseUnsafeError):
        execute_guarded_write(l1, 14_500, bounds, storage, "key_a", "late")

    # Cooldown not elapsed at 15_999
    assert mgr.acquire("shard-1", "w2", 5000, 15_999) is None
    # Reclaim at exact 16_000 boundary
    l2 = mgr.acquire("shard-1", "w2", 5000, 16_000)
    assert l2 is not None and l2.fencing_token == 2

    # w2 writes key_b -> advances lock-wide high_watermark to 2
    storage.fenced_write("shard-1", "key_b", "v2", l2.fencing_token, timestamp_ms=16_100)

    # Zombie w1 (token=1) targeting untouched key_c MUST be rejected with StaleTokenError!
    with pytest.raises(StaleTokenError):
        storage.fenced_write("shard-1", "key_c", "zombie", l1.fencing_token, timestamp_ms=16_200)
    assert storage.read("shard-1", "key_c") is None

    # Stale CAS with mismatched expected_version MUST raise StaleTokenError (NOT CasConflictError)
    with pytest.raises(StaleTokenError):
        storage.fenced_cas("shard-1", "key_b", expected_version=99, new_value="x", fencing_token=1)

    # Failed atomic batch MUST roll back earlier PUT in the same batch
    with pytest.raises(CasConflictError):
        storage.fenced_batch_write(
            "shard-1",
            (
                BatchWriteOp("PUT", "key_b", "mutated"),
                BatchWriteOp("CAS", "key_a", "bad", expected_version=99),
            ),
            l2.fencing_token,
            timestamp_ms=16_300,
        )
    assert storage.read("shard-1", "key_b").value == "v2"
    assert storage.read("shard-1", "key_b").version == 1


def test_hop4_wal_crash_recovery_intents_barriers_and_post_release_monotonicity():
    bounds = load_cluster_bounds(SPECS_DIR / "cluster_bounds.json")
    mgr = LeaseManager(bounds)
    storage = FencedStorageEngine(mgr.wal)

    l1 = mgr.acquire("shard-1", "w1", 5000, 10_000)
    assert l1 is not None
    storage.fenced_write("shard-1", "k1", "committed", l1.fencing_token, timestamp_ms=10_500)
    mgr.release("shard-1", "w1", l1.fencing_token, 11_000)

    l2 = mgr.acquire("shard-1", "w2", 5000, 11_100)
    assert l2 is not None and l2.fencing_token == 2
    storage.advance_barrier("shard-1", l2.fencing_token, timestamp_ms=11_200)
    # Simulate an uncommitted in-flight intent right before crash + release
    mgr.wal.append(
        WALRecordType.STORAGE_INTENT,
        "shard-1",
        l2.fencing_token,
        mgr.epoch,
        11_300,
        payload=(("PUT", "k_dirty", "uncommitted"),),
    )
    mgr.release("shard-1", "w2", l2.fencing_token, 11_400)

    # Crash & recover when zero active leases remain!
    rec = recover_cluster(mgr.wal, bounds, 12_000)
    assert rec.recovered_epoch == 2
    assert rec.storage.read("shard-1", "k_dirty") is None
    assert rec.storage.high_watermark("shard-1") == 2

    # Next acquire after crash MUST issue token=3 (NOT 1!)
    l3 = rec.coordinator.acquire("shard-1", "w3", 5000, 12_100)
    assert l3 is not None and l3.fencing_token == 3
    assert verify_cluster_consistency(rec.coordinator, rec.storage, bounds).ok
    assert verify_primary_follower_parity(storage, mgr.wal, rec.recovered_epoch).parity_ok

    # Corrupt WAL with regressed barrier token MUST raise RecoveryCorruptionError
    mgr.wal.append(WALRecordType.STORAGE_BARRIER, "shard-1", 1, rec.recovered_epoch, 12_200)
    with pytest.raises(RecoveryCorruptionError):
        recover_cluster(mgr.wal, bounds, 12_300)
