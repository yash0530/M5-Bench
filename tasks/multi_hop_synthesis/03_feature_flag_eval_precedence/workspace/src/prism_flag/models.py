"""Immutable data models for PrismFlag.

Protected contract module: downstream SDKs and telemetry consumers rely on
these exact dataclasses and field names.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


BUCKET_SCALE = 100_000


@dataclass(frozen=True)
class SaltMigrationConfig:
    old_salt: str
    new_salt: str
    phase: str = "LEGACY"  # "LEGACY" | "DUAL_MIGRATION" | "CUTOVER"
    migration_cutoff_ts: int | None = None
    preserve_exposed_cohort: bool = True
    exposed_rollout_pct: int = 0
    honor_sticky_after_cutover: bool = True


@dataclass(frozen=True)
class RolloutAllocation:
    weights: tuple[tuple[str, int], ...]
    fallback_variation: str


@dataclass(frozen=True)
class SegmentPredicate:
    op: str
    attribute: str
    value: Any
    allow_missing: bool = False


@dataclass(frozen=True)
class SegmentRule:
    rule_id: str
    predicates: tuple[SegmentPredicate, ...]


@dataclass(frozen=True)
class SegmentDefinition:
    segment_id: str
    included_ids: tuple[str, ...] = ()
    excluded_ids: tuple[str, ...] = ()
    include_segments: tuple[str, ...] = ()
    exclude_segments: tuple[str, ...] = ()
    include_mode: str = "ANY"  # "ANY" | "ALL"
    rules: tuple[SegmentRule, ...] = ()


@dataclass(frozen=True)
class FlagPrerequisite:
    flag_key: str
    required_variation: str


@dataclass(frozen=True)
class TargetingRule:
    rule_id: str
    segment_ids: tuple[str, ...] = ()
    predicates: tuple[SegmentPredicate, ...] = ()
    variation_key: str | None = None
    rollout: RolloutAllocation | None = None
    bucket_by: str = "entity_id"


@dataclass(frozen=True)
class FlagDefinition:
    flag_key: str
    enabled: bool
    variations: tuple[str, ...]
    off_variation: str
    default_variation: str
    prerequisites: tuple[FlagPrerequisite, ...] = ()
    individual_targets: dict[str, str] = field(default_factory=dict)
    targeting_rules: tuple[TargetingRule, ...] = ()
    fallthrough_rollout: RolloutAllocation | None = None
    salt_migration: SaltMigrationConfig | None = None
    fallthrough_bucket_by: str = "entity_id"


@dataclass(frozen=True)
class StickyOverride:
    environment: str
    flag_key: str
    entity_key: str
    variation_key: str
    expires_at_utc: int | None = None
    pinned_salt_version: str | None = None


@dataclass(frozen=True)
class FlagCatalog:
    flags: dict[str, FlagDefinition]
    segments: dict[str, SegmentDefinition] = field(default_factory=dict)
    auto_persist_sticky: bool = False


@dataclass(frozen=True)
class FlagEvalRequest:
    environment: str
    entity_id: str
    timestamp_utc: int
    attributes: dict[str, Any] = field(default_factory=dict)
    force_overrides: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class EvaluationTrace:
    flag_key: str
    environment: str
    reason: str
    matched_rule_id: str | None = None
    salt_used: str | None = None
    bucket: int | None = None
    prereq_chain: tuple[tuple[str, str], ...] = ()
    cycle_detected: bool = False


@dataclass(frozen=True)
class FlagEvalDecision:
    flag_key: str
    variation_key: str
    reason: str
    trace: EvaluationTrace
    digest: str = ""
