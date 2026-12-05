"""Clock-skew holder safety and coordinator cooldown reclaim predicates."""
from __future__ import annotations

from .models import ClusterBounds, Lease


def can_holder_write(lease: Lease, client_now_ms: int, bounds: ClusterBounds) -> bool:
    """Return True if a client at `client_now_ms` can safely issue a fenced write."""
    # BUG: ignores bounds.max_clock_skew_ms and uses inclusive `<=`!
    return client_now_ms <= lease.expires_at_ms


def can_renew_lease(lease: Lease, coord_now_ms: int) -> bool:
    """Return True if the coordinator considers `lease` still active for renewal."""
    return coord_now_ms < lease.expires_at_ms


def is_lease_reclaimable(lease: Lease, coord_now_ms: int, bounds: ClusterBounds) -> bool:
    """Return True if cooldown grace period after expiry has elapsed."""
    # BUG: omits bounds.reacquire_cooldown_ms and uses strict `>` instead of `>=`!
    return coord_now_ms > lease.expires_at_ms
