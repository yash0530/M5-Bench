"""Cohort rollout & exposure distribution simulator for PrismFlag.

Protected analytics module: evaluates flag catalogs over entity cohorts
and collects ExposureEvents and variation histograms.
"""
from __future__ import annotations

from dataclasses import dataclass

from .evaluator import evaluate_flag
from .models import FlagCatalog, FlagEvalDecision, FlagEvalRequest
from .overrides import StickyOverrideStore
from .telemetry import ExposureEvent, build_exposure_event


@dataclass(frozen=True)
class CohortSummary:
    flag_key: str
    total_entities: int
    variation_counts: dict[str, int]
    reason_counts: dict[str, int]
    exposure_events: tuple[ExposureEvent, ...]


def simulate_cohort(
    flag_key: str,
    requests: list[FlagEvalRequest],
    catalog: FlagCatalog,
    sticky_store: StickyOverrideStore | None = None,
) -> CohortSummary:
    """Evaluate a flag across a batch of entity requests and aggregate distributions."""
    var_counts: dict[str, int] = {}
    reason_counts: dict[str, int] = {}
    events: list[ExposureEvent] = []

    for req in requests:
        dec: FlagEvalDecision = evaluate_flag(flag_key, req, catalog, sticky_store)
        var_counts[dec.variation_key] = var_counts.get(dec.variation_key, 0) + 1
        reason_counts[dec.reason] = reason_counts.get(dec.reason, 0) + 1
        events.append(build_exposure_event(req, dec))

    return CohortSummary(
        flag_key=flag_key,
        total_entities=len(requests),
        variation_counts=dict(sorted(var_counts.items())),
        reason_counts=dict(sorted(reason_counts.items())),
        exposure_events=tuple(events),
    )


def compare_salt_drift(
    flag_key: str,
    requests_before: list[FlagEvalRequest],
    requests_after: list[FlagEvalRequest],
    catalog: FlagCatalog,
) -> float:
    """Measure fraction of entities whose variation assignment changes between two request batches."""
    if len(requests_before) != len(requests_after) or not requests_before:
        return 0.0
    changed = 0
    for r0, r1 in zip(requests_before, requests_after):
        d0 = evaluate_flag(flag_key, r0, catalog)
        d1 = evaluate_flag(flag_key, r1, catalog)
        if d0.variation_key != d1.variation_key:
            changed += 1
    return changed / len(requests_before)
