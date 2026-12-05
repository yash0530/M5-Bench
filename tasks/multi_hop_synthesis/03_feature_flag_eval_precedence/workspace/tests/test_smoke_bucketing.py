"""Smoke tests for consistent bucketing and rollout allocation."""
from __future__ import annotations

from prism_flag import BUCKET_SCALE, RolloutAllocation, allocate_rollout, compute_bucket


def test_smoke_bucketing_deterministic_and_range():
    b1 = compute_bucket("flag-salt", "user-42")
    b2 = compute_bucket("flag-salt", "user-42")
    assert b1 == b2
    assert 0 <= b1 < BUCKET_SCALE

    alloc = RolloutAllocation(weights=(("a", 50_000), ("b", 50_000)), fallback_variation="a")
    assert allocate_rollout(alloc, 10_000) == "a"
    assert allocate_rollout(alloc, 80_000) == "b"

    partial = RolloutAllocation(weights=(("treat", 10_000),), fallback_variation="ctrl")
    assert allocate_rollout(partial, 5_000) == "treat"
    assert allocate_rollout(partial, 90_000) == "ctrl"
