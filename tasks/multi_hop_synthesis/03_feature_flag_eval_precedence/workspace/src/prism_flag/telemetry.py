"""Deterministic exposure telemetry and canonical evaluation digest.

Protected telemetry module: all evaluators compute FlagEvalDecision.digest
and emit ExposureEvents via this module.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from .models import EvaluationTrace, FlagEvalDecision, FlagEvalRequest


@dataclass(frozen=True)
class ExposureEvent:
    environment: str
    flag_key: str
    entity_id: str
    timestamp_utc: int
    variation_key: str
    reason: str
    matched_rule_id: str | None
    salt_used: str | None
    bucket: int | None
    prereq_chain: tuple[tuple[str, str], ...]
    cycle_detected: bool
    evaluation_digest: str


def compute_evaluation_digest(
    request: FlagEvalRequest,
    flag_key: str,
    variation_key: str,
    trace: EvaluationTrace,
) -> str:
    """Compute a deterministic SHA-256 digest over canonical evaluation fields."""
    payload = {
        "environment": request.environment,
        "flag_key": flag_key,
        "entity_id": request.entity_id,
        "timestamp_utc": request.timestamp_utc,
        "variation_key": variation_key,
        "reason": trace.reason,
        "matched_rule_id": trace.matched_rule_id,
        "salt_used": trace.salt_used,
        "bucket": trace.bucket,
        "prereq_chain": [list(pair) for pair in trace.prereq_chain],
        "cycle_detected": trace.cycle_detected,
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def build_exposure_event(request: FlagEvalRequest, decision: FlagEvalDecision) -> ExposureEvent:
    """Construct an ExposureEvent with verified SHA-256 evaluation_digest."""
    tr = decision.trace
    expected = compute_evaluation_digest(request, decision.flag_key, decision.variation_key, tr)
    return ExposureEvent(
        environment=request.environment,
        flag_key=decision.flag_key,
        entity_id=request.entity_id,
        timestamp_utc=request.timestamp_utc,
        variation_key=decision.variation_key,
        reason=decision.reason,
        matched_rule_id=tr.matched_rule_id,
        salt_used=tr.salt_used,
        bucket=tr.bucket,
        prereq_chain=tr.prereq_chain,
        cycle_detected=tr.cycle_detected,
        evaluation_digest=expected,
    )
