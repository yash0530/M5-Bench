"""Spec and policy bundle loaders for AegisIAM."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .errors import OrgTreeError
from .models import (
    Effect,
    OrgTree,
    OrgUnit,
    PolicyDocument,
    PolicyStatement,
    RoleDefinition,
)


def load_json_spec(path: str | Path) -> dict[str, Any]:
    """Load a JSON specification file from disk."""
    return json.loads(Path(path).read_text(encoding="utf-8"))


def parse_statement(data: dict[str, Any]) -> PolicyStatement:
    """Construct a PolicyStatement from a JSON-compatible dictionary."""
    return PolicyStatement(
        statement_id=str(data["statement_id"]),
        effect=Effect(data["effect"]),
        actions=tuple(data.get("actions", ())),
        resources=tuple(data.get("resources", ())),
        not_resources=tuple(data.get("not_resources", ())),
        condition=data.get("condition"),
        principals=tuple(data.get("principals", ())),
        strict_deny=bool(data.get("strict_deny", False)),
        immutable=bool(data.get("immutable", False)),
    )


def parse_policy_document(data: dict[str, Any]) -> PolicyDocument:
    """Construct a PolicyDocument from a JSON-compatible dictionary."""
    stmts = tuple(parse_statement(s) for s in data.get("statements", ()))
    return PolicyDocument(
        policy_id=str(data["policy_id"]),
        statements=stmts,
        allow_anonymous_cross_account=bool(data.get("allow_anonymous_cross_account", False)),
    )


def load_roles_matrix(
    path: str | Path,
    policies_by_role: dict[str, tuple[PolicyDocument, ...]] | None = None,
) -> dict[str, RoleDefinition]:
    """Load role definitions from specs/roles_matrix.json."""
    raw = load_json_spec(path)
    policies_by_role = policies_by_role or {}
    roles: dict[str, RoleDefinition] = {}
    for role_id, entry in raw.get("roles", {}).items():
        roles[role_id] = RoleDefinition(
            role_id=role_id,
            parents=tuple(entry.get("parents", ())),
            policies=policies_by_role.get(role_id, ()),
            default_scope_prefix=entry.get("default_scope_prefix"),
        )
    return roles


def load_org_tree(
    path: str | Path,
    scps: dict[str, PolicyDocument] | None = None,
) -> OrgTree:
    """Load an OrgTree from specs/scp_org_tree.json."""
    raw = load_json_spec(path)
    ous: dict[str, OrgUnit] = {}
    for ou_id, entry in raw.get("ous", {}).items():
        ous[ou_id] = OrgUnit(
            ou_id=ou_id,
            parent_ou=entry.get("parent_ou"),
            scp_ids=tuple(entry.get("scp_ids", ())),
        )
    for ou_id, ou in ous.items():
        if ou.parent_ou is not None and ou.parent_ou not in ous:
            raise OrgTreeError(f"OU {ou_id} references missing parent {ou.parent_ou}")
    return OrgTree(
        ous=ous,
        account_ou=dict(raw.get("account_ou", {})),
        scps=dict(scps or {}),
    )


def load_policy_catalog(path: str | Path) -> dict[str, Any]:
    """Load SCPs, role policies, permission boundaries, and resource policies from JSON."""
    raw = load_json_spec(path)
    scps = {k: parse_policy_document(v) for k, v in raw.get("scps", {}).items()}
    role_policies = {
        role_id: tuple(parse_policy_document(doc) for doc in docs)
        for role_id, docs in raw.get("role_policies", {}).items()
    }
    boundaries = {
        bid: parse_policy_document(doc)
        for bid, doc in raw.get("boundaries", {}).items()
    }
    resource_policies = {
        res: tuple(parse_policy_document(doc) for doc in docs)
        for res, docs in raw.get("resource_policies", {}).items()
    }
    return {
        "scps": scps,
        "role_policies": role_policies,
        "boundaries": boundaries,
        "resource_policies": resource_policies,
    }
