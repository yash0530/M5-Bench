"""Canonical catalog snapshot serializer and environment compatibility checker.

Protected release module: exports deterministic catalog summaries for
SDK bundle distribution.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from .models import FlagCatalog
from .validator import validate_catalog


@dataclass(frozen=True)
class CatalogSnapshotMeta:
    flag_count: int
    segment_count: int
    error_count: int
    catalog_sha256: str


def export_catalog_summary(catalog: FlagCatalog) -> CatalogSnapshotMeta:
    """Compute canonical metadata and SHA-256 checksum for a FlagCatalog."""
    issues = validate_catalog(catalog)
    errors = [i for i in issues if i.severity == "ERROR"]
    canonical = {
        "auto_persist_sticky": catalog.auto_persist_sticky,
        "flags": {
            k: {
                "enabled": f.enabled,
                "variations": list(f.variations),
                "off_variation": f.off_variation,
                "default_variation": f.default_variation,
                "prerequisites": [[p.flag_key, p.required_variation] for p in f.prerequisites],
                "rule_count": len(f.targeting_rules),
            }
            for k, f in sorted(catalog.flags.items())
        },
        "segments": sorted(catalog.segments.keys()),
    }
    raw = json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return CatalogSnapshotMeta(
        flag_count=len(catalog.flags),
        segment_count=len(catalog.segments),
        error_count=len(errors),
        catalog_sha256=hashlib.sha256(raw).hexdigest(),
    )


def verify_catalog_promotion_parity(
    staging: FlagCatalog,
    prod: FlagCatalog,
) -> list[str]:
    """Check structural compatibility when promoting flags from staging to prod."""
    warnings: list[str] = []
    for fk in sorted(set(staging.flags) | set(prod.flags)):
        if fk not in prod.flags:
            warnings.append(f"flag {fk!r} exists in staging but not prod")
            continue
        if fk not in staging.flags:
            warnings.append(f"flag {fk!r} exists in prod but not staging")
            continue
        sf, pf = staging.flags[fk], prod.flags[fk]
        if set(sf.variations) != set(pf.variations):
            warnings.append(f"flag {fk!r} variation set mismatch: {sf.variations} vs {pf.variations}")
        if len(sf.prerequisites) != len(pf.prerequisites):
            warnings.append(f"flag {fk!r} prerequisite count differs")
    return warnings
