"""Pre-deploy flag evaluation diffing and sticky drift auditing.

Protected release-gate module: evaluates catalog changes across cohort
snapshots and verifies sticky-store isolation.
"""
from __future__ import annotations

from dataclasses import dataclass

from .evaluator import evaluate_flag
from .models import FlagCatalog, FlagEvalRequest
from .overrides import StickyOverrideStore


@dataclass(frozen=True)
class FlagDiffEntry:
    flag_key: str
    entity_id: str
    environment: str
    before_variation: str
    after_variation: str
    before_reason: str
    after_reason: str
    changed: bool


def diff_flag_evaluations(
    flag_key: str,
    requests: list[FlagEvalRequest],
    baseline: FlagCatalog,
    candidate: FlagCatalog,
    sticky_store: StickyOverrideStore | None = None,
) -> list[FlagDiffEntry]:
    """Compare flag evaluation outcomes between baseline and candidate catalogs."""
    entries: list[FlagDiffEntry] = []
    for req in requests:
        d0 = evaluate_flag(flag_key, req, baseline, sticky_store)
        d1 = evaluate_flag(flag_key, req, candidate, sticky_store)
        entries.append(
            FlagDiffEntry(
                flag_key=flag_key,
                entity_id=req.entity_id,
                environment=req.environment,
                before_variation=d0.variation_key,
                after_variation=d1.variation_key,
                before_reason=d0.reason,
                after_reason=d1.reason,
                changed=(d0.variation_key != d1.variation_key) or (d0.reason != d1.reason),
            )
        )
    return entries


def detect_cross_env_sticky_leakage(
    flag_key: str,
    entity_id: str,
    timestamp_utc: int,
    catalog: FlagCatalog,
    sticky_store: StickyOverrideStore,
    environments: tuple[str, ...] = ("dev", "staging", "prod"),
) -> dict[str, tuple[str, str]]:
    """Evaluate the same entity across environments to inspect override isolation."""
    out: dict[str, tuple[str, str]] = {}
    for env in environments:
        dec = evaluate_flag(
            flag_key,
            FlagEvalRequest(environment=env, entity_id=entity_id, timestamp_utc=timestamp_utc),
            catalog,
            sticky_store,
        )
        out[env] = (dec.variation_key, dec.reason)
    return out
