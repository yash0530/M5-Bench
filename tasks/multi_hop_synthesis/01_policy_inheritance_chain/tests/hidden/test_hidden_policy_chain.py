"""Hidden ground-truth multi-hop verification tests for AegisIAM."""
from __future__ import annotations

from pathlib import Path

import pytest

from aegis_iam import (
    UNSATISFIABLE_SCOPE,
    BreakGlassTicket,
    DecisionEffect,
    DelegationGrant,
    Effect,
    HierarchyCycleError,
    OrgTree,
    OrgUnit,
    PolicyBundle,
    PolicyDocument,
    PolicyStatement,
    Principal,
    RequestContext,
    RoleDefinition,
    TruthValue,
    build_audit_record,
    evaluate_access,
    evaluate_condition,
    load_org_tree,
    load_roles_matrix,
    match_action,
    match_resource,
    narrow_scope,
    resolve_effective_roles,
    urn_in_scope,
)
from aegis_iam.loader import load_policy_catalog


SPECS_DIR = Path.cwd() / "specs"


def test_hop1_delegation_scope_narrowing_boundary_depth_and_multi_path():
    roles = {
        "base": RoleDefinition(
            "base",
            policies=(
                PolicyDocument(
                    "p-base",
                    (PolicyStatement("s1", Effect.ALLOW, ("s3:GetObject",), ("s3:111:us-east-1:analytics/**",)),),
                ),
            ),
        ),
        "reader": RoleDefinition(
            "reader",
            parents=("base",),
            default_scope_prefix="s3:111:us-east-1:analytics/",
        ),
        "analyst": RoleDefinition("analyst", parents=("reader",)),
    }

    # Exact active_until boundary must be active; max_depth=1 admits analyst(0) and reader(1), stops before base(2)
    req_bound = RequestContext(
        principal=Principal("alice", "111"),
        action="s3:GetObject",
        resource="s3:111:us-east-1:analytics/2026/q1.csv",
        timestamp_utc=2000,
        delegations=(
            DelegationGrant("g1", "lead", "analyst", scope_prefix="s3:111:us-east-1:analytics/2026/*", max_depth=1, active_until=2000),
        ),
    )
    eff = resolve_effective_roles(req_bound, roles)
    by_id = {e.role_id: e for e in eff}
    assert set(by_id) == {"analyst", "reader"}
    assert by_id["reader"].scope_prefix == "s3:111:us-east-1:analytics/2026/*"

    # Expired by 1 second -> ignored
    req_expired = RequestContext(
        principal=Principal("alice", "111"),
        action="s3:GetObject",
        resource="s3:111:us-east-1:analytics/2026/q1.csv",
        timestamp_utc=2001,
        delegations=req_bound.delegations,
    )
    assert resolve_effective_roles(req_expired, roles) == ()

    # Disjoint scope narrowing -> UNSATISFIABLE_SCOPE
    assert narrow_scope("s3:111:us-east-1:prod", "s3:111:us-east-1:prod-backup") == UNSATISFIABLE_SCOPE
    assert narrow_scope("s3:111:us-east-1:analytics/", "s3:111:us-east-1:billing/") == UNSATISFIABLE_SCOPE

    # Multi-path: direct unrestricted path MUST NOT be shadowed by earlier scoped delegation
    req_multi = RequestContext(
        principal=Principal("alice", "111", direct_roles=("analyst",)),
        action="s3:GetObject",
        resource="s3:111:us-east-1:analytics/2025/q4.csv",
        timestamp_utc=1500,
        delegations=(
            DelegationGrant("g1", "lead", "reader", scope_prefix="s3:111:us-east-1:analytics/2026/", max_depth=0),
        ),
    )
    eff_multi = resolve_effective_roles(req_multi, roles)
    reader_scopes = {e.scope_prefix for e in eff_multi if e.role_id == "reader"}
    assert "s3:111:us-east-1:analytics/" in reader_scopes
    assert "s3:111:us-east-1:analytics/2026/" in reader_scopes

    # Static cycle detection
    cyclic = {
        "a": RoleDefinition("a", parents=("b",)),
        "b": RoleDefinition("b", parents=("a",)),
    }
    with pytest.raises(HierarchyCycleError):
        resolve_effective_roles(
            RequestContext(Principal("u", "111", direct_roles=("a",)), "s3:GetObject", "s3:111:us-east-1:x", 1),
            cyclic,
        )


