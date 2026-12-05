"""PrismFlag deterministic feature-flag evaluation engine."""
from __future__ import annotations

from .bucketing import allocate_rollout, compute_bucket, resolve_effective_salt
from .errors import InvalidRolloutError, PrismFlagError, SegmentCycleError, UnknownFlagError, UnknownSegmentError
from .evaluator import evaluate_flag
from .loader import load_catalog, load_salt_migrations, load_segments
from .models import (
    BUCKET_SCALE,
    EvaluationTrace,
    FlagCatalog,
    FlagDefinition,
    FlagEvalDecision,
    FlagEvalRequest,
    FlagPrerequisite,
    RolloutAllocation,
    SaltMigrationConfig,
    SegmentDefinition,
    SegmentPredicate,
    SegmentRule,
    StickyOverride,
    TargetingRule,
)
from .overrides import StickyOverrideStore
from .segments import compare_semver, evaluate_predicate, evaluate_segment
from .telemetry import ExposureEvent, build_exposure_event, compute_evaluation_digest

__all__ = [
    "BUCKET_SCALE",
    "EvaluationTrace",
    "ExposureEvent",
    "FlagCatalog",
    "FlagDefinition",
    "FlagEvalDecision",
    "FlagEvalRequest",
    "FlagPrerequisite",
    "InvalidRolloutError",
    "PrismFlagError",
    "RolloutAllocation",
    "SaltMigrationConfig",
    "SegmentCycleError",
    "SegmentDefinition",
    "SegmentPredicate",
    "SegmentRule",
    "StickyOverride",
    "StickyOverrideStore",
    "TargetingRule",
    "UnknownFlagError",
    "UnknownSegmentError",
    "allocate_rollout",
    "build_exposure_event",
    "compare_semver",
    "compute_bucket",
    "compute_evaluation_digest",
    "evaluate_flag",
    "evaluate_predicate",
    "evaluate_segment",
    "load_catalog",
    "load_salt_migrations",
    "load_segments",
    "resolve_effective_salt",
]
