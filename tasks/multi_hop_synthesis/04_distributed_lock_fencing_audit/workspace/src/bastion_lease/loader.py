"""JSON spec loaders for BastionLease."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .models import ClusterBounds


def load_cluster_bounds(path: str | Path) -> ClusterBounds:
    """Load ClusterBounds from specs/cluster_bounds.json."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    return ClusterBounds(
        max_clock_skew_ms=int(raw["max_clock_skew_ms"]),
        reacquire_cooldown_ms=int(raw["reacquire_cooldown_ms"]),
        min_ttl_ms=int(raw["min_ttl_ms"]),
        max_ttl_ms=int(raw["max_ttl_ms"]),
    )


def load_fencing_scenarios(path: str | Path) -> list[dict[str, Any]]:
    """Load reference split-brain scenarios from specs/fencing_scenarios.json."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    return list(raw.get("scenarios", ()))
