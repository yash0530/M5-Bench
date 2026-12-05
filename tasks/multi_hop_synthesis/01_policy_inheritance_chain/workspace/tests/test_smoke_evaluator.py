"""Smoke tests for happy-path policy evaluation."""
from __future__ import annotations

from aegis_iam import (
    DecisionEffect,
    Effect,
    PolicyBundle,
    PolicyDocument,
    PolicyStatement,
    Principal,
    RequestContext,
    RoleDefinition,
    build_audit_record,
    evaluate_access,
)


def test_smoke_happy_path_allow_and_explicit_deny():
    allow_doc = PolicyDocument(
        "pol-read",
        (
            PolicyStatement(
                "s1",
                Effect.ALLOW,
                actions=("s3:GetObject",),
                resources=("s3:111122223333:us-east-1:analytics/*",),
                condition={"op": "string_equals", "key": "env", "value": "prod"},
            ),
        ),
    )
    deny_doc = PolicyDocument(
        "pol-deny-write",
        (
            PolicyStatement(
                "d1",
                Effect.DENY,
                actions=("s3:PutObject",),
                resources=("s3:111122223333:us-east-1:analytics/*",),
            ),
        ),
    )
    bundle = PolicyBundle(
        roles={
            "reader": RoleDefinition("reader", policies=(allow_doc, deny_doc)),
        }
    )
    req_ok = RequestContext(
        principal=Principal("bob", "111122223333", direct_roles=("reader",)),
        action="s3:GetObject",
        resource="s3:111122223333:us-east-1:analytics/summary.csv",
        timestamp_utc=1_700_000_000,
        attributes={"env": "prod"},
    )
    dec = evaluate_access(req_ok, bundle)
    assert dec.effect is DecisionEffect.ALLOW
    audit = build_audit_record(req_ok, dec)
    assert audit.decision_digest == dec.digest

    req_deny = RequestContext(
        principal=Principal("bob", "111122223333", direct_roles=("reader",)),
        action="s3:PutObject",
        resource="s3:111122223333:us-east-1:analytics/summary.csv",
        timestamp_utc=1_700_000_000,
        attributes={"env": "prod"},
    )
    dec_deny = evaluate_access(req_deny, bundle)
    assert dec_deny.effect is DecisionEffect.DENY
    assert dec_deny.reason == "explicit_deny"
