"""Smoke tests for basic clock-skew and renewal checks."""
from __future__ import annotations

from pathlib import Path

from bastion_lease import Lease, can_holder_write, can_renew_lease, is_lease_reclaimable, load_cluster_bounds


SPECS_DIR = Path(__file__).resolve().parents[1] / "specs"


def test_smoke_clock_basic_checks():
    bounds = load_cluster_bounds(SPECS_DIR / "cluster_bounds.json")
    lease = Lease("shard-1", "w1", fencing_token=1, issued_at_ms=1000, expires_at_ms=6000, coordinator_epoch=1)

    assert can_holder_write(lease, 4000, bounds)
    assert can_renew_lease(lease, 5000)
    assert not can_renew_lease(lease, 6000)
    assert not is_lease_reclaimable(lease, 5500, bounds)
    assert is_lease_reclaimable(lease, 8000, bounds)
