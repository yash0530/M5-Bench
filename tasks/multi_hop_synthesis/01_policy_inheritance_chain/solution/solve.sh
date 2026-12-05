#!/usr/bin/env bash
# Oracle fix for AegisIAM multi-hop policy inheritance & precedence bugs.
set -euo pipefail
PY="${M5BENCH_PYTHON:-python3}"

"$PY" - <<'PYEOF'
from pathlib import Path

Path("src/aegis_iam/hierarchy.py").write_text(
    '''"""Role DAG traversal and scoped delegation resolution."""
from __future__ import annotations

from collections import deque

from .errors import HierarchyCycleError, UnknownRoleError
from .matcher import pattern_specificity
from .models import UNSATISFIABLE_SCOPE, EffectiveRole, RequestContext, RoleDefinition


def _strip_glob_tail(prefix: str) -> str:
    if prefix.endswith("/**") or prefix.endswith(":**"):
        return prefix[:-2]
    if prefix.endswith("/*") or prefix.endswith(":*"):
        return prefix[:-1]
    if prefix.endswith("**"):
        return prefix[:-2]
    if prefix.endswith("*"):
        return prefix[:-1]
    return prefix


def _prefix_contains(parent: str, child: str) -> bool:
    if parent == child:
        return True
    if parent.endswith((":", "/")):
        return child.startswith(parent)
    return child.startswith(parent + ":") or child.startswith(parent + "/")


def narrow_scope(outer: str | None, inner: str | None) -> str | None:
    """Combine an outer scope constraint with an inner scope constraint."""
    if outer is None:
        return inner
    if inner is None:
        return outer
    if outer == UNSATISFIABLE_SCOPE or inner == UNSATISFIABLE_SCOPE:
        return UNSATISFIABLE_SCOPE
    if outer == inner:
        return outer

    ob = _strip_glob_tail(outer)
    ib = _strip_glob_tail(inner)
    if ob == ib:
        return outer if pattern_specificity(outer) >= pattern_specificity(inner) else inner
    if _prefix_contains(ob, ib):
        return inner
    if _prefix_contains(ib, ob):
        return outer
    return UNSATISFIABLE_SCOPE


def _check_static_cycles(
    role_id: str,
    roles: dict[str, RoleDefinition],
    visiting: list[str],
    visited: set[str],
) -> None:
    if role_id in visiting:
        idx = visiting.index(role_id)
        cycle = " -> ".join(visiting[idx:] + [role_id])
        raise HierarchyCycleError(f"static role cycle detected: {cycle}")
    if role_id in visited:
        return
    if role_id not in roles:
        raise UnknownRoleError(f"unknown role: {role_id}")
    visiting.append(role_id)
    for parent in roles[role_id].parents:
        _check_static_cycles(parent, roles, visiting, visited)
    visiting.pop()
    visited.add(role_id)


def resolve_effective_roles(
    request: RequestContext,
    roles: dict[str, RoleDefinition],
    *,
    max_role_depth: int = 16,
) -> tuple[EffectiveRole, ...]:
    """Resolve all effective roles for the request principal including delegations."""
    visited_cycles: set[str] = set()
    for direct in request.principal.direct_roles:
        _check_static_cycles(direct, roles, [], visited_cycles)
    for grant in request.delegations:
        if grant.grantee_role in roles:
            _check_static_cycles(grant.grantee_role, roles, [], visited_cycles)
        else:
            raise UnknownRoleError(f"unknown delegated role: {grant.grantee_role}")

    queue: deque[tuple[str, int, str | None, tuple[str, ...], int | None]] = deque()
    for direct in request.principal.direct_roles:
        rdef = roles[direct]
        queue.append((direct, 0, rdef.default_scope_prefix, (direct,), None))

    for grant in request.delegations:
        if grant.active_until is not None and request.timestamp_utc > grant.active_until:
            continue
        rdef = roles[grant.grantee_role]
        scope = narrow_scope(grant.scope_prefix, rdef.default_scope_prefix)
        queue.append(
            (
                grant.grantee_role,
                0,
                scope,
                (f"delegation:{grant.grant_id}", grant.grantee_role),
                grant.max_depth,
            )
        )

    best_by_key: dict[tuple[str, str | None], EffectiveRole] = {}

    while queue:
        role_id, depth, scope, path, deleg_remaining = queue.popleft()
        key = (role_id, scope)
        existing = best_by_key.get(key)
        if existing is not None and existing.depth <= depth:
            continue
        best_by_key[key] = EffectiveRole(
            role_id=role_id,
            depth=depth,
            scope_prefix=scope,
            via_path=path,
        )

        if deleg_remaining is not None:
            if deleg_remaining <= 0:
                continue
            next_remaining: int | None = deleg_remaining - 1
        else:
            if depth >= max_role_depth:
                continue
            next_remaining = None

        for parent_id in roles[role_id].parents:
            parent_def = roles[parent_id]
            next_scope = narrow_scope(scope, parent_def.default_scope_prefix)
            queue.append((parent_id, depth + 1, next_scope, path + (parent_id,), next_remaining))

    results = sorted(
        best_by_key.values(),
        key=lambda er: (er.depth, er.role_id, er.scope_prefix or ""),
    )
    return tuple(results)
''',
    encoding="utf-8",
)

