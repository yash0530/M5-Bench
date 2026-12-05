"""Consistent SHA-256 bucketing and salt-migration resolution."""
from __future__ import annotations

import hashlib

from .errors import InvalidRolloutError
from .models import BUCKET_SCALE, RolloutAllocation, SaltMigrationConfig


def compute_bucket(salt: str, bucket_key: str) -> int:
    """Compute a deterministic bucket in [0, 99_999] from SHA-256(f'{salt}:{bucket_key}')."""
    if not salt or not bucket_key:
        raise InvalidRolloutError("salt and bucket_key must be non-empty")
    digest = hashlib.sha256(f"{salt}:{bucket_key}".encode("utf-8")).digest()
    raw_int = int.from_bytes(digest[:8], "big")
    return raw_int % BUCKET_SCALE


def is_cutover_active(cfg: SaltMigrationConfig | None, timestamp_utc: int) -> bool:
    """Return True if salt migration is effectively in CUTOVER mode at timestamp_utc."""
    if cfg is None:
        return False
    if cfg.phase == "CUTOVER":
        return True
    if cfg.phase == "DUAL_MIGRATION" and cfg.migration_cutoff_ts is not None:
        return timestamp_utc >= cfg.migration_cutoff_ts
    return False


def resolve_effective_salt(
    default_salt: str,
    bucket_key: str,
    cfg: SaltMigrationConfig | None,
    timestamp_utc: int,
) -> tuple[str, int]:
    """Resolve (salt_used, bucket) under SaltMigrationConfig."""
    if cfg is None:
        return default_salt, compute_bucket(default_salt, bucket_key)

    if cfg.phase == "LEGACY":
        return cfg.old_salt, compute_bucket(cfg.old_salt, bucket_key)

    if is_cutover_active(cfg, timestamp_utc):
        return cfg.new_salt, compute_bucket(cfg.new_salt, bucket_key)

    if cfg.preserve_exposed_cohort:
        old_bucket = compute_bucket(cfg.old_salt, bucket_key)
        if old_bucket < cfg.exposed_rollout_pct:
            return cfg.old_salt, old_bucket

    return cfg.new_salt, compute_bucket(cfg.new_salt, bucket_key)


def allocate_rollout(allocation: RolloutAllocation, bucket: int) -> str:
    """Select variation for `bucket` from cumulative [start, end) weight ranges."""
    cursor = 0
    for variation_key, weight in allocation.weights:
        end = cursor + weight
        if cursor <= bucket < end:
            return variation_key
        cursor = end
    return allocation.fallback_variation
