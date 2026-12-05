"""Static bundle validation and policy graph compiler for AegisIAM."""
from __future__ import annotations

from dataclasses import dataclass

from .conditions import evaluate_condition
from .errors import ConditionEvaluationError, HierarchyCycleError, OrgTreeError
from .hierarchy import resolve_effective_roles
from .matcher import pattern_specificity
from .models import (
    Effect,
    OrgTree,
    PolicyBundle,
    PolicyDocument,
    PolicyStatement,
    Principal,
    RequestContext,
)


@dataclass(frozen=True)
class ValidationFinding:
    severity: str
    code: str
    location: str
    message: str


def validate_org_tree(org_tree: OrgTree) -> list[ValidationFinding]:
    """Verify that the organization OU tree is acyclic and references valid SCPs."""
    findings: list[ValidationFinding] = []
    for ou_id, ou in sorted(org_tree.ous.items()):
        cur: str | None = ou_id
        seen: set[str] = set()
        while cur is not None:
            if cur in seen:
                raise OrgTreeError(f"cycle detected in OrgTree involving {cur}")
            seen.add(cur)
            if cur not in org_tree.ous:
                raise OrgTreeError(f"missing parent OU {cur}")
            cur = org_tree.ous[cur].parent_ou
        for scp_id in ou.scp_ids:
            if scp_id not in org_tree.scps:
                findings.append(
                    ValidationFinding(
                        severity="ERROR",
                        code="MISSING_SCP",
                        location=f"org_tree.ous.{ou_id}",
                        message=f"referenced SCP {scp_id!r} not found in scps map",
                    )
                )
    for account_id, ou_id in sorted(org_tree.account_ou.items()):
        if ou_id not in org_tree.ous:
            findings.append(
                ValidationFinding(
                    severity="ERROR",
                    code="UNKNOWN_ACCOUNT_OU",
                    location=f"org_tree.account_ou.{account_id}",
                    message=f"account mapped to unknown OU {ou_id!r}",
                )
            )
    return findings


def validate_policy_document(doc: PolicyDocument, *, location: str) -> list[ValidationFinding]:
    """Validate syntax of statements and condition ASTs in a PolicyDocument."""
    findings: list[ValidationFinding] = []
    probe_req = RequestContext(
        principal=Principal("probe", "000000000000"),
        action="iam:GetCallerIdentity",
        resource="iam:000000000000:global:user/probe",
        timestamp_utc=0,
        attributes={},
    )
    seen_ids: set[str] = set()
    for stmt in doc.statements:
        if stmt.statement_id in seen_ids:
            findings.append(
                ValidationFinding(
                    severity="WARN",
                    code="DUPLICATE_STATEMENT_ID",
                    location=f"{location}.{doc.policy_id}",
                    message=f"duplicate statement_id {stmt.statement_id!r}",
                )
            )
        seen_ids.add(stmt.statement_id)
        if not stmt.actions or not stmt.resources:
            findings.append(
                ValidationFinding(
                    severity="ERROR",
                    code="EMPTY_MATCHER",
                    location=f"{location}.{doc.policy_id}.{stmt.statement_id}",
                    message="statement must define at least one action and one resource",
                )
            )
        if stmt.condition is not None:
            try:
                evaluate_condition(stmt.condition, probe_req)
            except ConditionEvaluationError as exc:
                findings.append(
                    ValidationFinding(
                        severity="ERROR",
                        code="INVALID_CONDITION",
                        location=f"{location}.{doc.policy_id}.{stmt.statement_id}",
                        message=str(exc),
                    )
                )
    return findings


def find_shadowed_allows(doc: PolicyDocument) -> list[tuple[PolicyStatement, PolicyStatement]]:
    """Identify unconditional DENY statements that strictly shadow ALLOW statements in the same doc."""
    denies = [s for s in doc.statements if s.effect is Effect.DENY and s.condition is None]
    allows = [s for s in doc.statements if s.effect is Effect.ALLOW]
    shadowed: list[tuple[PolicyStatement, PolicyStatement]] = []
    for a in allows:
        a_max = max((pattern_specificity(r) for r in a.resources), default=(0, 0, 0))
        for d in denies:
            if set(a.actions).issubset(set(d.actions)) and set(a.resources).issubset(set(d.resources)):
                d_max = max((pattern_specificity(r) for r in d.resources), default=(0, 0, 0))
                if d_max >= a_max:
                    shadowed.append((a, d))
                    break
    return shadowed


def validate_bundle(bundle: PolicyBundle) -> list[ValidationFinding]:
    """Run static structural validation across roles, policies, and organization tree."""
    findings: list[ValidationFinding] = []
    for role_id, role_def in sorted(bundle.roles.items()):
        probe = RequestContext(
            principal=Principal("validator", "000000000000", direct_roles=(role_id,)),
            action="iam:Noop",
            resource="iam:000000000000:global:role/validator",
            timestamp_utc=0,
        )
        try:
            resolve_effective_roles(probe, bundle.roles)
        except HierarchyCycleError as exc:
            findings.append(
                ValidationFinding(
                    severity="ERROR",
                    code="ROLE_CYCLE",
                    location=f"roles.{role_id}",
                    message=str(exc),
                )
            )
        for doc in role_def.policies:
            findings.extend(validate_policy_document(doc, location=f"roles.{role_id}"))

    for res_urn, docs in sorted(bundle.resource_policies.items()):
        for doc in docs:
            findings.extend(validate_policy_document(doc, location=f"resource_policies.{res_urn}"))

    if bundle.org_tree is not None:
        findings.extend(validate_org_tree(bundle.org_tree))
        for scp_id, doc in sorted(bundle.org_tree.scps.items()):
            findings.extend(validate_policy_document(doc, location=f"org_tree.scps.{scp_id}"))

    return findings