Path("src/aegis_iam/matcher.py").write_text(
    '''"""Resource URN and action wildcard matching + specificity ranking."""
from __future__ import annotations

import re

from .errors import InvalidPatternError
from .models import UNSATISFIABLE_SCOPE


def _segment_glob_match(pattern: str, value: str) -> bool:
    parts: list[str] = ["^"]
    for ch in pattern:
        if ch == "*":
            parts.append("[^:/]*")
        elif ch == "?":
            parts.append("[^:/]")
        else:
            parts.append(re.escape(ch))
    parts.append("$")
    return re.match("".join(parts), value) is not None


def match_action(pattern: str, action: str) -> bool:
    """Match an action string against an IAM action pattern."""
    if not pattern or not action:
        raise InvalidPatternError("action pattern and action must be non-empty")
    if pattern in ("*", "*:*"):
        return True
    if ":" not in pattern or ":" not in action:
        raise InvalidPatternError(f"invalid action format: {pattern!r} vs {action!r}")
    pat_svc, pat_verb = pattern.split(":", 1)
    act_svc, act_verb = action.split(":", 1)
    return _segment_glob_match(pat_svc.lower(), act_svc.lower()) and _segment_glob_match(pat_verb, act_verb)


def match_resource(pattern: str, resource: str) -> bool:
    """Match a 4-part resource URN against a segmented wildcard pattern."""
    if not pattern or not resource:
        raise InvalidPatternError("resource pattern and URN must be non-empty")
    if pattern in ("*", "**"):
        return True

    pat_parts = pattern.split(":", 3)
    res_parts = resource.split(":", 3)

    if pat_parts[-1] == "**":
        prefix_len = len(pat_parts) - 1
        if len(res_parts) < prefix_len:
            return False
        return all(_segment_glob_match(pat_parts[i], res_parts[i]) for i in range(prefix_len))

    if len(pat_parts) != 4:
        raise InvalidPatternError(f"resource pattern must have 4 colon segments or trailing ':**': {pattern!r}")
    if len(res_parts) != 4:
        return False

    for i in range(3):
        if not _segment_glob_match(pat_parts[i], res_parts[i]):
            return False

    pat_segs = pat_parts[3].split("/")
    res_segs = res_parts[3].split("/")

    if pat_segs[-1] == "**":
        prefix_segs = pat_segs[:-1]
        if len(res_segs) < len(prefix_segs):
            return False
        return all(_segment_glob_match(p, r) for p, r in zip(prefix_segs, res_segs))

    if len(pat_segs) != len(res_segs):
        return False
    return all(_segment_glob_match(p, r) for p, r in zip(pat_segs, res_segs))


def urn_in_scope(resource: str, scope_prefix: str | None) -> bool:
    """Return True if resource URN falls within the delegation scope_prefix."""
    if scope_prefix is None:
        return True
    if scope_prefix == UNSATISFIABLE_SCOPE:
        return False
    if any(ch in scope_prefix for ch in ("*", "?")):
        return match_resource(scope_prefix, resource)
    if scope_prefix.endswith((":", "/")):
        return resource.startswith(scope_prefix)
    return (
        resource == scope_prefix
        or resource.startswith(scope_prefix + ":")
        or resource.startswith(scope_prefix + "/")
    )


def pattern_specificity(pattern: str) -> tuple[int, int, int]:
    """Score pattern specificity: higher tuple means more specific."""
    double_stars = pattern.count("**")
    stripped = pattern.replace("**", "")
    single_stars = stripped.count("*") + stripped.count("?")
    literal_chars = len(stripped.replace("*", "").replace("?", ""))
    return (literal_chars, -single_stars, -double_stars)
''',
    encoding="utf-8",
)