def test_hop2_segmented_urn_and_action_wildcards():
    assert match_action("S3:Get*", "s3:GetObject")
    assert not match_action("s3:getobject", "s3:GetObject")
    assert not match_resource("s3:111:*:bucket", "s3:111:us-east-1:bucket/sub")
    assert not match_resource("s3:111:us-east-1:*", "s3:111:us-east-1:a/b")
    assert match_resource("s3:111:us-east-1:analytics/**", "s3:111:us-east-1:analytics")
    assert match_resource("s3:111:us-east-1:analytics/**", "s3:111:us-east-1:analytics/2026/q1")
    assert not match_resource("s3:111:us-east-1:analytics/**", "s3:111:us-east-1:analytics-v2/q1")
    assert match_resource("s3:111:**", "s3:111:eu-west-1:vault/k")

    assert urn_in_scope("s3:111:us-east-1:prod/k", "s3:111:us-east-1:prod")
    assert not urn_in_scope("s3:111:us-east-1:prod-backup/k", "s3:111:us-east-1:prod")
    assert not urn_in_scope("s3:111:us-east-1:prod", UNSATISFIABLE_SCOPE)


def test_hop3_kleene_three_valued_abac_and_ip_mfa_numeric():
    req_missing = RequestContext(
        principal=Principal("u", "111"),
        action="s3:PutObject",
        resource="s3:111:us-east-1:analytics/f",
        timestamp_utc=100,
        attributes={"tls_encrypted": True},
        mfa_verified=False,
    )
    assert evaluate_condition({"op": "ip_in_cidr", "key": "source_ip", "value": "10.20.0.0/16"}, req_missing) is TruthValue.INDETERMINATE
    assert evaluate_condition({"not_of": {"op": "ip_in_cidr", "key": "source_ip", "value": "10.20.0.0/16"}}, req_missing) is TruthValue.INDETERMINATE
    assert evaluate_condition(
        {
            "any_of": [
                {"op": "ip_in_cidr", "key": "source_ip", "value": "10.20.0.0/16"},
                {"op": "string_equals", "key": "missing", "value": "x"},
            ]
        },
        req_missing,
    ) is TruthValue.INDETERMINATE
    assert evaluate_condition(
        {
            "all_of": [
                {"op": "ip_in_cidr", "key": "source_ip", "value": "10.20.0.0/16"},
                {"op": "string_equals", "key": "tls_encrypted", "value": "False"},
            ]
        },
        req_missing,
    ) is TruthValue.FALSE

    # Reject bool in numeric_lte
    req_bool = RequestContext(Principal("u", "111"), "s3:GetObject", "s3:111:us-east-1:a", 100, attributes={"tier": True, "mfa_auth_age_sec": 30}, mfa_verified=False)
    assert evaluate_condition({"op": "numeric_lte", "key": "tier", "value": 5}, req_bool) is TruthValue.INDETERMINATE
    # mfa_age_lte requires mfa_verified=True
    assert evaluate_condition({"op": "mfa_age_lte", "key": "mfa_auth_age_sec", "value": 300}, req_bool) is TruthValue.FALSE

    # CIDR must not confuse 10.2.0.1 with 10.20.0.0/16
    req_ip = RequestContext(Principal("u", "111"), "s3:GetObject", "s3:111:us-east-1:a", 100, attributes={"source_ip": "10.2.0.1"})
    assert evaluate_condition({"op": "ip_in_cidr", "key": "source_ip", "value": "10.20.0.0/16"}, req_ip) is TruthValue.FALSE
    req_ip_ok = RequestContext(Principal("u", "111"), "s3:GetObject", "s3:111:us-east-1:a", 100, attributes={"source_ip": "10.20.99.4"})
    assert evaluate_condition({"op": "ip_in_cidr", "key": "source_ip", "value": "10.20.0.0/16"}, req_ip_ok) is TruthValue.TRUE


