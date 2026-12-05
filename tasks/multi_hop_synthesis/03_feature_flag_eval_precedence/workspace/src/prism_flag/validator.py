"""Static catalog and segment DAG validation for PrismFlag.

Protected validation module: performs structural checks across segments,
rollouts, and prerequisite graphs.
"""
from __future__ import annotations

from dataclasses import dataclass

from .errors import SegmentCycleError, UnknownSegmentError
from .models import BUCKET_SCALE, FlagCatalog


@dataclass(frozen=True)
class CatalogIssue:
    severity: str
    code: str
    location: str
    message: str


def validate_segment_dag(catalog: FlagCatalog) -> list[CatalogIssue]:
    """Verify segment references exist and contain no cycles."""
    issues: list[CatalogIssue] = []
    visiting: set[str] = set()
    visited: set[str] = set()

    def dfs(seg_id: str) -> None:
        if seg_id in visiting:
            raise SegmentCycleError(f"cycle involving segment {seg_id!r}")
        if seg_id in visited:
            return
        if seg_id not in catalog.segments:
            raise UnknownSegmentError(f"unknown segment {seg_id!r}")
        visiting.add(seg_id)
        seg = catalog.segments[seg_id]
        for child in (*seg.include_segments, *seg.exclude_segments):
            dfs(child)
        visiting.remove(seg_id)
        visited.add(seg_id)

    for sid in sorted(catalog.segments):
        try:
            dfs(sid)
        except (SegmentCycleError, UnknownSegmentError) as exc:
            issues.append(CatalogIssue("ERROR", "SEGMENT_GRAPH_ERROR", f"segments.{sid}", str(exc)))
    return issues


def validate_catalog(catalog: FlagCatalog) -> list[CatalogIssue]:
    """Validate all flags, variations, rollout weights, and segment graphs."""
    issues = validate_segment_dag(catalog)
    for fk, flag in sorted(catalog.flags.items()):
        vset = set(flag.variations)
        if flag.off_variation not in vset:
            issues.append(CatalogIssue("ERROR", "INVALID_OFF_VAR", f"flags.{fk}", f"{flag.off_variation!r} not in variations"))
        if flag.default_variation not in vset:
            issues.append(CatalogIssue("ERROR", "INVALID_DEFAULT_VAR", f"flags.{fk}", f"{flag.default_variation!r} not in variations"))
        for prereq in flag.prerequisites:
            if prereq.flag_key not in catalog.flags:
                issues.append(CatalogIssue("ERROR", "MISSING_PREREQ", f"flags.{fk}", f"missing prerequisite {prereq.flag_key!r}"))
        for rule in flag.targeting_rules:
            for sid in rule.segment_ids:
                if sid not in catalog.segments:
                    issues.append(CatalogIssue("ERROR", "UNKNOWN_SEGMENT", f"flags.{fk}.{rule.rule_id}", f"unknown segment {sid!r}"))
            if rule.rollout is not None:
                total = sum(w for _, w in rule.rollout.weights)
                if total > BUCKET_SCALE or any(w < 0 for _, w in rule.rollout.weights):
                    issues.append(CatalogIssue("ERROR", "INVALID_ROLLOUT_WEIGHTS", f"flags.{fk}.{rule.rule_id}", f"invalid total weight {total}"))
        if flag.fallthrough_rollout is not None:
            total = sum(w for _, w in flag.fallthrough_rollout.weights)
            if total > BUCKET_SCALE or any(w < 0 for _, w in flag.fallthrough_rollout.weights):
                issues.append(CatalogIssue("ERROR", "INVALID_ROLLOUT_WEIGHTS", f"flags.{fk}.fallthrough", f"invalid total weight {total}"))
    return issues