Path("src/aegis_iam/conditions.py").write_text(
    '''"""Three-valued ABAC condition evaluator."""
from __future__ import annotations

import ipaddress
from typing import Any

from .errors import ConditionEvaluationError
from .models import RequestContext, TruthValue


def _is_valid_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _eval_leaf(cond: dict[str, Any], request: RequestContext) -> TruthValue:
    op = cond.get("op")
    if not op:
        raise ConditionEvaluationError("condition leaf missing 'op'")
    key = cond.get("key")
    expected = cond.get("value")

    if op == "time_window_utc" and not key:
        actual: Any = request.timestamp_utc
    elif key == "timestamp_utc" and "timestamp_utc" not in request.attributes:
        actual = request.timestamp_utc
    else:
        if not key:
            raise ConditionEvaluationError(f"condition leaf for {op!r} missing 'key'")
        actual = request.attributes.get(key)

    if op == "attr_exists":
        exists = key in request.attributes and request.attributes[key] is not None
        want = bool(expected) if expected is not None else True
        return TruthValue.TRUE if (exists == want) else TruthValue.FALSE

    if actual is None:
        return TruthValue.INDETERMINATE

    if op == "string_equals":
        return TruthValue.TRUE if str(actual) == str(expected) else TruthValue.FALSE

    if op == "string_equals_ignore_case":
        return TruthValue.TRUE if str(actual).lower() == str(expected).lower() else TruthValue.FALSE

    if op == "numeric_lte":
        if isinstance(expected, bool) or not _is_valid_number(expected):
            try:
                if isinstance(expected, bool):
                    raise ConditionEvaluationError("numeric_lte expected value cannot be bool")
                exp_num = float(expected)
            except (TypeError, ValueError) as exc:
                raise ConditionEvaluationError(f"invalid numeric_lte expected value: {expected!r}") from exc
        else:
            exp_num = float(expected)
        if isinstance(actual, bool):
            return TruthValue.INDETERMINATE
        try:
            return TruthValue.TRUE if float(actual) <= exp_num else TruthValue.FALSE
        except (TypeError, ValueError):
            return TruthValue.INDETERMINATE

    if op == "numeric_gte":
        if isinstance(expected, bool) or not _is_valid_number(expected):
            try:
                if isinstance(expected, bool):
                    raise ConditionEvaluationError("numeric_gte expected value cannot be bool")
                exp_num = float(expected)
            except (TypeError, ValueError) as exc:
                raise ConditionEvaluationError(f"invalid numeric_gte expected value: {expected!r}") from exc
        else:
            exp_num = float(expected)
        if isinstance(actual, bool):
            return TruthValue.INDETERMINATE
        try:
            return TruthValue.TRUE if float(actual) >= exp_num else TruthValue.FALSE
        except (TypeError, ValueError):
            return TruthValue.INDETERMINATE

    if op == "ip_in_cidr":
        raw_cidrs = [expected] if isinstance(expected, str) else list(expected or ())
        if not raw_cidrs:
            raise ConditionEvaluationError("ip_in_cidr requires at least one CIDR")
        nets = []
        for raw_cidr in raw_cidrs:
            try:
                nets.append(ipaddress.ip_network(str(raw_cidr), strict=False))
            except ValueError as exc:
                raise ConditionEvaluationError(f"invalid CIDR {raw_cidr!r}") from exc
        try:
            addr = ipaddress.ip_address(str(actual))
        except ValueError:
            return TruthValue.INDETERMINATE
        for net in nets:
            if addr.version == net.version and addr in net:
                return TruthValue.TRUE
        return TruthValue.FALSE

    if op == "tag_subset":
        if not isinstance(expected, dict):
            raise ConditionEvaluationError("tag_subset expected value must be a dict")
        if not isinstance(actual, dict):
            return TruthValue.INDETERMINATE
        ok = all(k in actual and actual[k] == v for k, v in expected.items())
        return TruthValue.TRUE if ok else TruthValue.FALSE

    if op == "time_window_utc":
        if not isinstance(expected, dict) or "start" not in expected or "end" not in expected:
            raise ConditionEvaluationError("time_window_utc requires {'start', 'end'}")
        if isinstance(actual, bool):
            return TruthValue.INDETERMINATE
        try:
            ts = int(actual)
            return TruthValue.TRUE if int(expected["start"]) <= ts <= int(expected["end"]) else TruthValue.FALSE
        except (TypeError, ValueError):
            return TruthValue.INDETERMINATE

    if op == "mfa_age_lte":
        if isinstance(expected, bool):
            raise ConditionEvaluationError("mfa_age_lte expected value cannot be bool")
        if not request.mfa_verified:
            return TruthValue.FALSE
        if isinstance(actual, bool):
            return TruthValue.INDETERMINATE
        try:
            age = int(actual)
            return TruthValue.TRUE if 0 <= age <= int(expected) else TruthValue.FALSE
        except (TypeError, ValueError):
            return TruthValue.INDETERMINATE

    raise ConditionEvaluationError(f"unsupported condition operator: {op!r}")


def evaluate_condition(condition: dict[str, Any] | None, request: RequestContext) -> TruthValue:
    """Evaluate a condition tree against RequestContext under Kleene 3-valued logic."""
    if condition is None:
        return TruthValue.TRUE

    if "all_of" in condition:
        items = condition["all_of"]
        if not isinstance(items, list):
            raise ConditionEvaluationError("'all_of' must be a list")
        vals = [evaluate_condition(sub, request) for sub in items]
        if TruthValue.FALSE in vals:
            return TruthValue.FALSE
        if all(v is TruthValue.TRUE for v in vals):
            return TruthValue.TRUE
        return TruthValue.INDETERMINATE

    if "any_of" in condition:
        items = condition["any_of"]
        if not isinstance(items, list):
            raise ConditionEvaluationError("'any_of' must be a list")
        vals = [evaluate_condition(sub, request) for sub in items]
        if TruthValue.TRUE in vals:
            return TruthValue.TRUE
        if all(v is TruthValue.FALSE for v in vals):
            return TruthValue.FALSE
        return TruthValue.INDETERMINATE

    if "not_of" in condition:
        sub = evaluate_condition(condition["not_of"], request)
        if sub is TruthValue.TRUE:
            return TruthValue.FALSE
        if sub is TruthValue.FALSE:
            return TruthValue.TRUE
        return TruthValue.INDETERMINATE

    return _eval_leaf(condition, request)
''',
    encoding="utf-8",
)