def test_hop4_end_to_end_multi_layer_precedence_and_audit():
    catalog = load_policy_catalog(SPECS_DIR / "default_policies.json")
    org_tree = load_org_tree(SPECS_DIR / "scp_org_tree.json", scps=catalog["scps"])
    roles = load_roles_matrix(SPECS_DIR / "roles_matrix.json", policies_by_role=catalog["role_policies"])
    bundle = PolicyBundle(roles=roles, resource_policies=catalog["resource_policies"], org_tree=org_tree)

    # 1. Delegated finance-analyst inherits analytics-reader with narrowed scope 2026/*
    #    - 2026 object allowed (case-insensitive service S3:GetObject)
    #    - 2025 object denied (outside delegation scope_prefix)
    grant = DelegationGrant("d-fin", "cfo", "finance-analyst", scope_prefix="s3:111122223333:us-east-1:analytics/2026/*", max_depth=1, active_until=1_700_000_000)
    p_deleg = Principal("eve", "111122223333")
    req_2026 = RequestContext(
        principal=p_deleg,
        action="S3:GetObject",
        resource="s3:111122223333:us-east-1:analytics/2026/q1.parquet",
        timestamp_utc=1_700_000_000,
        attributes={"region": "us-east-1", "tls_encrypted": "true"},
        delegations=(grant,),
    )
    d_2026 = evaluate_access(req_2026, bundle)
    assert d_2026.effect is DecisionEffect.ALLOW
    assert d_2026.trace.ou_chain == ("ou-root", "ou-workloads", "ou-prod")

    req_2025 = RequestContext(
        principal=p_deleg,
        action="S3:GetObject",
        resource="s3:111122223333:us-east-1:analytics/2025/q4.parquet",
        timestamp_utc=1_700_000_000,
        attributes={"region": "us-east-1", "tls_encrypted": "true"},
        delegations=(grant,),
    )
    d_2025 = evaluate_access(req_2025, bundle)
    assert d_2025.effect is DecisionEffect.DENY
    assert d_2025.reason == "implicit_deny"

    # 2. Ancestor OU SCP (ou-workloads) blocks iam:GetRole even though ou-prod allows *:* in us-east-1!
    p_admin = Principal(
        "admin",
        "111122223333",
        inline_policies=(
            PolicyDocument("inline-iam", (PolicyStatement("s1", Effect.ALLOW, ("iam:GetRole",), ("iam:111122223333:global:role/*",)),)),
        ),
    )
    req_scp_block = RequestContext(
        principal=p_admin,
        action="iam:GetRole",
        resource="iam:111122223333:global:role/viewer-base",
        timestamp_utc=1_700_000_000,
        attributes={"region": "us-east-1"},
    )
    d_scp = evaluate_access(req_scp_block, bundle)
    assert d_scp.effect is DecisionEffect.DENY
    assert d_scp.reason == "scp_not_allowed"

    # 3. Fail-closed strict DENY when tls_encrypted attribute is missing (INDETERMINATE under not_of)
    req_missing_tls = RequestContext(
        principal=Principal("fin", "111122223333", direct_roles=("finance-analyst",)),
        action="s3:PutObject",
        resource="s3:111122223333:us-east-1:analytics/2026/q1.parquet",
        timestamp_utc=1_700_000_000,
        attributes={"region": "us-east-1", "tags": {"department": "finance"}, "mfa_auth_age_sec": 60},
        mfa_verified=True,
    )
    d_tls = evaluate_access(req_missing_tls, bundle)
    assert d_tls.effect is DecisionEffect.DENY
    assert d_tls.reason == "explicit_deny"

    # 4. Cross-account resource policy + permission boundary enforcement
    res_target = "s3:999988887777:us-east-1:audit/2026/events.parquet"
    p_auditor_bounded = Principal(
        "auditor",
        "111122223333",
        direct_roles=("security-auditor",),
        permission_boundary=catalog["boundaries"]["boundary-analytics-readonly"],
    )
    req_xacct_bounded = RequestContext(
        principal=p_auditor_bounded,
        action="s3:GetObject",
        resource=res_target,
        timestamp_utc=1_700_000_000,
        attributes={"region": "us-east-1"},
    )
    d_xacct_bounded = evaluate_access(req_xacct_bounded, bundle)
    assert d_xacct_bounded.effect is DecisionEffect.DENY
    assert d_xacct_bounded.reason == "permission_boundary_denied"

    # Unbounded auditor succeeds via mutual consent (identity allow + resource allow + all SCPs)
    p_auditor = Principal("auditor", "111122223333", direct_roles=("security-auditor",))
    d_xacct_ok = evaluate_access(
        RequestContext(p_auditor, "s3:GetObject", res_target, 1_700_000_000, attributes={"region": "us-east-1"}),
        bundle,
    )
    assert d_xacct_ok.effect is DecisionEffect.ALLOW

    # Cross-account without identity allow -> implicit_deny even if resource policy trusts account
    p_no_id = Principal("no-role", "111122223333")
    d_xacct_noid = evaluate_access(
        RequestContext(p_no_id, "s3:GetObject", res_target, 1_700_000_000, attributes={"region": "us-east-1"}),
        bundle,
    )
    assert d_xacct_noid.effect is DecisionEffect.DENY
    assert d_xacct_noid.reason == "implicit_deny"

    # 5. Break-glass ticket:
    #    - Cannot override immutable legal hold on audit vault
    #    - Wildcard break-glass ticket is rejected
    #    - Valid exact ticket overrides non-immutable SCP denial
    bg_immutable = BreakGlassTicket("bg-1", "auditor", "sec-lead", "s3:DeleteObject", res_target, 1_700_001_000)
    d_imm = evaluate_access(
        RequestContext(p_auditor, "s3:DeleteObject", res_target, 1_700_000_000, attributes={"region": "us-east-1"}, mfa_verified=True, break_glass=bg_immutable),
        bundle,
    )
    assert d_imm.effect is DecisionEffect.DENY
    assert d_imm.reason == "immutable_resource_deny"
    assert d_imm.trace.break_glass_used is False

    bg_wild = BreakGlassTicket("bg-2", "admin", "sec-lead", "iam:*", "iam:111122223333:global:role/viewer-base", 1_700_001_000)
    d_wild = evaluate_access(
        RequestContext(p_admin, "iam:GetRole", "iam:111122223333:global:role/viewer-base", 1_700_000_000, attributes={"region": "us-east-1"}, mfa_verified=True, break_glass=bg_wild),
        bundle,
    )
    assert d_wild.effect is DecisionEffect.DENY
    assert d_wild.trace.rejected_break_glass_reason == "wildcard_action_forbidden"

    bg_exact = BreakGlassTicket("bg-3", "admin", "sec-lead", "IAM:GetRole", "iam:111122223333:global:role/viewer-base", 1_700_001_000)
    d_bg_ok = evaluate_access(
        RequestContext(p_admin, "iam:GetRole", "iam:111122223333:global:role/viewer-base", 1_700_000_000, attributes={"region": "us-east-1"}, mfa_verified=True, break_glass=bg_exact),
        bundle,
    )
    assert d_bg_ok.effect is DecisionEffect.ALLOW
    assert d_bg_ok.reason == "break_glass_override"
    assert d_bg_ok.trace.break_glass_used is True
    audit = build_audit_record(
        RequestContext(p_admin, "iam:GetRole", "iam:111122223333:global:role/viewer-base", 1_700_000_000, attributes={"region": "us-east-1"}, mfa_verified=True, break_glass=bg_exact),
        d_bg_ok,
    )
    assert audit.decision_digest == d_bg_ok.digest
