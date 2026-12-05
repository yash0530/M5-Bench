"""Batch policy simulation and compliance diffing utilities for AegisIAM."""
from __future__ import annotations

from dataclasses import dataclass

from .audit_log import AuditRecord, build_audit_record
from .evaluator import evaluate_access
from .models import DecisionEffect, PolicyBundle, RequestContext


@dataclass(frozen=True)
class SimulationCase:
    case_id: str
    request: RequestContext
    expected_effect: DecisionEffect | None = None


@dataclass(frozen=True)
class SimulationRow:
    case_id: str
    effect: DecisionEffect
    reason: str
    ou_chain: tuple[str, ...]
    effective_roles: tuple[str, ...]
    matched_count: int
    break_glass_used: bool
    audit: AuditRecord
    matched_expected: bool | None = None


@dataclass(frozen=True)
class BundleDiffEntry:
    case_id: str
    before_effect: DecisionEffect
    after_effect: DecisionEffect
    before_reason: str
    after_reason: str
    changed: bool


def simulate_cases(cases: list[SimulationCase], bundle: PolicyBundle) -> list[SimulationRow]:
    """Evaluate a list of authorization simulation cases deterministically."""
    rows: list[SimulationRow] = []
    for case in cases:
        dec = evaluate_access(case.request, bundle)
        audit = build_audit_record(case.request, dec)
        matched_expected = (
            None if case.expected_effect is None else (dec.effect is case.expected_effect)
        )
        rows.append(
            SimulationRow(
                case_id=case.case_id,
                effect=dec.effect,
                reason=dec.reason,
                ou_chain=dec.trace.ou_chain,
                effective_roles=tuple(r.role_id for r in dec.trace.effective_roles),
                matched_count=len(dec.trace.matched_statements),
                break_glass_used=dec.trace.break_glass_used,
                audit=audit,
                matched_expected=matched_expected,
            )
        )
    return rows


def diff_policy_bundles(
    cases: list[SimulationCase],
    baseline: PolicyBundle,
    candidate: PolicyBundle,
) -> list[BundleDiffEntry]:
    """Compare authorization outcomes across two PolicyBundles for change-impact review."""
    entries: list[BundleDiffEntry] = []
    for case in cases:
        d0 = evaluate_access(case.request, baseline)
        d1 = evaluate_access(case.request, candidate)
        entries.append(
            BundleDiffEntry(
                case_id=case.case_id,
                before_effect=d0.effect,
                after_effect=d1.effect,
                before_reason=d0.reason,
                after_reason=d1.reason,
                changed=(d0.effect is not d1.effect) or (d0.reason != d1.reason),
            )
        )
    return entries


def explain_decision(request: RequestContext, bundle: PolicyBundle) -> dict[str, object]:
    """Return a structured explanation summary suitable for CLI or audit dashboards."""
    dec = evaluate_access(request, bundle)
    audit = build_audit_record(request, dec)
    return {
        "effect": dec.effect.value,
        "reason": dec.reason,
        "digest": dec.digest,
        "ou_chain": list(dec.trace.ou_chain),
        "effective_roles": [
            {
                "role_id": er.role_id,
                "depth": er.depth,
                "scope_prefix": er.scope_prefix,
                "via_path": list(er.via_path),
            }
            for er in dec.trace.effective_roles
        ],
        "matched_statements": [
            {
                "layer": m.layer,
                "policy_id": m.policy_id,
                "statement_id": m.statement_id,
                "effect": m.effect.value,
                "condition_truth": m.condition_truth.value,
                "specificity": list(m.specificity),
            }
            for m in dec.trace.matched_statements
        ],
        "break_glass_used": dec.trace.break_glass_used,
        "rejected_break_glass_reason": dec.trace.rejected_break_glass_reason,
        "audit_digest": audit.decision_digest,
    }