Path("src/aegis_iam/evaluator.py").write_text(
    '''"""Multi-layer RBAC/ABAC Policy Decision Point (PDP)."""
from __future__ import annotations

from .audit_log import compute_decision_digest
from .conditions import evaluate_condition
from .errors import OrgTreeError
from .hierarchy import resolve_effective_roles
from .matcher import match_action, match_resource, pattern_specificity, urn_in_scope
from .models import (
    BreakGlassTicket,
    Decision,
    DecisionEffect,
    Effect,
    EvaluationTrace,
    MatchedStatementRecord,
    OrgTree,
    PolicyBundle,
    PolicyDocument,
    PolicyStatement,
    RequestContext,
    TruthValue,
)


def _target_account(resource: str) -> str:
    parts = resource.split(":", 3)
    return parts[1] if len(parts) >= 2 else ""


def _resolve_ou_chain(account_id: str, org_tree: OrgTree | None) -> tuple[str, ...]:
    if org_tree is None or account_id not in org_tree.account_ou:
        return ()
    cur: str | None = org_tree.account_ou[account_id]
    chain: list[str] = []
    seen: set[str] = set()
    while cur is not None:
        if cur in seen:
            raise OrgTreeError(f"cycle in org OU tree at {cur}")
        seen.add(cur)
        if cur not in org_tree.ous:
            raise OrgTreeError(f"missing OU {cur}")
        chain.append(cur)
        cur = org_tree.ous[cur].parent_ou
    chain.reverse()
    return tuple(chain)


def _statement_matches(
    stmt: PolicyStatement,
    request: RequestContext,
    *,
    scope_prefix: str | None,
    abac_fail_closed_deny: bool,
    check_principals: bool = False,
) -> tuple[bool, TruthValue, tuple[int, int, int]]:
    if not urn_in_scope(request.resource, scope_prefix):
        return False, TruthValue.FALSE, (0, 0, 0)

    if check_principals and stmt.principals:
        pid = request.principal.principal_id
        aid = request.principal.account_id
        if pid not in stmt.principals and aid not in stmt.principals and "*" not in stmt.principals:
            return False, TruthValue.FALSE, (0, 0, 0)

    if not any(match_action(act, request.action) for act in stmt.actions):
        return False, TruthValue.FALSE, (0, 0, 0)

    best_spec: tuple[int, int, int] | None = None
    for res_pat in stmt.resources:
        if match_resource(res_pat, request.resource):
            spec = pattern_specificity(res_pat)
            if best_spec is None or spec > best_spec:
                best_spec = spec
    if best_spec is None:
        return False, TruthValue.FALSE, (0, 0, 0)

    if any(match_resource(nr, request.resource) for nr in stmt.not_resources):
        return False, TruthValue.FALSE, (0, 0, 0)

    truth = evaluate_condition(stmt.condition, request)
    if truth is TruthValue.TRUE:
        return True, truth, best_spec
    if truth is TruthValue.INDETERMINATE and stmt.effect is Effect.DENY:
        if stmt.strict_deny or abac_fail_closed_deny:
            return True, truth, best_spec
    return False, truth, best_spec


def _collect_doc_matches(
    layer: str,
    doc: PolicyDocument,
    request: RequestContext,
    *,
    scope_prefix: str | None,
    abac_fail_closed_deny: bool,
    role_id: str | None = None,
    check_principals: bool = False,
) -> list[tuple[PolicyStatement, MatchedStatementRecord, PolicyDocument]]:
    out: list[tuple[PolicyStatement, MatchedStatementRecord, PolicyDocument]] = []
    for stmt in doc.statements:
        matched, truth, spec = _statement_matches(
            stmt,
            request,
            scope_prefix=scope_prefix,
            abac_fail_closed_deny=abac_fail_closed_deny,
            check_principals=check_principals,
        )
        if matched:
            rec = MatchedStatementRecord(
                layer=layer,
                policy_id=doc.policy_id,
                statement_id=stmt.statement_id,
                effect=stmt.effect,
                specificity=spec,
                condition_truth=truth,
                role_id=role_id,
                scope_prefix=scope_prefix,
            )
            out.append((stmt, rec, doc))
    return out


def _exact_action_equal(a: str, b: str) -> bool:
    if ":" not in a or ":" not in b:
        return False
    a_svc, a_verb = a.split(":", 1)
    b_svc, b_verb = b.split(":", 1)
    return a_svc.lower() == b_svc.lower() and a_verb == b_verb


def _validate_break_glass(ticket: BreakGlassTicket | None, request: RequestContext) -> tuple[bool, str | None]:
    if ticket is None:
        return False, None
    if ticket.principal_id != request.principal.principal_id:
        return False, "principal_mismatch"
    if ticket.approver_id == request.principal.principal_id:
        return False, "self_approval_forbidden"
    if request.timestamp_utc > ticket.expires_at_utc:
        return False, "ticket_expired"
    if not request.mfa_verified:
        return False, "mfa_required"
    if "*" in ticket.exact_action or "?" in ticket.exact_action:
        return False, "wildcard_action_forbidden"
    if "*" in ticket.exact_resource or "?" in ticket.exact_resource:
        return False, "wildcard_resource_forbidden"
    if not _exact_action_equal(ticket.exact_action, request.action):
        return False, "action_mismatch"
    if ticket.exact_resource != request.resource:
        return False, "resource_mismatch"
    return True, None


def evaluate_access(request: RequestContext, bundle: PolicyBundle) -> Decision:
    """Evaluate an authorization request across hierarchy, matcher, conditions, and precedence."""
    effective_roles = resolve_effective_roles(request, bundle.roles)
    ou_chain = _resolve_ou_chain(request.principal.account_id, bundle.org_tree)

    matched_tuples: list[tuple[PolicyStatement, MatchedStatementRecord, PolicyDocument]] = []

    for doc in request.principal.inline_policies:
        matched_tuples.extend(
            _collect_doc_matches(
                "inline",
                doc,
                request,
                scope_prefix=None,
                abac_fail_closed_deny=bundle.abac_fail_closed_deny,
            )
        )

    for er in effective_roles:
        rdef = bundle.roles[er.role_id]
        for doc in rdef.policies:
            matched_tuples.extend(
                _collect_doc_matches(
                    "role",
                    doc,
                    request,
                    scope_prefix=er.scope_prefix,
                    abac_fail_closed_deny=bundle.abac_fail_closed_deny,
                    role_id=er.role_id,
                )
            )

    for res_pat in sorted(bundle.resource_policies):
        if match_resource(res_pat, request.resource):
            for doc in bundle.resource_policies[res_pat]:
                matched_tuples.extend(
                    _collect_doc_matches(
                        "resource",
                        doc,
                        request,
                        scope_prefix=None,
                        abac_fail_closed_deny=bundle.abac_fail_closed_deny,
                        check_principals=True,
                    )
                )

    if bundle.org_tree is not None and ou_chain:
        for ou_id in ou_chain:
            ou = bundle.org_tree.ous[ou_id]
            for scp_id in ou.scp_ids:
                scp_doc = bundle.org_tree.scps.get(scp_id)
                if scp_doc is not None:
                    matched_tuples.extend(
                        _collect_doc_matches(
                            f"scp:{ou.ou_id}",
                            scp_doc,
                            request,
                            scope_prefix=None,
                            abac_fail_closed_deny=bundle.abac_fail_closed_deny,
                        )
                    )

    if request.principal.permission_boundary is not None:
        matched_tuples.extend(
            _collect_doc_matches(
                "boundary",
                request.principal.permission_boundary,
                request,
                scope_prefix=None,
                abac_fail_closed_deny=bundle.abac_fail_closed_deny,
            )
        )

    records = tuple(r for _, r, _ in matched_tuples)
    bg_valid, bg_reject_reason = _validate_break_glass(request.break_glass, request)

    def _finish(effect: DecisionEffect, reason: str, *, bg_used: bool = False) -> Decision:
        trace = EvaluationTrace(
            effective_roles=effective_roles,
            ou_chain=ou_chain,
            matched_statements=records,
            break_glass_used=bg_used,
            break_glass_ticket_id=request.break_glass.ticket_id if bg_used and request.break_glass else None,
            rejected_break_glass_reason=bg_reject_reason,
        )
        digest = compute_decision_digest(request, effect, reason, trace)
        return Decision(effect=effect, reason=reason, trace=trace, digest=digest)

    for stmt, rec, _ in matched_tuples:
        if stmt.effect is Effect.DENY and rec.layer == "resource" and stmt.immutable:
            return _finish(DecisionEffect.DENY, "immutable_resource_deny")

    if bg_valid:
        return _finish(DecisionEffect.ALLOW, "break_glass_override", bg_used=True)

    if any(stmt.effect is Effect.DENY for stmt, _, _ in matched_tuples):
        return _finish(DecisionEffect.DENY, "explicit_deny")

    if bundle.org_tree is not None and ou_chain:
        for ou_id in ou_chain:
            ou = bundle.org_tree.ous[ou_id]
            if ou.scp_ids:
                ou_layer = f"scp:{ou_id}"
                if not any(s.effect is Effect.ALLOW and r.layer == ou_layer for s, r, _ in matched_tuples):
                    return _finish(DecisionEffect.DENY, "scp_not_allowed")

    id_allow = any(s.effect is Effect.ALLOW and r.layer in ("inline", "role") for s, r, _ in matched_tuples)
    res_allow_docs = [doc for s, r, doc in matched_tuples if s.effect is Effect.ALLOW and r.layer == "resource"]
    res_allow = bool(res_allow_docs)

    if request.principal.permission_boundary is not None:
        if not any(s.effect is Effect.ALLOW and r.layer == "boundary" for s, r, _ in matched_tuples):
            return _finish(DecisionEffect.DENY, "permission_boundary_denied")

    target_acct = _target_account(request.resource)
    same_account = target_acct in ("", "global", request.principal.account_id)

    if same_account:
        if id_allow or res_allow:
            return _finish(DecisionEffect.ALLOW, "explicit_allow")
    else:
        if (id_allow and res_allow) or any(doc.allow_anonymous_cross_account for doc in res_allow_docs):
            return _finish(DecisionEffect.ALLOW, "explicit_allow")

    return _finish(DecisionEffect.DENY, "implicit_deny")
''',
    encoding="utf-8",
)
PYEOF

