"""JSON catalog and spec loaders for PrismFlag."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .models import (
    FlagCatalog,
    FlagDefinition,
    FlagPrerequisite,
    RolloutAllocation,
    SaltMigrationConfig,
    SegmentDefinition,
    SegmentPredicate,
    SegmentRule,
    TargetingRule,
)


def _parse_predicate(raw: dict[str, Any]) -> SegmentPredicate:
    return SegmentPredicate(
        op=str(raw["op"]),
        attribute=str(raw["attribute"]),
        value=raw.get("value"),
        allow_missing=bool(raw.get("allow_missing", False)),
    )


def _parse_rollout(raw: dict[str, Any] | None) -> RolloutAllocation | None:
    if raw is None:
        return None
    weights = tuple((str(v), int(w)) for v, w in raw.get("weights", ()))
    return RolloutAllocation(
        weights=weights,
        fallback_variation=str(raw["fallback_variation"]),
    )


def load_salt_migrations(path: str | Path) -> dict[str, SaltMigrationConfig]:
    """Load SaltMigrationConfig map from specs/rollout_salts.json."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    out: dict[str, SaltMigrationConfig] = {}
    for key, entry in raw.get("salt_migrations", {}).items():
        out[key] = SaltMigrationConfig(
            old_salt=str(entry["old_salt"]),
            new_salt=str(entry["new_salt"]),
            phase=str(entry.get("phase", "LEGACY")),
            migration_cutoff_ts=int(entry["migration_cutoff_ts"]) if entry.get("migration_cutoff_ts") is not None else None,
            preserve_exposed_cohort=bool(entry.get("preserve_exposed_cohort", True)),
            exposed_rollout_pct=int(entry.get("exposed_rollout_pct", 0)),
            honor_sticky_after_cutover=bool(entry.get("honor_sticky_after_cutover", True)),
        )
    return out


def load_segments(path: str | Path) -> dict[str, SegmentDefinition]:
    """Load SegmentDefinition map from specs/segments.json."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    out: dict[str, SegmentDefinition] = {}
    for seg_id, entry in raw.get("segments", {}).items():
        rules = tuple(
            SegmentRule(
                rule_id=str(r["rule_id"]),
                predicates=tuple(_parse_predicate(p) for p in r.get("predicates", ())),
            )
            for r in entry.get("rules", ())
        )
        out[seg_id] = SegmentDefinition(
            segment_id=seg_id,
            included_ids=tuple(str(x) for x in entry.get("included_ids", ())),
            excluded_ids=tuple(str(x) for x in entry.get("excluded_ids", ())),
            include_segments=tuple(str(x) for x in entry.get("include_segments", ())),
            exclude_segments=tuple(str(x) for x in entry.get("exclude_segments", ())),
            include_mode=str(entry.get("include_mode", "ANY")),
            rules=rules,
        )
    return out


def load_catalog(specs_dir: str | Path) -> FlagCatalog:
    """Load complete FlagCatalog from a specs directory."""
    d = Path(specs_dir)
    salts = load_salt_migrations(d / "rollout_salts.json")
    segments = load_segments(d / "segments.json")
    raw = json.loads((d / "flags_catalog.json").read_text(encoding="utf-8"))
    flags: dict[str, FlagDefinition] = {}
    for fk, entry in raw.get("flags", {}).items():
        salt_ref = entry.get("salt_migration")
        salt_cfg = salts[salt_ref] if isinstance(salt_ref, str) else None
        prereqs = tuple(
            FlagPrerequisite(flag_key=str(p["flag_key"]), required_variation=str(p["required_variation"]))
            for p in entry.get("prerequisites", ())
        )
        rules = tuple(
            TargetingRule(
                rule_id=str(r["rule_id"]),
                segment_ids=tuple(str(s) for s in r.get("segment_ids", ())),
                predicates=tuple(_parse_predicate(p) for p in r.get("predicates", ())),
                variation_key=str(r["variation_key"]) if r.get("variation_key") is not None else None,
                rollout=_parse_rollout(r.get("rollout")),
                bucket_by=str(r.get("bucket_by", "entity_id")),
            )
            for r in entry.get("targeting_rules", ())
        )
        flags[fk] = FlagDefinition(
            flag_key=fk,
            enabled=bool(entry["enabled"]),
            variations=tuple(str(v) for v in entry["variations"]),
            off_variation=str(entry["off_variation"]),
            default_variation=str(entry["default_variation"]),
            prerequisites=prereqs,
            individual_targets=dict(entry.get("individual_targets", {})),
            targeting_rules=rules,
            fallthrough_rollout=_parse_rollout(entry.get("fallthrough_rollout")),
            salt_migration=salt_cfg,
            fallthrough_bucket_by=str(entry.get("fallthrough_bucket_by", "entity_id")),
        )
    return FlagCatalog(
        flags=flags,
        segments=segments,
        auto_persist_sticky=bool(raw.get("auto_persist_sticky", False)),
    )
