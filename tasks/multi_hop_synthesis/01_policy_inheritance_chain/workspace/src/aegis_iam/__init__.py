"""AegisIAM RBAC/ABAC Policy Evaluation Engine."""
from __future__ import annotations

from .audit_log import AuditRecord, build_audit_record, compute_decision_digest
from .conditions import evaluate_condition
from .errors import (
    AegisError,
    ConditionEvaluationError,
    HierarchyCycleError,
    InvalidPatternError,
    OrgTreeError,
    UnknownRoleError,
)
from .evaluator import evaluate_access
from .hierarchy import narrow_scope, resolve_effective_roles
from .loader import load_json_spec, load_org_tree, load_roles_matrix, parse_policy_document
from .matcher import match_action, match_resource, pattern_specificity, urn_in_scope
from .models import (
    UNSATISFIABLE_SCOPE,
    BreakGlassTicket,
    Decision,
    DecisionEffect,
    DelegationGrant,
    Effect,
    EffectiveRole,
    EvaluationTrace,
    MatchedStatementRecord,
    OrgTree,
    OrgUnit,
    PolicyBundle,
    PolicyDocument,
    PolicyStatement,
    Principal,
    RequestContext,
    RoleDefinition,
    TruthValue,
)

__all__ = [
    "AegisError",
    "AuditRecord",
    "BreakGlassTicket",
    "ConditionEvaluationError",
    "Decision",
    "DecisionEffect",
    "DelegationGrant",
    "Effect",
    "EffectiveRole",
    "EvaluationTrace",
    "HierarchyCycleError",
    "InvalidPatternError",
    "MatchedStatementRecord",
    "OrgTree",
    "OrgTreeError",
    "OrgUnit",
    "PolicyBundle",
    "PolicyDocument",
    "PolicyStatement",
    "Principal",
    "RequestContext",
    "RoleDefinition",
    "TruthValue",
    "UNSATISFIABLE_SCOPE",
    "UnknownRoleError",
    "build_audit_record",
    "compute_decision_digest",
    "evaluate_access",
    "evaluate_condition",
    "load_json_spec",
    "load_org_tree",
    "load_roles_matrix",
    "match_action",
    "match_resource",
    "narrow_scope",
    "parse_policy_document",
    "pattern_specificity",
    "resolve_effective_roles",
    "urn_in_scope",
]
