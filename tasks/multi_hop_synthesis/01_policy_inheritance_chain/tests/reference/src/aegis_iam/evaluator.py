"""Multi-layer RBAC/ABAC Policy Decision Point (PDP)."""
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
