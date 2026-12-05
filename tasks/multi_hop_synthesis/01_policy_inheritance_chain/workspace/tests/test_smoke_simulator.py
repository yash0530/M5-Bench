"""Smoke tests for loader, static compiler validation, and simulation."""
from __future__ import annotations

from pathlib import Path

from aegis_iam import (
    DecisionEffect,
    Effect,
    PolicyBundle,
    PolicyDocument,
    PolicyStatement,
    Principal,
    RequestContext,
    load_org_tree,
    load_roles_matrix,
)
from aegis_iam.compiler import validate_bundle
from aegis_iam.loader import load_policy_catalog
from aegis_iam.simulator import SimulationCase, diff_policy_bundles, explain_decision, simulate_cases


SPECS_DIR = Path(__file__).resolve().parents[1] / "specs"


def test_smoke_specs_load_validate_and_simulate():
    catalog = load_policy_catalog(SPECS_DIR / "default_policies.json")
    org_tree = load_org_tree(SPECS_DIR / "scp_org_tree.json", scps=catalog["scps"])
    roles = load_roles_matrix(
        SPECS_DIR / "roles_matrix.json",
        policies_by_role=catalog["role_policies"],
    )
    bundle = PolicyBundle(
        roles=roles,
        resource_policies=catalog["resource_policies"],
        org_tree=org_tree,
    )
    findings = validate_bundle(bundle)
    assert not [f for f in findings if f.severity == "ERROR"]

    req = RequestContext(
        principal=Principal("dan", "111122223333", direct_roles=("viewer-base",)),
        action="s3:ListBucket",
        resource="s3:111122223333:us-east-1:analytics",
        timestamp_utc=1_700_000_000,
        attributes={"region": "us-east-1", "tls_encrypted": "true"},
    )
    rows = simulate_cases([SimulationCase("c1", req, DecisionEffect.ALLOW)], bundle)
    assert len(rows) == 1
    assert rows[0].matched_expected is True
    summary = explain_decision(req, bundle)
    assert summary["effect"] == "ALLOW"
    diffs = diff_policy_bundles([SimulationCase("c1", req)], bundle, bundle)
    assert len(diffs) == 1 and not diffs[0].changed

    req_not_res = RequestContext(
        principal=Principal("dan", "111122223333", direct_roles=("analytics-reader",)),
        action="s3:GetObject",
        resource="s3:111122223333:us-east-1:analytics/restricted/payroll.csv",
        timestamp_utc=1_700_000_000,
        attributes={"region": "us-east-1", "tls_encrypted": "true"},
    )
    rows_denied = simulate_cases([SimulationCase("c2", req_not_res, DecisionEffect.DENY)], bundle)
    assert rows_denied[0].matched_expected is True
