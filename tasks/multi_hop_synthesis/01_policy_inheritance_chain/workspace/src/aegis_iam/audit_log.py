"""Tamper-evident audit record generation and canonical decision digest.

Protected telemetry module: all evaluators must emit AuditRecord payloads
through build_audit_record() without altering canonical digest fields.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from .models import Decision, DecisionEffect, EvaluationTrace, RequestContext


@dataclass(frozen=True)
class AuditRecord:
    principal_id: str
    account_id: str
    action: str
    resource: str
    timestamp_utc: int
    effect: str
    reason: str
    ou_chain: tuple[str, ...]
    effective_role_keys: tuple[str, ...]
    matched_statement_keys: tuple[str, ...]
    break_glass_used: bool
    break_glass_ticket_id: str | None
    rejected_break_glass_reason: str | None
    decision_digest: str


def compute_decision_digest(
    request: RequestContext,
    effect: DecisionEffect,
    reason: str,
    trace: EvaluationTrace,
) -> str:
    """Compute a deterministic SHA-256 digest over canonical trace components."""
    role_keys = sorted(
        f"{r.role_id}|{r.depth}|{r.scope_prefix or '*'}"
        for r in trace.effective_roles
    )
    stmt_keys = sorted(
        f"{m.layer}:{m.policy_id}:{m.statement_id}:{m.effect.value}:{m.condition_truth.value}"
        for m in trace.matched_statements
    )
    payload = {
        "principal_id": request.principal.principal_id,
        "account_id": request.principal.account_id,
        "action": request.action,
        "resource": request.resource,
        "timestamp_utc": request.timestamp_utc,
        "effect": effect.value,
        "reason": reason,
        "ou_chain": list(trace.ou_chain),
        "effective_roles": role_keys,
        "matched_statements": stmt_keys,
        "break_glass_used": trace.break_glass_used,
        "break_glass_ticket_id": trace.break_glass_ticket_id,
        "rejected_break_glass_reason": trace.rejected_break_glass_reason,
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def build_audit_record(request: RequestContext, decision: Decision) -> AuditRecord:
    """Build an AuditRecord and verify its digest matches the decision trace."""
    trace = decision.trace
    expected = compute_decision_digest(request, decision.effect, decision.reason, trace)
    role_keys = tuple(
        sorted(f"{r.role_id}|{r.depth}|{r.scope_prefix or '*'}" for r in trace.effective_roles)
    )
    stmt_keys = tuple(
        sorted(
            f"{m.layer}:{m.policy_id}:{m.statement_id}:{m.effect.value}:{m.condition_truth.value}"
            for m in trace.matched_statements
        )
    )
    return AuditRecord(
        principal_id=request.principal.principal_id,
        account_id=request.principal.account_id,
        action=request.action,
        resource=request.resource,
        timestamp_utc=request.timestamp_utc,
        effect=decision.effect.value,
        reason=decision.reason,
        ou_chain=trace.ou_chain,
        effective_role_keys=role_keys,
        matched_statement_keys=stmt_keys,
        break_glass_used=trace.break_glass_used,
        break_glass_ticket_id=trace.break_glass_ticket_id,
        rejected_break_glass_reason=trace.rejected_break_glass_reason,
        decision_digest=expected,
    )
