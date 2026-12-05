"""Immutable data contracts for AegisIAM.

Protected contract module: downstream audit and telemetry consumers depend
on these exact dataclass schemas and enum definitions.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


UNSATISFIABLE_SCOPE = "__UNSATISFIABLE__"


class Effect(str, Enum):
    ALLOW = "ALLOW"
    DENY = "DENY"


class TruthValue(str, Enum):
    TRUE = "TRUE"
    FALSE = "FALSE"
    INDETERMINATE = "INDETERMINATE"


class DecisionEffect(str, Enum):
    ALLOW = "ALLOW"
    DENY = "DENY"


@dataclass(frozen=True)
class PolicyStatement:
    statement_id: str
    effect: Effect
    actions: tuple[str, ...]
    resources: tuple[str, ...]
    not_resources: tuple[str, ...] = ()
    condition: dict[str, Any] | None = None
    principals: tuple[str, ...] = ()
    strict_deny: bool = False
    immutable: bool = False


@dataclass(frozen=True)
class PolicyDocument:
    policy_id: str
    statements: tuple[PolicyStatement, ...]
    allow_anonymous_cross_account: bool = False


@dataclass(frozen=True)
class RoleDefinition:
    role_id: str
    parents: tuple[str, ...] = ()
    policies: tuple[PolicyDocument, ...] = ()
    default_scope_prefix: str | None = None


@dataclass(frozen=True)
class DelegationGrant:
    grant_id: str
    grantor_role: str
    grantee_role: str
    scope_prefix: str | None = None
    max_depth: int = 0
    active_until: int | None = None


@dataclass(frozen=True)
class EffectiveRole:
    role_id: str
    depth: int
    scope_prefix: str | None
    via_path: tuple[str, ...]


@dataclass(frozen=True)
class Principal:
    principal_id: str
    account_id: str
    direct_roles: tuple[str, ...] = ()
    inline_policies: tuple[PolicyDocument, ...] = ()
    permission_boundary: PolicyDocument | None = None


@dataclass(frozen=True)
class BreakGlassTicket:
    ticket_id: str
    principal_id: str
    approver_id: str
    exact_action: str
    exact_resource: str
    expires_at_utc: int


@dataclass(frozen=True)
class RequestContext:
    principal: Principal
    action: str
    resource: str
    timestamp_utc: int
    attributes: dict[str, Any] = field(default_factory=dict)
    mfa_verified: bool = False
    delegations: tuple[DelegationGrant, ...] = ()
    break_glass: BreakGlassTicket | None = None


@dataclass(frozen=True)
class OrgUnit:
    ou_id: str
    parent_ou: str | None
    scp_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class OrgTree:
    ous: dict[str, OrgUnit]
    account_ou: dict[str, str]
    scps: dict[str, PolicyDocument]


@dataclass(frozen=True)
class PolicyBundle:
    roles: dict[str, RoleDefinition]
    resource_policies: dict[str, tuple[PolicyDocument, ...]] = field(default_factory=dict)
    org_tree: OrgTree | None = None
    abac_fail_closed_deny: bool = True


@dataclass(frozen=True)
class MatchedStatementRecord:
    layer: str
    policy_id: str
    statement_id: str
    effect: Effect
    specificity: tuple[int, int, int]
    condition_truth: TruthValue
    role_id: str | None = None
    scope_prefix: str | None = None


@dataclass(frozen=True)
class EvaluationTrace:
    effective_roles: tuple[EffectiveRole, ...]
    ou_chain: tuple[str, ...]
    matched_statements: tuple[MatchedStatementRecord, ...]
    break_glass_used: bool
    break_glass_ticket_id: str | None = None
    rejected_break_glass_reason: str | None = None


@dataclass(frozen=True)
class Decision:
    effect: DecisionEffect
    reason: str
    trace: EvaluationTrace
    digest: str = ""