cat > tests/test_regression_policy_chain.py <<'PYEOF'
"""Regression tests for multi-hop AegisIAM policy precedence bugs."""
from pathlib import Path

from aegis_iam import (
    BreakGlassTicket,
    DecisionEffect,
    DelegationGrant,
    Effect,
    PolicyBundle,
    PolicyDocument,
    PolicyStatement,
    Principal,
    RequestContext,
    RoleDefinition,
    TruthValue,
    evaluate_access,
    evaluate_condition,
    load_org_tree,
    load_roles_matrix,
    match_action,
    match_resource,
)
from aegis_iam.loader import load_policy_catalog

SPECS_DIR = Path(__file__).resolve().parents[1] / "specs"


def test_delegation_scope_narrowing_and_boundary_expiry():
    catalog = load_policy_catalog(SPECS_DIR / "default_policies.json")
    org_tree = load_org_tree(SPECS_DIR / "scp_org_tree.json", scps=catalog["scps"])
    roles = load_roles_matrix(SPECS_DIR / "roles_matrix.json", policies_by_role=catalog["role_policies"])
    bundle = PolicyBundle(roles=roles, resource_policies=catalog["resource_policies"], org_tree=org_tree)

    grant = DelegationGrant(
        "g-2026",
        "cfo",
        "finance-analyst",
        scope_prefix="s3:111122223333:us-east-1:analytics/2026/*",
        max_depth=1,
        active_until=1_700_000_000,
    )
    p = Principal("eve", "111122223333")
    dec_ok = evaluate_access(
        RequestContext(p, "S3:GetObject", "s3:111122223333:us-east-1:analytics/2026/q1.parquet", 1_700_000_000, attributes={"region": "us-east-1"}, delegations=(grant,)),
        bundle,
    )
    assert dec_ok.effect is DecisionEffect.ALLOW

    dec_out_of_scope = evaluate_access(
        RequestContext(p, "s3:GetObject", "s3:111122223333:us-east-1:analytics/2025/q4.parquet", 1_700_000_000, attributes={"region": "us-east-1"}, delegations=(grant,)),
        bundle,
    )
    assert dec_out_of_scope.effect is DecisionEffect.DENY


