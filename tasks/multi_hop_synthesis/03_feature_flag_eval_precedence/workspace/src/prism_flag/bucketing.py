"""Consistent SHA-256 bucketing and salt-migration resolution."""
from __future__ import annotations

import hashlib

from .errors import InvalidRolloutError
from .models import BUCKET_SCALE, RolloutAllocation, SaltMigrationConfig


def compute_bucket(salt: str, bucket_key: str) -> int:
    """Compute a deterministic bucket in [0, 99_999] from SHA-256(f'{salt}:{bucket_key}')."""
    if not salt or not bucket_key:
        raise InvalidRolloutError("salt and bucket_key must be non-empty")
    # BUG: uses missing `:` separator and 32-bit hex prefix instead of 64-bit raw digest[:8].
    digest_hex = hashlib.sha256(f"{salt}{bucket_key}".encode("utf-8")).hexdigest()
    raw_int = int(digest_hex[:8], 16)
    return raw_int % BUCKET_SCALE


def is_cutover_active(cfg: SaltMigrationConfig | None, timestamp_utc: int) -> bool:
    """Return True if salt migration is effectively in CUTOVER mode at timestamp_utc."""
    if cfg is None:
        return False
    if cfg.phase == "CUTOVER":
        return True
    if cfg.phase == "DUAL_MIGRATION" and cfg.migration_cutoff_ts is not None:
        # BUG: strict `>` misses exact boundary `timestamp_utc == migration_cutoff_ts`.
        return timestamp_utc > cfg.migration_cutoff_ts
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

    # BUG: DUAL_MIGRATION ignores preserve_exposed_cohort and unconditionally switches to new_salt!
    return cfg.new_salt, compute_bucket(cfg.new_salt, bucket_key)


def allocate_rollout(allocation: RolloutAllocation, bucket: int) -> str:
    """Select variation for `bucket` from cumulative [start, end) weight ranges."""
    cursor = 0
    for variation_key, weight in allocation.weights:
        end = cursor + weight
        # BUG: `<=` at upper bound overlaps boundary bucket into the earlier variation.
        if cursor <= bucket <= end:
            return variation_key
        cursor = end
    return allocation.fallback_variation
