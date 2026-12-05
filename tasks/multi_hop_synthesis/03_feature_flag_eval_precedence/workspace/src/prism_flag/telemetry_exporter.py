"""NDJSON exposure batch formatter and bucketing chi-square uniformity check.

Protected telemetry analytics module: consumes ExposureEvents emitted by
telemetry.py and bucketing.py.
"""
from __future__ import annotations

import json
from dataclasses import asdict

from .bucketing import compute_bucket
from .models import BUCKET_SCALE
from .telemetry import ExposureEvent


def format_exposure_ndjson(events: tuple[ExposureEvent, ...] | list[ExposureEvent]) -> str:
    """Serialize ExposureEvents into deterministic newline-delimited JSON."""
    lines = [
        json.dumps(asdict(ev), sort_keys=True, separators=(",", ":"))
        for ev in events
    ]
    return "\n".join(lines) + ("\n" if lines else "")


def compute_uniformity_chi_square(
    salt: str,
    entity_ids: list[str],
    num_bins: int = 10,
) -> float:
    """Compute Pearson chi-square statistic across equal-width bucket bins."""
    if not entity_ids or num_bins <= 0:
        return 0.0
    bins = [0] * num_bins
    bin_width = BUCKET_SCALE / num_bins
    for eid in entity_ids:
        b = compute_bucket(salt, eid)
        idx = min(num_bins - 1, int(b / bin_width))
        bins[idx] += 1
    expected = len(entity_ids) / num_bins
    return sum(((obs - expected) ** 2) / expected for obs in bins)
