"""Smoke tests for basic role hierarchy traversal."""
from __future__ import annotations

from aegis_iam import Principal, RequestContext, RoleDefinition, resolve_effective_roles


def test_smoke_direct_and_parent_role_resolution():
    roles = {
        "viewer": RoleDefinition("viewer"),
        "analyst": RoleDefinition("analyst", parents=("viewer",)),
        "lead": RoleDefinition("lead", parents=("analyst",)),
    }
    req = RequestContext(
        principal=Principal("alice", "111122223333", direct_roles=("lead",)),
        action="s3:GetObject",
        resource="s3:111122223333:us-east-1:analytics/report.csv",
        timestamp_utc=1_700_000_000,
    )
    eff = resolve_effective_roles(req, roles)
    assert [r.role_id for r in eff] == ["lead", "analyst", "viewer"]
    assert [r.depth for r in eff] == [0, 1, 2]