def test_urn_wildcards_kleene_fail_closed_and_scp_chain():
    assert match_action("S3:Get*", "s3:GetObject")
    assert not match_resource("s3:111:*:bucket", "s3:111:us-east-1:bucket/key")
    assert match_resource("s3:111:us-east-1:analytics/**", "s3:111:us-east-1:analytics")

    req = RequestContext(Principal("u", "111122223333"), "s3:PutObject", "s3:111122223333:us-east-1:analytics/f", 100)
    assert evaluate_condition({"not_of": {"op": "string_equals", "key": "tls_encrypted", "value": "true"}}, req) is TruthValue.INDETERMINATE

    catalog = load_policy_catalog(SPECS_DIR / "default_policies.json")
    org_tree = load_org_tree(SPECS_DIR / "scp_org_tree.json", scps=catalog["scps"])
    roles = load_roles_matrix(SPECS_DIR / "roles_matrix.json", policies_by_role=catalog["role_policies"])
    bundle = PolicyBundle(roles=roles, resource_policies=catalog["resource_policies"], org_tree=org_tree)

    # Immutable legal hold beats valid break-glass ticket
    p_aud = Principal("aud", "111122223333", direct_roles=("security-auditor",))
    res = "s3:999988887777:us-east-1:audit/2026/events.parquet"
    bg = BreakGlassTicket("bg-1", "aud", "sec", "s3:DeleteObject", res, 1_700_001_000)
    dec = evaluate_access(
        RequestContext(p_aud, "s3:DeleteObject", res, 1_700_000_000, attributes={"region": "us-east-1"}, mfa_verified=True, break_glass=bg),
        bundle,
    )
    assert dec.effect is DecisionEffect.DENY
    assert dec.reason == "immutable_resource_deny"
PYEOF
