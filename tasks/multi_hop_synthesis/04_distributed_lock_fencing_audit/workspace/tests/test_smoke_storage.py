"""Smoke tests for basic fenced storage writes and guarded client operations."""
from __future__ import annotations

from pathlib import Path

from bastion_lease import (
    BatchWriteOp,
    FencedStorageEngine,
    LeaseManager,
    execute_guarded_batch,
    execute_guarded_write,
    load_cluster_bounds,
)


SPECS_DIR = Path(__file__).resolve().parents[1] / "specs"


def test_smoke_guarded_write_and_batch():
    bounds = load_cluster_bounds(SPECS_DIR / "cluster_bounds.json")
    mgr = LeaseManager(bounds)
    storage = FencedStorageEngine(mgr.wal)

    lease = mgr.acquire("shard-1", "w1", 5000, 10_000)
    assert lease is not None

    sv = execute_guarded_write(lease, 11_000, bounds, storage, "leader", "w1")
    assert sv.value == "w1" and sv.version == 1

    res = execute_guarded_batch(
        lease,
        11_500,
        bounds,
        storage,
        (
            BatchWriteOp("PUT", "seq", 42),
            BatchWriteOp("CAS", "leader", "w1-confirmed", expected_version=1),
        ),
    )
    assert res["leader"] is not None and res["leader"].version == 2
    assert storage.read("shard-1", "seq").value == 42
